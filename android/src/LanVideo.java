package app.phonemic.companion;

import android.media.MediaCodec;
import android.media.MediaFormat;
import android.os.Build;
import android.os.Handler;
import android.os.HandlerThread;
import android.view.Surface;
import android.webkit.WebResourceResponse;

import java.io.BufferedInputStream;
import java.io.ByteArrayInputStream;
import java.io.DataInputStream;
import java.io.IOException;
import java.net.HttpURLConnection;
import java.net.Proxy;
import java.net.URL;
import java.nio.ByteBuffer;
import java.util.Base64;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

import org.json.JSONObject;

/** Dedicated receive-only LAN transport. No desktop pixels are persisted. */
final class LanVideo implements Runnable {
    interface Listener {
        void message(LanVideo player, JSONObject frame);
        void failed(LanVideo player);
    }
    final String id;
    private final Listener listener;
    private final Endpoint endpoint;
    private final String ticket;
    private final VideoWire packets;
    private final Surface surface;
    private final HandlerThread callbacks = new HandlerThread("PhoneMic-video-decoder");
    private final AtomicBoolean closed = new AtomicBoolean();
    private final ConcurrentHashMap<String,VideoWire.Packet> stills = new ConcurrentHashMap<>();
    private volatile HttpURLConnection connection;
    private volatile Decoder decoder;
    private volatile long lastSubmitted, lastDisplayed;
    private volatile Thread stream;

    LanVideo(Listener listener, Endpoint endpoint, Surface surface, JSONObject offer) throws Exception {
        this.listener=listener;
        this.surface=surface;
        this.endpoint=endpoint;
        id=offer.getString("id");
        ticket=offer.getString("ticket");
        if (!id.matches("[a-f0-9]{24}") || !ticket.matches("[A-Za-z0-9_-]{43}") ||
                !endpoint.allowsNative()) throw new IllegalArgumentException();
        packets=new VideoWire(Base64.getDecoder().decode(offer.getString("key")));
    }

    void start() {
        callbacks.start();
        stream=new Thread(this,"PhoneMic-video-network");
        stream.start();
    }
    void stop() {
        if (closed.getAndSet(true)) return;
        stills.clear();
        Thread t=stream;
        if (t!=null) t.interrupt();
        // HttpURLConnection.disconnect() can block behind a socket read.
        HttpURLConnection net=connection;
        if (net!=null) new Thread(net::disconnect,"PhoneMic-video-close").start();
    }
    private void fail() {
        if (!closed.get()) listener.failed(this);
        stop();
    }
    @Override public void run() {
        try {
            URL url=new URL(endpoint.origin + "/api/desktop-video");
            // Never pass a ticket to a redirect or the phone's HTTP proxy.
            HttpURLConnection net=(HttpURLConnection)url.openConnection(Proxy.NO_PROXY);
            connection=net;
            net.setConnectTimeout(3000);
            net.setReadTimeout(5500);
            net.setInstanceFollowRedirects(false);
            net.setUseCaches(false);
            net.setRequestProperty("Authorization","Bearer "+ticket);
            net.setRequestProperty("Accept-Encoding","identity");
            net.setRequestProperty("Connection","close");
            if (closed.get() || net.getResponseCode()!=200) throw new IOException("Video unavailable");
            try (DataInputStream input=new DataInputStream(new BufferedInputStream(net.getInputStream(),65536))) {
                while (!closed.get()) {
                    VideoWire.Packet packet=packets.next(input);
                    JSONObject meta=new JSONObject(packet.metadata);
                    if (!id.equals(meta.optString("native")) || closed.get()) return;
                    String kind=meta.getString("format");
                    long seq=meta.getLong("seq");
                    if (seq<=lastSubmitted) throw new IOException("Stale frame");
                    if ("same".equals(kind)) {
                        if (lastDisplayed>=lastSubmitted && lastDisplayed!=0) present(meta,seq);
                        continue;
                    }
                    int w=meta.getInt("vw"),h=meta.getInt("vh");
                    if (w<1 || w>4096 || h<1 || h>4096 || w*h>12000000 || packet.length()==0)
                        throw new IOException("Invalid frame dimensions");
                    lastSubmitted=seq;
                    if ("png".equals(kind)) {
                        String path="video-still/"+id+"-"+seq;
                        if (stills.size()>=4) throw new IOException("Too many undecoded frames");
                        stills.put(path, packet);
                        meta.put("still",path);
                        present(meta,seq);
                    } else if ("h264".equals(kind)) {
                        if (decoder==null || decoder.width!=w || decoder.height!=h ||
                                !decoder.encoder.equals(meta.optString("encoder"))) {
                            releaseDecoder();
                            decoder = new Decoder(w,h,meta.optString("encoder"));
                            decoder.start(packet.config());
                        }
                        decoder.submit(packet,meta,seq);
                    } else throw new IOException("Unknown video format");
                }
            }
        } catch (Exception error) {
            fail();
        } finally {
            stop();
            releaseDecoder();
            callbacks.quitSafely();
            surface.release();
            HttpURLConnection net=connection;
            if (net!=null) net.disconnect();
        }
    }
    private synchronized void present(JSONObject meta,long seq) {
        if (closed.get() || seq<=lastDisplayed) return;
        lastDisplayed=seq;
        listener.message(this,meta);
    }
    WebResourceResponse take(String path) {
        VideoWire.Packet p=stills.remove(path);
        if (p==null || closed.get()) return null;
        return new WebResourceResponse("image/png",null,new ByteArrayInputStream(p.data,p.offset,p.length()));
    }
    private void releaseDecoder() {
        Decoder old=decoder;
        decoder=null;
        if (old!=null) old.release();
    }

    private final class Decoder extends MediaCodec.Callback {
        final int width,height;
        final String encoder;
        final ArrayBlockingQueue<Integer> inputs=new ArrayBlockingQueue<>(128);
        final ConcurrentHashMap<Long,JSONObject> pending=new ConcurrentHashMap<>();
        final MediaCodec codec;

        Decoder(int w,int h,String name) throws IOException {
            width=w; height=h; encoder=name;
            codec=MediaCodec.createDecoderByType("video/avc");
        }
        void start(byte[][] csd) {
            MediaFormat format=MediaFormat.createVideoFormat("video/avc",width,height);
            format.setByteBuffer("csd-0",ByteBuffer.wrap(csd[0]));
            format.setByteBuffer("csd-1",ByteBuffer.wrap(csd[1]));
            format.setInteger(MediaFormat.KEY_MAX_INPUT_SIZE,Math.max(2*1024*1024,width*height));
            format.setInteger(MediaFormat.KEY_PRIORITY,0);
            if (Build.VERSION.SDK_INT>=30) {
                try {
                    if (codec.getCodecInfo().getCapabilitiesForType("video/avc")
                            .isFeatureSupported("low-latency"))
                        format.setInteger(MediaFormat.KEY_LOW_LATENCY,1);
                } catch (RuntimeException ignored) { }
            }
            codec.setCallback(this,new Handler(callbacks.getLooper()));
            codec.configure(format,surface,null,0);
            codec.start();
        }
        void submit(VideoWire.Packet packet,JSONObject meta,long seq) throws Exception {
            Integer idx=inputs.poll(1100,TimeUnit.MILLISECONDS);
            if (closed.get()) return;
            if (idx==null || pending.size()>6) throw new IOException("Decoder stalled");
            ByteBuffer buf=codec.getInputBuffer(idx);
            if (buf==null || packet.length()>buf.capacity()) throw new IOException("Decoder buffer");
            buf.clear();
            buf.put(packet.data,packet.offset,packet.length());
            // Timestamp is a monotonically increasing frame label, never a wall-clock render delay.
            long pts=seq*33333L;
            pending.put(pts,meta);
            codec.queueInputBuffer(idx,0,packet.length(),pts,
                    meta.optBoolean("key") ? MediaCodec.BUFFER_FLAG_KEY_FRAME : 0);
        }
        @Override public void onInputBufferAvailable(MediaCodec c,int index) {
            if (!closed.get() && decoder==this && !inputs.offer(index)) fail();
        }
        @Override public void onOutputBufferAvailable(MediaCodec c,int index,MediaCodec.BufferInfo info) {
            if (closed.get() || decoder!=this) return;
            try {
                JSONObject meta=pending.remove(info.presentationTimeUs);
                boolean render=meta!=null && meta.optLong("seq")>lastDisplayed;
                c.releaseOutputBuffer(index,render);
                if (render) present(meta,meta.getLong("seq"));
            } catch (Exception error) {
                if (decoder==this) fail();
            }
        }
        @Override public void onError(MediaCodec c,MediaCodec.CodecException error) {
            if (decoder==this) fail();
        }
        @Override public void onOutputFormatChanged(MediaCodec c,MediaFormat format) { }
        void release() {
            try { codec.stop(); } catch (RuntimeException ignored) { }
            try { codec.release(); } catch (RuntimeException ignored) { }
            inputs.clear(); pending.clear();
        }
    }
}
