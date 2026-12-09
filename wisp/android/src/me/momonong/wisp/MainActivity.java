package me.momonong.wisp;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.Insets;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.io.IOException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class MainActivity extends Activity {
    private static final int BACKGROUND = Color.rgb(17, 21, 28);
    private static final int CARD = Color.rgb(27, 33, 44);
    private static final int ACCENT = Color.rgb(176, 214, 255);
    private static final int BODY_TEXT = Color.rgb(185, 198, 217);
    private static final String URL_KEY = "gateway_url";
    private static final int ALLOW_UPDATES = 12;
    private static final int CONFIRM_UPDATE = 13;

    private SharedPreferences settings;
    private TextView endpoint;
    private final ExecutorService updateWorker = Executors.newSingleThreadExecutor();
    private UpdateClient updateClient;
    private Button updateButton;
    private TextView updateStatus;
    private boolean readyToInstall;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        settings = getSharedPreferences("wisp", MODE_PRIVATE);

        ScrollView screen = new ScrollView(this);
        screen.setFillViewport(true);
        screen.setBackgroundColor(BACKGROUND);
        if (Build.VERSION.SDK_INT >= 35) {
            screen.setOnApplyWindowInsetsListener((view, insets) -> {
                Insets safe = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
                view.setPadding(safe.left, safe.top, safe.right, safe.bottom);
                return insets;
            });
        }
        setContentView(screen);

        FrameLayout center = new FrameLayout(this);
        center.setPadding(dp(24), dp(24), dp(24), dp(24));
        screen.addView(center);
        LinearLayout panel = new LinearLayout(this) {
            @Override protected void onMeasure(int width, int height) {
                int cap = Math.min(View.MeasureSpec.getSize(width), dp(440));
                super.onMeasure(View.MeasureSpec.makeMeasureSpec(cap, View.MeasureSpec.EXACTLY), height);
            }
        };
        panel.setPadding(dp(22), dp(24), dp(22), dp(20));
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setBackground(rounded(CARD, 24));
        center.addView(panel, new FrameLayout.LayoutParams(-1, -2, Gravity.CENTER));

        ImageView icon = new ImageView(this);
        icon.setImageResource(R.drawable.wisp_icon);
        icon.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        panel.addView(icon, new LinearLayout.LayoutParams(dp(56), dp(56)));

        TextView title = text("Wisp", 34, Color.WHITE);
        title.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        if (Build.VERSION.SDK_INT >= 28) title.setAccessibilityHeading(true);
        add(panel, title, 12);
        add(panel, text("在手機接續專案對話、查看任務和處理審批。", 15, BODY_TEXT), 6);
        Button open = button("開啟 Wisp", true);
        open.setOnClickListener(view -> openWisp());
        add(panel, open, 22);
        endpoint = text(gateway(), 14, BODY_TEXT);
        endpoint.setTextIsSelectable(true);
        add(panel, endpoint, 18);
        Button edit = button("變更連線位置", false);
        edit.setOnClickListener(view -> editGateway());
        add(panel, edit, 8);
        updateClient = new UpdateClient(this);
        updateButton = button("檢查更新", false);
        updateButton.setOnClickListener(view -> {
            if (readyToInstall) installUpdate();
            else checkUpdate();
        });
        add(panel, updateButton, 8);
        updateStatus = text("版本 " + updateClient.installedVersion(), 14, BODY_TEXT);
        updateStatus.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        add(panel, updateStatus, 4);
    }

    private void checkUpdate() {
        updateButton.setEnabled(false);
        updateStatus.setText("正在檢查更新…");
        updateWorker.execute(() -> {
            try {
                UpdateClient.Release release = updateClient.check();
                runOnUiThread(() -> {
                    if (isFinishing() || isDestroyed()) return;
                    updateButton.setEnabled(true);
                    if (release == null) {
                        updateStatus.setText("已是最新版 · " + updateClient.installedVersion());
                        return;
                    }
                    updateStatus.setText("可更新至 " + release.name);
                    new AlertDialog.Builder(this).setTitle("Wisp " + release.name + " 可更新")
                            .setMessage("下載後，由 Android 確認安裝。")
                            .setNegativeButton("稍後", null)
                            .setPositiveButton("下載更新", (dialog, which) -> downloadUpdate(release)).show();
                });
            } catch (IOException | PackageManager.NameNotFoundException error) {
                updateFailed(error);
            }
        });
    }

    private void downloadUpdate(UpdateClient.Release release) {
        updateButton.setEnabled(false);
        updateStatus.setText("正在下載並驗證 Wisp " + release.name + "…");
        updateWorker.execute(() -> {
            try {
                updateClient.download(release);
                runOnUiThread(() -> {
                    if (isFinishing() || isDestroyed()) return;
                    readyToInstall = true;
                    updateButton.setText("安裝更新");
                    updateButton.setEnabled(true);
                    updateStatus.setText("Wisp " + release.name + " 已下載並驗證。");
                    installUpdate();
                });
            } catch (IOException | PackageManager.NameNotFoundException error) {
                updateFailed(error);
            }
        });
    }

    private void updateFailed(Exception error) {
        runOnUiThread(() -> {
            if (isFinishing() || isDestroyed()) return;
            updateButton.setEnabled(true);
            updateStatus.setText(error instanceof UpdateClient.Failure ? error.getMessage() : "無法完成更新，請稍後重試。");
        });
    }

    private void installUpdate() {
        if (!UpdateFileProvider.apk(this).isFile()) {
            readyToInstall = false;
            updateButton.setText("檢查更新");
            updateStatus.setText("請重新下載更新檔。");
            return;
        }
        if (!getPackageManager().canRequestPackageInstalls()) {
            new AlertDialog.Builder(this).setTitle("允許 Wisp 安裝更新")
                    .setMessage("首次使用時，請在 Android 設定中允許 Wisp 安裝此更新。")
                    .setNegativeButton("稍後", null).setPositiveButton("開啟設定", (dialog, which) -> {
                        Intent permissions = new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                                Uri.parse("package:" + getPackageName()));
                        try {
                            startActivityForResult(permissions, ALLOW_UPDATES);
                        } catch (ActivityNotFoundException error) {
                            updateStatus.setText("這台手機目前不允許從 Wisp 安裝更新。");
                        }
                    }).show();
            return;
        }
        Intent installer = new Intent(Intent.ACTION_VIEW)
                .setDataAndType(UpdateFileProvider.URI, UpdateFileProvider.MIME)
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        try {
            startActivityForResult(installer, CONFIRM_UPDATE);
        } catch (ActivityNotFoundException | SecurityException error) {
            updateStatus.setText("無法開啟 Android 安裝確認畫面。");
        }
    }

    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request == ALLOW_UPDATES && readyToInstall && getPackageManager().canRequestPackageInstalls()) {
            installUpdate();
        }
    }

    @Override protected void onDestroy() {
        updateWorker.shutdownNow();
        super.onDestroy();
    }

    private String gateway() {
        return settings.getString(URL_KEY, GatewayAddress.DEFAULT);
    }

    private void openWisp() {
        Uri uri = Uri.parse(GatewayAddress.httpsUrl(gateway()));
        Intent open = new Intent(Intent.ACTION_VIEW, uri);
        open.addCategory(Intent.CATEGORY_BROWSABLE);
        // Custom Tabs use the browser's TLS, credentials and cookies. Browsers that
        // don't implement the extras still handle an ordinary HTTPS view intent.
        Bundle extras = new Bundle();
        extras.putBinder("android.support.customtabs.extra.SESSION", null);
        extras.putInt("android.support.customtabs.extra.TOOLBAR_COLOR", BACKGROUND);
        extras.putInt("android.support.customtabs.extra.TITLE_VISIBILITY", 1);
        open.putExtras(extras);
        try {
            startActivity(open);
        } catch (ActivityNotFoundException error) {
            new AlertDialog.Builder(this).setMessage("請先安裝支援 HTTPS 的瀏覽器。")
                    .setPositiveButton("關閉", null).show();
        }
    }

    private void editGateway() {
        EditText input = new EditText(this);
        input.setHint("https://你的 Wisp 主機/");
        input.setContentDescription("Wisp HTTPS 網址");
        input.setText(gateway());
        input.setSingleLine(true);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        FrameLayout wrapper = new FrameLayout(this);
        wrapper.setPadding(dp(22), dp(8), dp(22), dp(8));
        wrapper.addView(input);
        AlertDialog dialog = new AlertDialog.Builder(this).setTitle("Wisp 連線位置")
                .setView(wrapper).setNegativeButton("取消", null).setPositiveButton("儲存", null).create();
        dialog.setOnShowListener(ignored -> dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(view -> {
            final String value;
            try {
                value = GatewayAddress.httpsUrl(input.getText().toString());
            } catch (IllegalArgumentException error) {
                input.setError("請輸入 HTTPS 入口的完整網址。");
                return;
            }
            settings.edit().putString(URL_KEY, value).apply();
            endpoint.setText(value);
            dialog.dismiss();
        }));
        dialog.show();
    }

    private int dp(int value) {
        return Math.round(getResources().getDisplayMetrics().density * value);
    }

    private TextView text(String value, int size, int color) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(size);
        view.setTextColor(color);
        return view;
    }

    private Button button(String label, boolean primary) {
        Button button = new Button(this);
        button.setText(label);
        button.setTextSize(16);
        button.setAllCaps(false);
        button.setMinHeight(dp(48));
        button.setTextColor(primary ? BACKGROUND : ACCENT);
        button.setBackgroundTintList(ColorStateList.valueOf(primary ? ACCENT : CARD));
        return button;
    }

    private GradientDrawable rounded(int color, int radius) {
        GradientDrawable result = new GradientDrawable();
        result.setColor(color);
        result.setCornerRadius(dp(radius));
        return result;
    }

    private void add(LinearLayout panel, View view, int margin) {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-1, -2);
        params.topMargin = dp(margin);
        panel.addView(view, params);
    }
}
