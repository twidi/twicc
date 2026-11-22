package com.twidi.twicc.share

import android.content.ContentProvider
import android.content.ContentValues
import android.database.Cursor
import android.database.MatrixCursor
import android.net.Uri
import android.os.ParcelFileDescriptor
import android.provider.OpenableColumns
import java.io.File
import java.io.FileNotFoundException

/**
 * Private, read-only access to the large shared texts of [SharedTextFiles] (spec 6.4). Only
 * `content://<package>.shared-text/<shareId>/<name>` resolves, and only under `cacheDir/shared-text/`.
 */
class SharedTextProvider : ContentProvider() {
    override fun onCreate(): Boolean = true

    private fun file(uri: Uri): File? {
        val owner = context ?: return null
        if (uri.scheme != "content" || uri.authority != SharedTextFiles.authority(owner) ||
            uri.query != null || uri.fragment != null) return null
        val segments = uri.pathSegments
        if (segments.size != 2) return null
        return SharedTextFiles.file(owner, segments[0], segments[1])
    }

    override fun getType(uri: Uri): String? = file(uri)?.let { SharedTextFiles.MIME_TYPE }

    override fun openFile(uri: Uri, mode: String): ParcelFileDescriptor {
        if (mode != "r") throw FileNotFoundException("Read-only shared text provider")
        val file = file(uri)?.takeIf { it.isFile } ?: throw FileNotFoundException("Unknown shared text")
        return ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY)
    }

    override fun query(uri: Uri, projection: Array<out String>?, selection: String?,
        selectionArgs: Array<out String>?, sortOrder: String?): Cursor {
        // Like FileProvider: keep only the known columns, so an engine asking for more still gets the name and size.
        val columns = (projection ?: arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE))
            .filter { it == OpenableColumns.DISPLAY_NAME || it == OpenableColumns.SIZE }.distinct().toTypedArray()
        val cursor = MatrixCursor(columns)
        val file = file(uri)?.takeIf { it.isFile } ?: return cursor
        cursor.addRow(columns.map { if (it == OpenableColumns.DISPLAY_NAME) file.name else file.length() })
        return cursor
    }

    override fun insert(uri: Uri, values: ContentValues?): Uri =
        throw UnsupportedOperationException("Read-only shared text provider")
    override fun update(uri: Uri, values: ContentValues?, selection: String?, selectionArgs: Array<out String>?): Int =
        throw UnsupportedOperationException("Read-only shared text provider")
    override fun delete(uri: Uri, selection: String?, selectionArgs: Array<out String>?): Int =
        throw UnsupportedOperationException("Read-only shared text provider")
}
