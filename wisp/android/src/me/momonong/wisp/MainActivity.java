package me.momonong.wisp;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Insets;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.text.InputType;
import android.view.View;
import android.view.WindowInsets;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.io.IOException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class MainActivity extends Activity {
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

        setContentView(R.layout.entry);
        ScrollView screen = findViewById(R.id.entry_screen);
        LinearLayout brand = findViewById(R.id.brand);
        int paper = getColor(R.color.entry_paper);
        if (Build.VERSION.SDK_INT < 35) {
            getWindow().setStatusBarColor(getColor(R.color.entry_dark));
            getWindow().setNavigationBarColor(paper);
        }
        if (Build.VERSION.SDK_INT >= 29) getWindow().setNavigationBarContrastEnforced(false);
        getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR);
        if (Build.VERSION.SDK_INT >= 35) {
            screen.setOnApplyWindowInsetsListener((view, insets) -> {
                Insets safe = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
                view.setPadding(safe.left, 0, safe.right, safe.bottom);
                brand.setPadding(0, dp(28) + safe.top, 0, dp(22));
                return insets;
            });
        }
        findViewById(R.id.open_workspace).setOnClickListener(view -> openWisp());
        endpoint = findViewById(R.id.endpoint);
        endpoint.setText(gateway());
        findViewById(R.id.edit_endpoint).setOnClickListener(view -> editGateway());
        updateClient = new UpdateClient(this);
        updateStatus = findViewById(R.id.update_status);
        updateStatus.setText(updateClient.installedVersion());
        updateButton = findViewById(R.id.update_button);
        updateButton.setOnClickListener(view -> {
            if (readyToInstall) installUpdate();
            else checkUpdate();
        });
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
        extras.putInt("android.support.customtabs.extra.TOOLBAR_COLOR", getColor(R.color.entry_dark));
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

}
