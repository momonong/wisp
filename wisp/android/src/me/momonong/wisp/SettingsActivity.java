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
import android.widget.ScrollView;
import android.widget.TextView;

import java.io.IOException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class SettingsActivity extends Activity {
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
        settings = getSharedPreferences(GatewayAddress.PREFS, MODE_PRIVATE);

        setContentView(R.layout.settings);
        ScrollView screen = findViewById(R.id.settings_screen);
        int paper = getColor(R.color.entry_paper);
        if (Build.VERSION.SDK_INT < 35) {
            getWindow().setStatusBarColor(paper);
            getWindow().setNavigationBarColor(paper);
        }
        if (Build.VERSION.SDK_INT >= 29) getWindow().setNavigationBarContrastEnforced(false);
        getWindow().getDecorView().setSystemUiVisibility(
                View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR);
        if (Build.VERSION.SDK_INT >= 35) {
            screen.setOnApplyWindowInsetsListener((view, insets) -> {
                Insets safe = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
                view.setPadding(safe.left, safe.top, safe.right, safe.bottom);
                return insets;
            });
        }
        findViewById(R.id.back).setOnClickListener(view -> finish());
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
        if (state == null) {
            Uri target = getIntent().getData();
            if (Uri.parse("wisp://settings/connection").equals(target)) {
                editGateway();
            } else if (Uri.parse("wisp://settings/updates").equals(target)) {
                updateButton.requestFocus();
            }
            if (getIntent().getBooleanExtra(MainActivity.BROWSER_UNAVAILABLE, false)) {
                new AlertDialog.Builder(this).setTitle("無法開啟工作區")
                        .setMessage("請安裝或啟用支援 HTTPS 的瀏覽器，再重新開啟 Wisp。")
                        .setPositiveButton("知道了", null).show();
            }
        }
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
        return settings.getString(GatewayAddress.URL_KEY, GatewayAddress.DEFAULT);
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
            boolean changed = !value.equals(gateway());
            settings.edit().putString(GatewayAddress.URL_KEY, value).apply();
            endpoint.setText(value);
            dialog.dismiss();
            if (changed) {
                startActivity(new Intent(this, MainActivity.class)
                        .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP));
                finish();
            }
        }));
        dialog.show();
    }

    private int dp(int value) {
        return Math.round(getResources().getDisplayMetrics().density * value);
    }

}
