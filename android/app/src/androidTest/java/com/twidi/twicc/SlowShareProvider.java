package com.twidi.twicc;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.Bundle;
import android.provider.OpenableColumns;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * A foreign provider (it lives in the test package, so in another process) whose metadata query blocks
 * until the test releases it. The test drives it through {@link #call}: arm, queries, release.
 *
 * <p>Java on purpose: the test APK does not package the Kotlin standard library, and this class runs in
 * the test package's own process, where the app's copy is absent.
 */
public final class SlowShareProvider extends ContentProvider {
    static final String ARM = "arm";
    static final String RELEASE = "release";
    static final String QUERIES = "queries";

    private volatile CountDownLatch gate = new CountDownLatch(0);
    private final AtomicInteger queries = new AtomicInteger();

    @Override public boolean onCreate() {
        return true;
    }

    @Override public Bundle call(String method, String arg, Bundle extras) {
        Bundle result = new Bundle();
        switch (method) {
            case ARM:
                gate = new CountDownLatch(1);
                queries.set(0);
                break;
            case RELEASE:
                gate.countDown();
                break;
            case QUERIES:
                result.putInt(QUERIES, queries.get());
                break;
            default:
                throw new IllegalArgumentException(method);
        }
        return result;
    }

    @Override public Cursor query(Uri uri, String[] projection, String selection, String[] selectionArgs, String sortOrder) {
        queries.incrementAndGet();
        try {
            // Bounded: a failed test must not leave a share intake thread blocked for ever.
            gate.await(30, TimeUnit.SECONDS);
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt();
        }
        MatrixCursor cursor = new MatrixCursor(new String[] {OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE});
        cursor.addRow(new Object[] {"slow.txt", 4L});
        return cursor;
    }

    @Override public String getType(Uri uri) {
        return "text/plain";
    }

    @Override public Uri insert(Uri uri, ContentValues values) {
        return null;
    }

    @Override public int update(Uri uri, ContentValues values, String selection, String[] selectionArgs) {
        return 0;
    }

    @Override public int delete(Uri uri, String selection, String[] selectionArgs) {
        return 0;
    }
}
