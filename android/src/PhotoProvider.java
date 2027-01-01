package app.phonemic.companion;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;
import java.io.File;
import java.io.FileNotFoundException;
import java.io.IOException;
import java.util.UUID;

/** Serves only newly created camera output files, with a one-photo URI permission. */
public final class PhotoProvider extends ContentProvider {
    static final String AUTHORITY = "app.phonemic.companion.photo";
    static Uri reserve(Context context) throws IOException {
        File file = new File(context.getCacheDir(), UUID.randomUUID().toString() + ".jpg");
        if (!file.createNewFile()) throw new IOException();
        return Uri.parse("content://" + AUTHORITY + "/" + file.getName());
    }
    private File file(Uri uri) {
        String name = uri.getLastPathSegment();
        if (!AUTHORITY.equals(uri.getAuthority()) || name == null || !name.matches("[a-f0-9-]{36}[.]jpg"))
            throw new IllegalArgumentException();
        File file = new File(getContext().getCacheDir(), name);
        if (!file.isFile()) throw new IllegalArgumentException();
        return file;
    }
    @Override public boolean onCreate() { return true; }
    @Override public String getType(Uri uri) { return "image/jpeg"; }
    @Override public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        int flags = "r".equals(mode) ? ParcelFileDescriptor.MODE_READ_ONLY :
            ParcelFileDescriptor.MODE_READ_WRITE | ParcelFileDescriptor.MODE_TRUNCATE;
        return ParcelFileDescriptor.open(file(uri), flags);
    }
    @Override public Cursor query(Uri uri, String[] projection, String selection, String[] args, String sort) {
        File file = file(uri);
        if (projection == null) projection = new String[] {OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE};
        MatrixCursor cursor = new MatrixCursor(projection);
        MatrixCursor.RowBuilder row = cursor.newRow();
        for (String key : projection) {
            if (OpenableColumns.DISPLAY_NAME.equals(key)) row.add(file.getName());
            else if (OpenableColumns.SIZE.equals(key)) row.add(file.length());
            else row.add(null);
        }
        return cursor;
    }
    @Override public Uri insert(Uri uri, ContentValues data) { throw new UnsupportedOperationException(); }
    @Override public int delete(Uri uri, String where, String[] args) { throw new UnsupportedOperationException(); }
    @Override public int update(Uri uri, ContentValues values, String where, String[] args) { throw new UnsupportedOperationException(); }
}
