package app.phonemic.companion;

import android.content.ContentResolver;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Process;
import android.webkit.WebResourceResponse;
import org.json.JSONObject;
import java.io.FilterInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.UUID;

/** An untrusted Android share is held in memory until the user chooses to import it. */
final class Share {
    final String token = UUID.randomUUID().toString();
    private final String text;
    private final ArrayList<Uri> images;

    private Share(String text, ArrayList<Uri> images) {
        this.text = text;
        this.images = images;
    }
    Share forImport() { return new Share(text, images); }
    static boolean hasGrant(Context context, Uri uri) {
        return uri != null && "content".equals(uri.getScheme()) && uri.getAuthority() != null
            && !PhotoProvider.AUTHORITY.equals(uri.getAuthority())
            && context.checkUriPermission(uri, Process.myPid(), Process.myUid(),
                Intent.FLAG_GRANT_READ_URI_PERMISSION) == PackageManager.PERMISSION_GRANTED;
    }
    static Share parse(Context context, Intent intent) {
        boolean multi = Intent.ACTION_SEND_MULTIPLE.equals(intent.getAction());
        if (!multi && !Intent.ACTION_SEND.equals(intent.getAction())) return null;
        CharSequence shared = intent.getCharSequenceExtra(Intent.EXTRA_TEXT);
        String text = shared == null ? "" : shared.toString();
        ArrayList<Uri> images = new ArrayList<>();
        if (intent.getType() != null && intent.getType().startsWith("image/")) {
            if (multi) {
                ArrayList<Uri> items = intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM);
                if (items != null) images.addAll(items);
            } else images.add(intent.getParcelableExtra(Intent.EXTRA_STREAM));
            if (images.isEmpty()) throw new IllegalArgumentException();
            for (Uri uri : images) if (!hasGrant(context, uri)) throw new IllegalArgumentException();
        }
        if (images.size() > 4 || text.length() > 12000 || (images.isEmpty() && text.isEmpty()))
            throw new IllegalArgumentException();
        return new Share(text, images);
    }
    String label() {
        String detail = images.isEmpty() ? "" : images.size() + " 张图片";
        if (!text.isEmpty()) detail += (detail.isEmpty() ? "" : "和") + "文字";
        return "将" + detail + "加入草稿";
    }
    String script() {
        String quoted = JSONObject.quote(text).replace("\u2028", "\\u2028").replace("\u2029", "\\u2029");
        return "window.importAndroidDraft?.(" + quoted + "," + images.size() + ",'" + token + "')";
    }
    WebResourceResponse open(ContentResolver resolver, String path) throws IOException {
        String prefix = "draft/" + token + "/";
        if (!path.startsWith(prefix) || path.length() != prefix.length() + 1) return null;
        int index = path.charAt(prefix.length()) - '0';
        if (index < 0 || index >= images.size()) return null;
        Uri uri = images.get(index);
        String mime = resolver.getType(uri);
        if (mime == null || !mime.matches("image/(jpeg|jpg|png|gif|webp|heic|heif|bmp|avif)")) return null;
        InputStream input = resolver.openInputStream(uri);
        if (input == null) return null;
        return new WebResourceResponse(mime, null, new FilterInputStream(input) {
            private int left = 30 * 1024 * 1024;
            private int count(int amount) throws IOException {
                if (amount > 0 && (left -= amount) < 0) throw new IOException("图片超过限制");
                return amount;
            }
            @Override public int read() throws IOException {
                int b = in.read();
                if (b >= 0) count(1);
                return b;
            }
            @Override public int read(byte[] buf, int off, int len) throws IOException {
                return count(in.read(buf, off, len));
            }
        });
    }
}
