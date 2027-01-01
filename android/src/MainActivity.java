package app.phonemic.companion;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.ClipData;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.content.res.ColorStateList;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.MediaStore;
import android.text.InputType;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.TextureView;
import android.widget.FrameLayout;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputMethodManager;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.widget.Button;
import android.widget.EditText;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;
import java.io.File;
import java.io.IOException;
import java.util.ArrayList;

public final class MainActivity extends Activity {
    private static final int SCAN = 31, CAMERA = 32, PICK = 33;
    private static final int PAPER = 0xfff7f7f5, INK = 0xff1b2030, MUTED = 0xff626a7b, BLUE = 0xff2153dc;
    private static final int GRANTS = Intent.FLAG_GRANT_WRITE_URI_PERMISSION | Intent.FLAG_GRANT_READ_URI_PERMISSION;
    private SharedPreferences preferences;
    private LinearLayout root;
    private EditText address;
    private WebView web;
    private FrameLayout browserFrame;
    private LocalClient client;
    private ValueCallback<Uri[]> chooser;
    private Uri cameraOutput;
    private Share shared;
    private View deviceHeader;
    private View shareBar;
    private Button addToDraft;

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        preferences = getSharedPreferences("paired", MODE_PRIVATE);
        root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(PAPER);
        if (Build.VERSION.SDK_INT >= 30) {
            getWindow().setDecorFitsSystemWindows(false);
            root.setOnApplyWindowInsetsListener((v, insets) -> {
                android.graphics.Insets inset = insets.getInsets(WindowInsets.Type.systemBars()
                    | WindowInsets.Type.ime() | WindowInsets.Type.displayCutout());
                v.setPadding(inset.left, inset.top, inset.right, inset.bottom);
                return WindowInsets.CONSUMED;
            });
        }
        setContentView(root);
        clearPhotos();
        acceptIntent(getIntent());
        Endpoint last = Endpoint.parse(preferences.getString("pc", null));
        if (last == null) pairing();
        else connect(last);
    }
    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        acceptIntent(intent);
    }
    private void acceptIntent(Intent intent) {
        try {
            Share offered = Share.parse(this, intent);
            if (offered == null) return;
            if (client != null && client.incoming != null) {
                message("正在导入，请稍后重试");
                return;
            }
            shared = offered;
            refreshShare();
            if (web == null) message("连接电脑后可将分享内容加入草稿");
        } catch (RuntimeException invalid) {
            message("无法读取分享内容，请选择最多 4 张图片或 12000 字以内的文字");
        }
        setIntent(new Intent(Intent.ACTION_MAIN));
    }

    private int dp(int value) { return Math.round(value * getResources().getDisplayMetrics().density); }
    private void message(String text) { Toast.makeText(this, text, Toast.LENGTH_SHORT).show(); }
    private LinearLayout row() {
        LinearLayout view = new LinearLayout(this);
        view.setGravity(Gravity.CENTER_VERTICAL);
        return view;
    }
    private TextView label(String text, int size, int color, boolean bold) {
        TextView title = new TextView(this);
        title.setText(text);
        title.setTextSize(size);
        title.setTextColor(color);
        title.setTypeface(Typeface.DEFAULT, bold ? Typeface.BOLD : Typeface.NORMAL);
        return title;
    }
    private GradientDrawable box(int fill, int radius) {
        GradientDrawable drawable = new GradientDrawable();
        drawable.setCornerRadius(dp(radius));
        drawable.setColor(fill);
        return drawable;
    }
    private Button action(String text, boolean primary, View.OnClickListener listener) {
        Button button = new Button(this);
        button.setAllCaps(false);
        button.setText(text);
        button.setTextColor(primary ? 0xffffffff : BLUE);
        button.setTextSize(primary ? 16 : 14);
        button.setPadding(dp(12), 0, dp(12), 0);
        button.setMinWidth(0);
        button.setMinimumWidth(0);
        button.setMinHeight(dp(48));
        button.setMinimumHeight(dp(48));
        button.setBackground(new RippleDrawable(ColorStateList.valueOf(0x3233476e),
            box(primary ? BLUE : 0x00000000, 14), null));
        button.setStateListAnimator(null);
        button.setOnClickListener(listener);
        return button;
    }
    private void add(LinearLayout column, View view, int margin) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(-1, -2);
        p.topMargin = dp(margin);
        column.addView(view, p);
    }

    private void pairing() {
        closePage();
        root.removeAllViews();
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        root.addView(scroll, -1, -1);
        LinearLayout column = new LinearLayout(this);
        column.setOrientation(LinearLayout.VERTICAL);
        column.setPadding(dp(26), dp(32), dp(26), dp(20));
        scroll.addView(column, -1, -2);
        LinearLayout identity = row();
        ImageView icon = new ImageView(this);
        icon.setImageResource(R.drawable.launcher);
        identity.addView(icon, dp(36), dp(36));
        identity.addView(label("  PhoneMic", 21, INK, true));
        add(column, identity, 2);
        add(column, label("连接电脑", 32, INK, true), 52);
        TextView intro = label("打开电脑上的 PhoneMic，用手机扫描主窗口里的二维码。", 16, MUTED, false);
        intro.setLineSpacing(dp(4), 1);
        add(column, intro, 12);
        add(column, action("扫描电脑二维码", true, v -> camera(SCAN)), 28);
        add(column, label("手动输入连接地址", 14, INK, true), 34);
        address = new EditText(this);
        address.setHint("例如 192.168.1.8:8080");
        address.setTextSize(16);
        address.setTextColor(INK);
        address.setHintTextColor(MUTED);
        address.setSingleLine(true);
        address.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
        address.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI
            | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        address.setImeOptions(EditorInfo.IME_ACTION_GO | EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING);
        address.setOnEditorActionListener((v, id, event) -> {
            if (event==null || (event.getAction()==android.view.KeyEvent.ACTION_DOWN && event.getRepeatCount()==0))
                confirm(v.getText().toString());
            return true;
        });
        address.setPadding(dp(14), dp(15), dp(14), dp(15));
        GradientDrawable field = box(0xffffffff, 12);
        field.setStroke(dp(1), 0xffd9dce5);
        address.setBackground(field);
        add(column, address, 8);
        add(column, action("连接并记住这台电脑", false, v -> confirm(address.getText().toString())), 4);
        Endpoint last = Endpoint.parse(preferences.getString("pc", null));
        if (last != null) add(column, action("重新连接  " + last.label, false, v -> connect(last)), 12);
        add(column, label("局域网模式下，手机和电脑需在同一可信网络。首次连接请在电脑上核对配对码。", 13, MUTED, false), 16);
        column.setFocusableInTouchMode(true);
        column.requestFocus();
    }
    private void confirm(String url) {
        Endpoint pc = Endpoint.parse(url);
        if (pc == null) {
            message("地址无效，请扫描电脑的配对码，或输入内网 IP 和端口");
            return;
        }
        new AlertDialog.Builder(this).setTitle("确认连接这台电脑？")
            .setMessage(pc.label + "\n\n只连接自己的 PhoneMic。下次打开时会自动重连。")
            .setPositiveButton("连接", (d, w) -> connect(pc)).setNegativeButton("取消", null).show();
    }
    private void connect(Endpoint pc) {
        closePage();
        root.removeAllViews();
        getSystemService(InputMethodManager.class).hideSoftInputFromWindow(root.getWindowToken(), 0);
        preferences.edit().putString("pc", pc.url).apply();
        LinearLayout header = row();
        header.setPadding(dp(16), 0, dp(4), 0);
        ImageView icon = new ImageView(this);
        icon.setImageResource(R.drawable.computer);
        header.addView(icon, dp(22), dp(22));
        TextView target = label("  " + pc.label, 13, INK, true);
        target.setSingleLine();
        target.setEllipsize(TextUtils.TruncateAt.END);
        header.addView(target, new LinearLayout.LayoutParams(0, -2, 1));
        header.addView(action("切换电脑", false, v -> deviceMenu()));
        deviceHeader = header;
        root.addView(header);
        LinearLayout bar = row();
        bar.setPadding(dp(8), 0, dp(8), dp(4));
        addToDraft = action("", true, v -> importShare());
        bar.addView(addToDraft, new LinearLayout.LayoutParams(0, -2, 1));
        bar.addView(action("取消", false, v -> {
            if (client != null && client.incoming != null) return;
            shared = null;
            refreshShare();
        }));
        shareBar = bar;
        root.addView(bar);
        refreshShare();
        web = new WebView(this);
        web.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setAllowFileAccessFromFileURLs(false);
        settings.setAllowUniversalAccessFromFileURLs(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        settings.setCacheMode(WebSettings.LOAD_NO_CACHE);
        settings.setGeolocationEnabled(false);
        // The bundled viewer receives muted video. No web camera or microphone grants.
        settings.setMediaPlaybackRequiresUserGesture(false);
        client = new LocalClient(pc, this);
        web.setWebViewClient(client);
        web.setWebChromeClient(new WebChromeClient() {
            @Override public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> cb, FileChooserParams params) {
                if (v != web || chooser != null) return false;
                chooser = cb;
                if (params.isCaptureEnabled()) camera(CAMERA);
                else {
                    Intent pick = new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE);
                    pick.setType(params.getMode() == FileChooserParams.MODE_OPEN_MULTIPLE ? "image/*" : "*/*");
                    if (params.getAcceptTypes().length > 0 && "image/*".equals(params.getAcceptTypes()[0])) pick.setType("image/*");
                    pick.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, params.getMode() == FileChooserParams.MODE_OPEN_MULTIPLE);
                    try { startActivityForResult(pick, PICK); }
                    catch (RuntimeException error) { finishChooser(null); message("文件选择器不可用"); }
                }
                return true;
            }
        });
        browserFrame=new FrameLayout(this);
        if (pc.allowsNative()) {
            TextureView video=new TextureView(this);
            video.setAlpha(0f);
            video.setOpaque(false);
            browserFrame.addView(video, new FrameLayout.LayoutParams(-1,-1));
            web.setBackgroundColor(android.graphics.Color.TRANSPARENT);
            client.bridge=new DesktopBridge(web,video,pc);
        }
        browserFrame.addView(web,new FrameLayout.LayoutParams(-1,-1));
        root.addView(browserFrame, new LinearLayout.LayoutParams(-1, 0, 1));
        updateFullscreen();
        web.loadUrl(pc.url);
    }

    private boolean landscapePage() {
        return web != null && getResources().getConfiguration().orientation
            == Configuration.ORIENTATION_LANDSCAPE;
    }
    private void updateFullscreen() {
        boolean landscape = landscapePage();
        // Show the destination when a share from another app is waiting for confirmation.
        if (deviceHeader != null) {
            deviceHeader.setVisibility(landscape && shared == null ? View.GONE : View.VISIBLE);
        }
        if (Build.VERSION.SDK_INT >= 30) {
            WindowInsetsController controls = getWindow().getInsetsController();
            if (controls == null) return;
            if (landscape) {
                controls.setSystemBarsBehavior(WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
                controls.hide(WindowInsets.Type.systemBars());
            } else {
                controls.show(WindowInsets.Type.systemBars());
            }
        } else {
            View decor = getWindow().getDecorView();
            int mask = View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY | View.SYSTEM_UI_FLAG_FULLSCREEN
                | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION;
            int current = decor.getSystemUiVisibility();
            decor.setSystemUiVisibility(landscape ? current | mask : current & ~mask);
        }
        root.requestApplyInsets();
    }
    @Override public void onConfigurationChanged(Configuration config) {
        super.onConfigurationChanged(config);
        updateFullscreen();
    }
    @Override public void onWindowFocusChanged(boolean focused) {
        super.onWindowFocusChanged(focused);
        if (focused && web != null) updateFullscreen();
    }
    @Override public void onBackPressed() {
        if (landscapePage()) deviceMenu();
        else super.onBackPressed();
    }

    private void deviceMenu() {
        if (client == null) return;
        Endpoint pc = client.pc;
        new AlertDialog.Builder(this).setTitle(pc.label)
            .setItems(new String[]{"重新连接", "扫描或输入新地址", "忘记连接"}, (d, which) ->
                new AlertDialog.Builder(this).setMessage("离开当前页面将清空未发送的草稿。")
                    .setPositiveButton("继续", (confirm, button) -> {
                        if (which == 0) connect(pc);
                        else if (which == 1) pairing();
                        else {
                            try { DeviceKey.forget(pc); }
                            catch (Exception e) { message("请在电脑端撤销此手机的共享授权"); }
                            preferences.edit().remove("pc").apply();
                            // Keep local shortcuts and any other computer's pairing data.
                            web.evaluateJavascript("localStorage.removeItem('phonemic.pc_public_key')",
                                result -> { if (client != null && client.pc == pc) pairing(); });
                        }
                    }).setNegativeButton("取消", null).show())
            .setNegativeButton("返回", null).show();
    }
    private void refreshShare() {
        if (shareBar == null) return;
        updateFullscreen();
        shareBar.setVisibility(shared == null ? View.GONE : View.VISIBLE);
        if (shared != null) addToDraft.setText(shared.label());
        addToDraft.setEnabled(true);
    }
    private void importShare() {
        LocalClient page = client;
        if (page == null || shared == null || page.incoming != null) return;
        page.incoming = shared.forImport();
        addToDraft.setText("正在加入草稿…");
        addToDraft.setEnabled(false);
        web.evaluateJavascript(page.incoming.script(), started -> {
            if (page != client) return;
            if ("true".equals(started)) checkStatus(page, 500);
            else {
                page.incoming = null;
                message("请先完成配对，返回可编辑的输入框");
                refreshShare();
            }
        });
    }
    private void checkStatus(LocalClient page, int attempts) {
        if (page != client) return;
        web.evaluateJavascript("window._pmImport", status -> {
            if (page != client) return;
            if (page.incoming != null && ("\"" + page.incoming.token + "\"").equals(status) && attempts > 0) {
                web.postDelayed(() -> checkStatus(page, attempts - 1), 180);
                return;
            }
            if ("\"ok\"".equals(status)) shared = null;
            else {
                web.evaluateJavascript("window._pmImport='cancelled'", null);
                message("导入失败，请检查图片格式、草稿长度和连接");
            }
            page.incoming = null;
            refreshShare();
        });
    }

    private void camera(int request) {
        if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{ Manifest.permission.CAMERA }, request);
            return;
        }
        if (request == SCAN) {
            startActivityForResult(new Intent(this, ScannerActivity.class), SCAN);
            return;
        }
        if (chooser == null) return;
        try {
            cameraOutput = PhotoProvider.reserve(this);
            Intent capture = new Intent(MediaStore.ACTION_IMAGE_CAPTURE)
                .putExtra(MediaStore.EXTRA_OUTPUT, cameraOutput)
                .addFlags(GRANTS);
            capture.setClipData(ClipData.newRawUri("PhoneMic", cameraOutput));
            startActivityForResult(capture, CAMERA);
        } catch (RuntimeException | IOException error) {
            finishChooser(null);
            message("无法启动相机，请从相册选择图片");
        }
    }
    @Override public void onRequestPermissionsResult(int request, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(request, permissions, results);
        if (request != CAMERA && request != SCAN) return;
        if (results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) camera(request);
        else {
            if (request == CAMERA) finishChooser(null);
            message(request == CAMERA ? "可改用相册选择图片" : "可改为手动输入电脑地址");
        }
    }
    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request == SCAN) {
            if (result == RESULT_OK && data != null) confirm(data.getStringExtra("pc"));
            return;
        }
        if (request != CAMERA && request != PICK) return;
        if (result != RESULT_OK) { finishChooser(null); return; }
        if (request == CAMERA) { finishChooser(cameraOutput == null ? null : new Uri[]{cameraOutput}); return; }
        try {
            ArrayList<Uri> uris = new ArrayList<>();
            ClipData clip = data.getClipData();
            if (clip != null) {
                if (clip.getItemCount() > 4) throw new IllegalArgumentException();
                for (int i = 0; i < clip.getItemCount(); i++) uris.add(clip.getItemAt(i).getUri());
            } else uris.add(data.getData());
            for (Uri uri : uris) if (!Share.hasGrant(this, uri)) throw new IllegalArgumentException();
            finishChooser(uris.toArray(new Uri[0]));
        } catch (RuntimeException invalid) {
            finishChooser(null);
            message("请使用系统选择器，图片最多 4 张");
        }
    }
    private void finishChooser(Uri[] values) {
        if (cameraOutput != null) revokeUriPermission(cameraOutput, GRANTS);
        cameraOutput = null;
        ValueCallback<Uri[]> cb = chooser;
        chooser = null;
        if (cb != null) cb.onReceiveValue(values);
    }
    private void closePage() {
        if (web == null) return;
        stopDesktop();
        finishChooser(null);
        client.incoming = null;
        if (client.bridge!=null) client.bridge.close();
        client.bridge=null;
        client = null;
        browserFrame.removeView(web);
        root.removeView(browserFrame);
        browserFrame=null;
        web.destroy();
        web = null;
        deviceHeader = null;
        if (!isFinishing() && !isDestroyed()) updateFullscreen();
        shareBar = null;
        clearPhotos();
    }
    private void clearPhotos() {
        File[] photos = getCacheDir().listFiles((dir, name) -> name.matches("[a-f0-9-]{36}[.]jpg"));
        if (photos != null) for (File photo : photos) photo.delete();
    }
    private void stopDesktop() {
        if (web != null) web.evaluateJavascript("window.phoneMicStopDesktop?.()", null);
    }
    @Override protected void onPause() {
        if (web != null) {
            if (client.bridge!=null) client.bridge.pause();
            stopDesktop();
            web.onPause();
        }
        super.onPause();
    }
    @Override protected void onResume() {
        super.onResume();
        if (web!=null) {
            if (client.bridge!=null) client.bridge.resume();
            web.onResume();
        }
    }
    @Override protected void onDestroy() { closePage(); super.onDestroy(); }
}
