package app.phonemic.companion;

import android.content.Context;
import android.net.Uri;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;

import java.io.IOException;
import java.util.HashMap;

/** Give the bundled client its real origin for WebSocket and per-PC localStorage.
 * No HTML/JS or other resources are fetched from the paired server. */
final class LocalClient extends WebViewClient {
    final Endpoint pc;
    private final Context context;
    volatile Share incoming;
    volatile DesktopBridge bridge;

    LocalClient(Endpoint pc, Context context) {
        this.pc = pc;
        this.context = context.getApplicationContext();
    }
    @Override public boolean shouldOverrideUrlLoading(WebView web, WebResourceRequest request) {
        return true; // Only the native Connect button may navigate the WebView.
    }
    @Override public void onPageFinished(WebView web, String url) {
        if (bridge!=null) bridge.pageReady(url);
    }
    @Override public WebResourceResponse shouldInterceptRequest(WebView web, WebResourceRequest request) {
        Uri uri = request.getUrl();
        String base = pc.origin + pc.path;
        if ("GET".equals(request.getMethod()) && uri.toString().startsWith(base) && uri.getQuery() == null) {
            String name = uri.getEncodedPath().substring(pc.path.length());
            try {
                WebResourceResponse response = asset(name, request.isForMainFrame());
                if (response != null) {
                    HashMap<String,String> headers = new HashMap<>();
                    headers.put("Cache-Control", "no-store");
                    headers.put("Referrer-Policy", "no-referrer");
                    headers.put("X-Content-Type-Options", "nosniff");
                    headers.put("Content-Security-Policy", "default-src 'none'; base-uri 'none'; "
                        + "script-src 'self' 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; "
                        + "connect-src 'self' " + pc.origin.replaceFirst("^http", "ws") + "; form-action 'none'");
                    response.setResponseHeaders(headers);
                    return response;
                }
            } catch (IOException | RuntimeException ignored) { }
        }
        return new WebResourceResponse("text/plain", "UTF-8", 403, "Blocked", null, null);
    }

    private WebResourceResponse asset(String path, boolean top) throws IOException {
        String mime;
        if (top && path.isEmpty()) {
            path = "mobile.html";
            mime = "text/html";
        } else if (top) return null;
        else if (path.equals("api/lang.json")) {
            path = "lang.json";
            mime = "application/json";
        } else if (path.equals("sodium.js") || path.equals("msgpack.min.js") || path.equals("crypto_providers.js")) {
            mime = "application/javascript";
        } else if (path.startsWith("video-still/")) {
            DesktopBridge live=bridge;
            return live==null ? null : live.takeStill(path);
        } else {
            Share pending = incoming;
            return pending == null ? null : pending.open(context.getContentResolver(), path);
        }
        return new WebResourceResponse(mime, "UTF-8", context.getAssets().open(path));
    }
}
