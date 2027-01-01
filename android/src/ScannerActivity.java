package app.phonemic.companion;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.ImageFormat;
import android.hardware.Camera;
import android.os.Bundle;
import android.view.Gravity;
import android.view.SurfaceHolder;
import android.view.SurfaceView;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.TextView;
import android.widget.Toast;

import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** A short-lived, local-only camera preview. One frame is decoded at a time. */
@SuppressWarnings("deprecation")
public final class ScannerActivity extends Activity implements SurfaceHolder.Callback {
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private SurfaceView preview;
    private Camera camera;
    private int width, height;
    private boolean active, ready;
    private TextView hint;

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.BLACK);
        preview = new SurfaceView(this);
        root.addView(preview, new FrameLayout.LayoutParams(-1, -1, Gravity.CENTER));
        preview.getHolder().addCallback(this);
        hint = new TextView(this);
        hint.setText("对准电脑上的 PhoneMic 二维码");
        hint.setTextSize(16);
        hint.setTextColor(Color.WHITE);
        hint.setGravity(Gravity.CENTER);
        hint.setBackgroundColor(0x99000000);
        int pad = (int) (getResources().getDisplayMetrics().density * 20);
        hint.setPadding(pad, pad, pad, 4 * pad);
        root.addView(hint, new FrameLayout.LayoutParams(-1, -2, Gravity.BOTTOM));
        TextView back = new TextView(this);
        back.setText("‹  返回");
        back.setTextSize(17);
        back.setTextColor(Color.WHITE);
        back.setPadding(pad, 3 * pad, 2 * pad, pad);
        back.setBackgroundColor(0x88000000);
        back.setOnClickListener(v -> finish());
        root.addView(back, new FrameLayout.LayoutParams(-2, -2, Gravity.TOP | Gravity.START));
        setContentView(root);
    }

    @Override public void surfaceCreated(SurfaceHolder holder) { ready = true; open(); }
    @Override public void surfaceChanged(SurfaceHolder holder, int format, int w, int h) {}
    @Override public void surfaceDestroyed(SurfaceHolder holder) { ready = false; close(); }
    @Override protected void onResume() { super.onResume(); active = true; open(); }
    @Override protected void onPause() { active = false; close(); super.onPause(); }
    @Override protected void onDestroy() { worker.shutdownNow(); super.onDestroy(); }

    private void close() {
        if (camera == null) return;
        camera.release();
        camera = null;
    }
    private void open() {
        if (!ready || !active || camera != null) return;
        try {
            Camera.CameraInfo info = new Camera.CameraInfo();
            int index = 0;
            for (; index < Camera.getNumberOfCameras(); index++) {
                Camera.getCameraInfo(index, info);
                if (info.facing == Camera.CameraInfo.CAMERA_FACING_BACK) break;
            }
            camera = Camera.open(index);
            Camera.Parameters p = camera.getParameters();
            Camera.Size best = p.getPreviewSize();
            for (Camera.Size s : p.getSupportedPreviewSizes()) {
                if (Math.abs(s.width - 1280) < Math.abs(best.width - 1280)) best = s;
            }
            width = best.width;
            height = best.height;
            p.setPreviewSize(width, height);
            p.setPreviewFormat(ImageFormat.NV21);
            List<String> modes = p.getSupportedFocusModes();
            if (modes != null && modes.contains(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE)) {
                p.setFocusMode(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE);
            }
            camera.setParameters(p);
            int degrees = getWindowManager().getDefaultDisplay().getRotation() * 90;
            int rotation = (info.orientation - degrees + 360) % 360;
            camera.setDisplayOrientation(rotation);
            int w = rotation % 180 == 0 ? width : height;
            int h = rotation % 180 == 0 ? height : width;
            float ratio = Math.max((float) preview.getWidth() / w, (float) preview.getHeight() / h);
            if (ratio > 0) preview.setLayoutParams(new FrameLayout.LayoutParams(
                Math.round(w * ratio), Math.round(h * ratio), Gravity.CENTER));
            camera.setPreviewDisplay(preview.getHolder());
            camera.startPreview();
            next(camera);
        } catch (Exception unavailable) {
            close();
            Toast.makeText(this, "摄像头暂时不可用，请手动输入地址", Toast.LENGTH_LONG).show();
            finish();
        }
    }

    private void next(Camera current) {
        if (camera != current || !active || isFinishing()) return;
        final int w = width, h = height;
        current.setOneShotPreviewCallback((bytes, c) -> worker.execute(() -> {
            final String text = QrFrame.read(bytes, w, h);
            runOnUiThread(() -> {
                if (camera != c || !active || isFinishing()) return;
                Endpoint target = Endpoint.parse(text);
                if (target != null) {
                    setResult(RESULT_OK, new Intent().putExtra("pc", target.url));
                    finish();
                } else {
                    if (text != null) hint.setText("请扫描 PhoneMic 电脑端显示的配对码");
                    preview.postDelayed(() -> next(c), 110);
                }
            });
        }));
    }
}
