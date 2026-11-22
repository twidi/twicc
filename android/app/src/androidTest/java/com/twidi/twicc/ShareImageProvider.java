package com.twidi.twicc;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.res.AssetFileDescriptor;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.media.ExifInterface;
import android.net.Uri;
import android.os.Bundle;
import android.os.CancellationSignal;
import android.os.OperationCanceledException;
import android.os.ParcelFileDescriptor;
import android.os.SystemClock;
import android.provider.OpenableColumns;
import java.io.File;
import java.io.FileNotFoundException;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.Random;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * A foreign provider (in the test package, so in another process) that serves shared images for the
 * preview tests. The files are generated on first open:
 *
 * <ul>
 *   <li>{@code photo.jpg}: a 3000x1200 JPEG with EXIF orientation "rotate 90", so displayed 1200x3000;</li>
 *   <li>{@code logo.png}: a 300x200 PNG with transparent pixels;</li>
 *   <li>{@code broken.jpg}: bytes that no decoder reads;</li>
 *   <li>{@code notes.txt}: plain text;</li>
 *   <li>{@code screenshot.png}: a 400x300 RGBA PNG whose pixels are all opaque;</li>
 *   <li>{@code noise.png}: a 1200x1200 PNG of random pixels and alpha, far above the preview budget;</li>
 *   <li>{@code slow.jpg}: the photo again, whose open blocks after {@link #ARM} until {@link #RELEASE}
 *       or until the caller cancels it;</li>
 *   <li>{@code stuck.jpg}: the same, but the open ignores a cancel.</li>
 * </ul>
 *
 * <p>Java on purpose: the test APK does not package the Kotlin standard library, and this class runs in
 * the test package's own process, where the app's copy is absent.
 */
public final class ShareImageProvider extends ContentProvider {
    static final String ARM = "arm";
    static final String RELEASE = "release";
    static final String SLOW_OPENS = "slowOpens";

    private volatile CountDownLatch gate = new CountDownLatch(0);
    private final AtomicInteger slowOpens = new AtomicInteger();

    @Override public boolean onCreate() {
        return true;
    }

    @Override public Bundle call(String method, String arg, Bundle extras) {
        Bundle result = new Bundle();
        switch (method) {
            case ARM:
                gate = new CountDownLatch(1);
                slowOpens.set(0);
                break;
            case RELEASE:
                gate.countDown();
                break;
            case SLOW_OPENS:
                result.putInt(SLOW_OPENS, slowOpens.get());
                break;
            default:
                throw new IllegalArgumentException(method);
        }
        return result;
    }

    @Override public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        return open(uri, null);
    }

    // The default implementations drop the signal: keep it, so slow.jpg can honour a cancel.
    @Override public AssetFileDescriptor openAssetFile(Uri uri, String mode, CancellationSignal signal)
            throws FileNotFoundException {
        return new AssetFileDescriptor(open(uri, signal), 0, AssetFileDescriptor.UNKNOWN_LENGTH);
    }

    // ContentResolver.openAssetFileDescriptor(uri, "r", signal) arrives here, as for a media provider.
    @Override public AssetFileDescriptor openTypedAssetFile(Uri uri, String mimeTypeFilter, Bundle opts,
            CancellationSignal signal) throws FileNotFoundException {
        return openAssetFile(uri, "r", signal);
    }

    private ParcelFileDescriptor open(Uri uri, CancellationSignal signal) throws FileNotFoundException {
        String name = uri.getLastPathSegment();
        if (name == null) throw new FileNotFoundException("No file name");
        if (name.equals("slow.jpg") || name.equals("stuck.jpg")) {
            CancellationSignal honoured = name.equals("slow.jpg") ? signal : null;
            slowOpens.incrementAndGet();
            // Bounded: a failed test must not leave the preview thread blocked for ever.
            long deadline = SystemClock.elapsedRealtime() + 30_000;
            try {
                while (!gate.await(50, TimeUnit.MILLISECONDS) && SystemClock.elapsedRealtime() < deadline) {
                    if (honoured != null && honoured.isCanceled()) throw new OperationCanceledException();
                }
            } catch (InterruptedException error) {
                Thread.currentThread().interrupt();
            }
            name = "photo.jpg";
        }
        try {
            return ParcelFileDescriptor.open(fixture(name), ParcelFileDescriptor.MODE_READ_ONLY);
        } catch (IOException error) {
            throw new FileNotFoundException(error.toString());
        }
    }

    private synchronized File fixture(String name) throws IOException {
        File file = new File(getContext().getCacheDir(), "share-image-fixtures/" + name);
        if (file.isFile()) return file;
        File directory = file.getParentFile();
        if (!directory.isDirectory() && !directory.mkdirs()) throw new IOException("No fixture directory");
        switch (name) {
            case "photo.jpg": {
                Bitmap bitmap = Bitmap.createBitmap(3000, 1200, Bitmap.Config.ARGB_8888);
                Canvas canvas = new Canvas(bitmap);
                canvas.drawColor(Color.rgb(40, 90, 160));
                Paint paint = new Paint();
                paint.setColor(Color.YELLOW);
                canvas.drawRect(0, 0, 600, 300, paint);
                write(file, bitmap, Bitmap.CompressFormat.JPEG);
                ExifInterface exif = new ExifInterface(file.getAbsolutePath());
                exif.setAttribute(ExifInterface.TAG_ORIENTATION, String.valueOf(ExifInterface.ORIENTATION_ROTATE_90));
                exif.saveAttributes();
                break;
            }
            case "logo.png": {
                Bitmap bitmap = Bitmap.createBitmap(300, 200, Bitmap.Config.ARGB_8888);
                bitmap.eraseColor(Color.TRANSPARENT);
                Paint paint = new Paint();
                paint.setColor(Color.RED);
                new Canvas(bitmap).drawCircle(150, 100, 80, paint);
                write(file, bitmap, Bitmap.CompressFormat.PNG);
                break;
            }
            case "screenshot.png": {
                Bitmap bitmap = Bitmap.createBitmap(400, 300, Bitmap.Config.ARGB_8888);
                bitmap.eraseColor(Color.rgb(230, 230, 230));
                Paint paint = new Paint();
                paint.setColor(Color.BLUE);
                new Canvas(bitmap).drawRect(20, 20, 200, 120, paint);
                write(file, bitmap, Bitmap.CompressFormat.PNG);
                break;
            }
            case "noise.png": {
                int edge = 1200;
                int[] pixels = new int[edge * edge];
                Random random = new Random(42);
                for (int index = 0; index < pixels.length; index++) pixels[index] = random.nextInt();
                Bitmap bitmap = Bitmap.createBitmap(edge, edge, Bitmap.Config.ARGB_8888);
                bitmap.setPixels(pixels, 0, edge, 0, 0, edge, edge);
                write(file, bitmap, Bitmap.CompressFormat.PNG);
                break;
            }
            case "broken.jpg":
                writeBytes(file, "not an image".getBytes(StandardCharsets.UTF_8));
                break;
            case "notes.txt":
                writeBytes(file, "notes".getBytes(StandardCharsets.UTF_8));
                break;
            default:
                throw new FileNotFoundException(name);
        }
        return file;
    }

    private static void write(File file, Bitmap bitmap, Bitmap.CompressFormat format) throws IOException {
        try (OutputStream output = new FileOutputStream(file)) {
            if (!bitmap.compress(format, 90, output)) throw new IOException("Fixture encoding failed");
        } finally {
            bitmap.recycle();
        }
    }

    private static void writeBytes(File file, byte[] bytes) throws IOException {
        try (OutputStream output = new FileOutputStream(file)) {
            output.write(bytes);
        }
    }

    @Override public Cursor query(Uri uri, String[] projection, String selection, String[] selectionArgs, String sortOrder) {
        MatrixCursor cursor = new MatrixCursor(new String[] {OpenableColumns.DISPLAY_NAME});
        cursor.addRow(new Object[] {uri.getLastPathSegment()});
        return cursor;
    }

    @Override public String getType(Uri uri) {
        String name = uri.getLastPathSegment();
        if (name == null) return null;
        if (name.endsWith(".jpg")) return "image/jpeg";
        if (name.endsWith(".png")) return "image/png";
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
