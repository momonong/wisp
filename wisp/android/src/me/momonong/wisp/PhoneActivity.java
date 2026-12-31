package me.momonong.wisp;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.hardware.biometrics.BiometricPrompt;
import android.hardware.fingerprint.FingerprintManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.CancellationSignal;
import android.security.keystore.KeyPermanentlyInvalidatedException;
import android.view.Gravity;
import android.view.WindowInsets;
import android.widget.FrameLayout;
import android.view.WindowManager;
import android.webkit.CookieManager;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.LinearLayout;
import android.util.TypedValue;
import android.view.ViewGroup;
import android.widget.TextView;
import java.nio.charset.StandardCharsets;
import java.security.Signature;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class PhoneActivity extends Activity {
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private CancellationSignal prompt;
    private WebView browser;
    private FrameLayout screen;
    private NativeWorkspace nativeWorkspace;
    private String pairingId;
    private int generation;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        screen = new FrameLayout(this);
        screen.setBackgroundColor(getColor(R.color.entry_paper));
        setContentView(screen);
        if (Build.VERSION.SDK_INT >= 35) {
            screen.setOnApplyWindowInsetsListener((view, insets) -> {
                android.graphics.Insets bars = insets.getInsets(WindowInsets.Type.systemBars()
                        | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom);
                return WindowInsets.CONSUMED;
            });
            screen.requestApplyInsets();
        }
    }

    @Override protected void onStart() {
        super.onStart();
        begin();
    }

    @Override protected void onStop() {
        generation++;
        if (prompt != null) prompt.cancel();
        prompt = null;
        if (nativeWorkspace != null) nativeWorkspace.lock();
        if (browser != null) {
            browser.stopLoading();
            screen.removeAllViews();
            if (browser.getParent() instanceof ViewGroup) ((ViewGroup) browser.getParent()).removeView(browser);
            browser.destroy();
            browser = null;
        }
        super.onStop();
    }

    @Override protected void onDestroy() {
        if (nativeWorkspace != null) nativeWorkspace.destroy();
        worker.shutdownNow();
        super.onDestroy();
    }

    private void page(String title, String message, String action, Runnable onClick) {
        LinearLayout panel = new LinearLayout(this);
        int pad = (int)(24 * getResources().getDisplayMetrics().density);
        panel.setPadding(pad,pad,pad,pad);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setGravity(Gravity.CENTER);
        panel.setBackgroundColor(getColor(R.color.entry_dark));
        TextView heading = new TextView(this);
        heading.setText(title);
        heading.setTextColor(Color.WHITE);
        heading.setTextSize(24);
        panel.addView(heading);
        TextView detail = new TextView(this);
        detail.setText(message);
        detail.setGravity(Gravity.CENTER);
        detail.setTextColor(Color.WHITE);
        detail.setPadding(0,pad,0,pad);
        panel.addView(detail);
        if (action != null) {
            Button button = new Button(this);
            button.setText(action);
            button.setOnClickListener(v -> onClick.run());
            panel.addView(button);
        }
        Button settings = new Button(this);
        settings.setText("Wisp 設定");
        settings.setOnClickListener(v -> startActivity(new Intent(this,SettingsActivity.class)));
        panel.addView(settings);
        screen.removeAllViews();
        screen.addView(panel);
    }

    private void begin() {
        int turn = ++generation;
        page("Wisp", "正在連到 4090 工作區…", null, null);
        worker.execute(() -> {
            try {
                PhoneKey key = new PhoneKey();
                org.json.JSONObject result = PhoneLogin.begin(key);
                runOnUiThread(() -> {
                    if (generation != turn) return;
                    String code = result.optString("code");
                    if (code.matches("[0-9A-F]{10}")) {
                        page("在 4090 核准這支手機", "配對碼　" + code + "\n\n在 4090 的「Wisp 手機配對」輸入這組代碼。代碼有效十分鐘。",
                                "已核准，進入工作區", this::begin);
                    } else if (result.optString("challenge").matches("[A-Za-z0-9_-]{43}")) {
                        fingerprint(turn, key, result.optString("challenge"));
                    } else failure(turn);
                });
            } catch (Exception error) { runOnUiThread(() -> failure(turn)); }
        });
    }

    private void failure(int turn) {
        if (generation == turn)
            page("未能進入工作區", "請確認手機已設定指紋、4090 在線上，然後再試一次。", "重新連線", this::begin);
    }

    private void fingerprint(int turn, PhoneKey key, String nonce) {
        try {
            Signature signer = key.signer();
            prompt = new CancellationSignal();
            if (Build.VERSION.SDK_INT >= 28) {
                BiometricPrompt.Builder builder = new BiometricPrompt.Builder(this)
                        .setTitle("登入 Wisp").setSubtitle("開啟 morris 的工作區")
                        .setNegativeButton("取消", getMainExecutor(), (d,w) -> failure(turn));
                if (Build.VERSION.SDK_INT >= 30)
                    builder.setAllowedAuthenticators(android.hardware.biometrics.BiometricManager.Authenticators.BIOMETRIC_STRONG);
                builder.build().authenticate(new BiometricPrompt.CryptoObject(signer),prompt,getMainExecutor(),
                    new BiometricPrompt.AuthenticationCallback() {
                        @Override public void onAuthenticationSucceeded(BiometricPrompt.AuthenticationResult r) {
                            complete(turn, key, nonce, r.getCryptoObject().getSignature());
                        }
                        @Override public void onAuthenticationError(int n, CharSequence message) { failure(turn); }
                    });
            } else {
                FingerprintManager fp = getSystemService(FingerprintManager.class);
                if (fp == null || !fp.hasEnrolledFingerprints()) { failure(turn); return; }
                page("登入 Wisp", "請按手機的指紋感應器。", null, null);
                fp.authenticate(new FingerprintManager.CryptoObject(signer),prompt,0,new FingerprintManager.AuthenticationCallback() {
                    @Override public void onAuthenticationSucceeded(FingerprintManager.AuthenticationResult r) {
                        complete(turn, key, nonce, r.getCryptoObject().getSignature());
                    }
                    @Override public void onAuthenticationError(int n, CharSequence message) { failure(turn); }
                },null);
            }
        } catch (KeyPermanentlyInvalidatedException invalid) {
            page("請重新配對", "手機的生物辨識設定已變更。請在 4090 撤銷舊裝置，再核准新配對碼。", "產生新配對碼", () -> {
                try { PhoneKey.reset(); begin(); } catch (Exception error) { failure(turn); }
            });
        } catch (Exception error) { failure(turn); }
    }

    private void complete(int turn, PhoneKey key, String nonce, Signature signature) {
        if (generation != turn) return;
        worker.execute(() -> {
            try {
                List<String> cookies = PhoneLogin.login(nonce,key.sign(signature,nonce));
                runOnUiThread(() -> {
                    if (generation != turn) return;
                    if (nativeWorkspace != null && !key.id.equals(pairingId)) {
                        nativeWorkspace.destroy();
                        nativeWorkspace = null;
                    }
                    pairingId = key.id;
                    CookieManager jar = CookieManager.getInstance();
                    // This WebView profile is used solely for the Wisp phone workspace.
                    jar.removeAllCookies(done -> installCookies(turn,jar,cookies,0));
                });
            } catch (Exception error) { runOnUiThread(() -> failure(turn)); }
        });
    }

    private void installCookies(int turn, CookieManager jar, List<String> cookies, int index) {
        if (generation != turn) return;
        if (index == cookies.size()) { openWorkspace(turn); return; }
        jar.setCookie(GatewayAddress.DEFAULT, cookies.get(index), ok -> {
            if (ok) installCookies(turn,jar,cookies,index+1);
            else failure(turn);
        });
    }

    private static boolean workspace(Uri uri) {
        String path = uri.getEncodedPath();
        return "https".equals(uri.getScheme()) && "momonong.me".equals(uri.getEncodedAuthority())
                && path != null && (path.equals("/wisp") || path.startsWith("/wisp/"))
                && !path.contains("..") && !path.contains("%2f") && !path.contains("%2F")
                && !path.contains("%5c") && !path.contains("%5C");
    }

    private void openWorkspace(int turn) {
        String cookies = CookieManager.getInstance().getCookie(GatewayAddress.DEFAULT);
        if (cookies == null || cookies.isEmpty()) { failure(turn); return; }
        if (nativeWorkspace == null) {
            nativeWorkspace = new NativeWorkspace(this, screen,
                    () -> startActivity(new Intent(this, SettingsActivity.class)),
                    () -> { nativeWorkspace.lock(); openFullWorkspace(generation); },
                    () -> { nativeWorkspace.lock(); begin(); });
        }
        nativeWorkspace.open(cookies, pairingId);
    }

    private void openFullWorkspace(int turn) {
        browser = new WebView(this);
        WebSettings settings = browser.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        settings.setCacheMode(WebSettings.LOAD_NO_CACHE);
        CookieManager.getInstance().setAcceptThirdPartyCookies(browser,false);
        browser.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                if (request.isForMainFrame() && request.hasGesture()) {
                    for (String path : new String[]{"connection","updates"}) {
                        String expected = "intent://settings/" + path + "#Intent;scheme=wisp;package=me.momonong.wisp;end";
                        if (expected.equals(uri.toString())) {
                            startActivity(new Intent(PhoneActivity.this,SettingsActivity.class)
                                    .setData(Uri.parse("wisp://settings/"+path)));
                            return true;
                        }
                    }
                }
                if (workspace(uri) && "/wisp/login".equals(uri.getPath())) {
                    view.post(() -> { if (generation == turn) recreate(); });
                    return true;
                }
                return !workspace(uri);
            }
            @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                if (workspace(uri) || "blob".equals(uri.getScheme()) || "data".equals(uri.getScheme())) return null;
                return new WebResourceResponse("text/plain", StandardCharsets.UTF_8.name(), 403, "Forbidden",
                        java.util.Collections.emptyMap(), new java.io.ByteArrayInputStream(new byte[0]));
            }
        });
        LinearLayout workspace = new LinearLayout(this);
        workspace.setOrientation(LinearLayout.VERTICAL);
        LinearLayout bar = new LinearLayout(this);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setBackgroundColor(getColor(R.color.entry_dark));
        int margin = Math.round(16 * getResources().getDisplayMetrics().density);
        bar.setPadding(margin, 0, margin / 2, 0);
        TextView brand = new TextView(this);
        brand.setText("Wisp");
        brand.setTextSize(18);
        brand.setTextColor(Color.WHITE);
        bar.addView(brand, new LinearLayout.LayoutParams(0, -2, 1));
        Button mobileSettings = new Button(this, null, android.R.attr.borderlessButtonStyle);
        mobileSettings.setText("手機設定");
        mobileSettings.setTextColor(Color.WHITE);
        mobileSettings.setMinHeight(Math.round(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP,
                48, getResources().getDisplayMetrics())));
        mobileSettings.setOnClickListener(v -> startActivity(new Intent(this, SettingsActivity.class)));
        bar.addView(mobileSettings);
        workspace.addView(bar, new LinearLayout.LayoutParams(-1, -2));
        workspace.addView(browser, new LinearLayout.LayoutParams(-1, 0, 1));
        screen.removeAllViews();
        screen.addView(workspace);
        browser.loadUrl(GatewayAddress.DEFAULT);
    }

    @Override public void onBackPressed() {
        if (browser != null && browser.canGoBack()) browser.goBack();
        else if (browser != null) {
            if (browser.getParent() instanceof ViewGroup) ((ViewGroup) browser.getParent()).removeView(browser);
            browser.destroy();
            browser = null;
            openWorkspace(generation);
        } else if (nativeWorkspace == null || !nativeWorkspace.back()) super.onBackPressed();
    }
}
