package app.phonemic.companion;

import android.graphics.Matrix;
import android.graphics.RectF;
import android.net.Uri;
import android.view.Surface;
import android.view.TextureView;
import android.webkit.WebMessage;
import android.webkit.WebMessagePort;
import android.webkit.WebView;
import android.webkit.WebResourceResponse;

import org.json.JSONObject;
import java.util.Base64;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** A private message port is handed to this APK's own bundled top-level page only. */
final class DesktopBridge implements LanVideo.Listener {
    private final WebView web;
    private final TextureView texture;
    private final Endpoint pc;
    private final ExecutorService identity=Executors.newSingleThreadExecutor();
    private WebMessagePort port;
    private boolean resumed=true, destroyed;
    private volatile LanVideo stream;
    private int epoch;

    DesktopBridge(WebView web, TextureView texture, Endpoint pc) {
        this.web=web;
        this.texture=texture;
        this.pc=pc;
    }

    void pageReady(String url) {
        if (destroyed || port!=null || !pc.allowsNative()) return;
        Uri u=Uri.parse(url);
        if (!(u.getScheme()+"://"+u.getEncodedAuthority()).equals(pc.origin)
                || !pc.path.equals(u.getEncodedPath()) || u.getQuery()!=null) return;
        WebMessagePort[] ports=web.createWebMessageChannel();
        port=ports[0];
        port.setWebMessageCallback(new WebMessagePort.WebMessageCallback() {
            @Override public void onMessage(WebMessagePort p,WebMessage event) {
                if (!destroyed && p==port) receive(event.getData());
            }
        });
        web.postWebMessage(new WebMessage("phonemic-native-2.1",
                new WebMessagePort[]{ports[1]}),Uri.parse(pc.origin));
    }
    private void receive(String message) {
        if (!resumed || destroyed || message==null || message.length()>2048) return;
        try {
            JSONObject data=new JSONObject(message);
            String action=data.getString("action");
            if ("identity".equals(action)) {
                final int generation=epoch;
                final int request=data.getInt("request");
                final byte[] binding=Base64.getDecoder().decode(data.getString("binding"));
                final byte[] challenge=Base64.getDecoder().decode(data.getString("challenge"));
                identity.execute(()->{
                    JSONObject response;
                    try { response=DeviceKey.proof(pc,binding,challenge); }
                    catch (Exception e) { response=new JSONObject(); }
                    JSONObject reply=response;
                    web.post(()->{
                        if (resumed && generation==epoch && !destroyed) {
                            try { send(reply.put("action","identity").put("request",request)); }
                            catch (Exception ignored) { }
                        }
                    });
                });
            } else if ("open".equals(action)) {
                closeVideo();
                if (!texture.isAvailable()) { fallback(data.getString("id")); return; }
                Surface surface=new Surface(texture.getSurfaceTexture());
                try {
                    stream=new LanVideo(this,pc,surface,data);
                    stream.start();
                } catch (Exception e) {
                    surface.release();
                    closeVideo();
                    fallback(data.optString("id"));
                }
            } else if ("position".equals(action) && stream!=null && stream.id.equals(data.optString("id"))) {
                int w=texture.getWidth(),h=texture.getHeight();
                float x=(float)data.getDouble("x"),y=(float)data.getDouble("y");
                float dx=(float)data.getDouble("width"),dy=(float)data.getDouble("height");
                if (w<=0 || h<=0 || !(dx>0 && dx<=10 && dy>0 && dy<=10 &&
                        Math.abs(x)<10 && Math.abs(y)<10)) return;
                Matrix matrix=new Matrix();
                matrix.setRectToRect(new RectF(0,0,w,h),
                        new RectF(x*w,y*h,(x+dx)*w,(y+dy)*h),Matrix.ScaleToFit.FILL);
                texture.setTransform(matrix);
                texture.setAlpha(1f);
            } else if ("stop".equals(action)) closeVideo();
        } catch (Exception ignored) { /* unavailable features fall back to the paired page */ }
    }

    void pause() {
        resumed=false;
        epoch++;
        closeVideo();
    }
    void resume() { resumed=true; }
    void close() {
        destroyed=true;
        pause();
        if (port!=null) port.close();
        port=null;
        identity.shutdownNow();
    }
    private void closeVideo() {
        LanVideo active=stream;
        stream=null;
        texture.setAlpha(0f);
        if (active!=null) active.stop();
    }
    private void send(JSONObject obj) {
        if (port!=null && !destroyed && resumed) {
            try { port.postMessage(new WebMessage(obj.toString())); }
            catch (IllegalStateException closed) { closeVideo(); }
        }
    }
    private void fallback(String id) {
        try { send(new JSONObject().put("action","failed").put("id",id)); }
        catch (Exception ignored) { }
    }
    @Override public void message(LanVideo caller,JSONObject frame) {
        web.post(()->{
            if (stream!=caller || !resumed || destroyed) return;
            try { send(new JSONObject().put("action","frame").put("frame",frame)); }
            catch (Exception e) { failed(caller); }
        });
    }
    @Override public void failed(LanVideo caller) {
        web.post(()->{
            if (stream==caller) {
                closeVideo();
                fallback(caller.id);
            }
        });
    }
    WebResourceResponse takeStill(String path) {
        LanVideo active=stream;
        return active==null ? null : active.take(path);
    }
}
