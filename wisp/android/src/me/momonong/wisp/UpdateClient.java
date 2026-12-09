package me.momonong.wisp;

import android.content.Context;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.Signature;
import android.os.Build;
import android.os.SystemClock;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.Arrays;

import javax.net.ssl.HttpsURLConnection;

final class UpdateClient {
    private static final int MAX_MANIFEST = 4096;
    private static final long MAX_APK = 64L * 1024 * 1024;

    private final Context context;

    UpdateClient(Context context) {
        this.context = context.getApplicationContext();
    }

    static final class Failure extends IOException {
        Failure(String message) { super(message); }
    }

    static final class Release {
        final long number;
        final String name;
        final String file;
        final String sha256;
        final long size;

        Release(JSONObject json) throws JSONException, IOException {
            number = integer(json, "versionCode");
            name = json.getString("versionName");
            file = json.getString("file");
            sha256 = json.getString("sha256");
            size = integer(json, "size");
            if (number < 1 || number > 2100000000
                    || !name.matches("[0-9]{1,6}(\\.[0-9]{1,6}){2}")
                    || !file.equals("Wisp-Android-" + name + ".apk")
                    || !sha256.matches("[a-f0-9]{64}") || size < 1 || size > MAX_APK) {
                throw new Failure("更新資料格式無效。");
            }
        }

        private static long integer(JSONObject json, String key) throws JSONException, IOException {
            Object value = json.get(key);
            if (!(value instanceof Integer) && !(value instanceof Long)) {
                throw new Failure("更新資料格式無效。");
            }
            return ((Number) value).longValue();
        }
    }

    String installedVersion() {
        try {
            return context.getPackageManager().getPackageInfo(context.getPackageName(), 0).versionName;
        } catch (PackageManager.NameNotFoundException error) {
            throw new IllegalStateException(error);
        }
    }

    Release check() throws IOException, PackageManager.NameNotFoundException {
        HttpsURLConnection connection = connect(new URL(UpdateSource.MANIFEST));
        try (InputStream source = connection.getInputStream()) {
            ByteArrayOutputStream output = new ByteArrayOutputStream();
            byte[] buffer = new byte[1024];
            long deadline = SystemClock.elapsedRealtime() + 20000;
            for (int count; (count = source.read(buffer)) != -1; ) {
                checkInterrupted(deadline);
                if (output.size() + count > MAX_MANIFEST) throw new Failure("更新資料格式無效。");
                output.write(buffer, 0, count);
            }
            Release release = new Release(new JSONObject(new String(output.toByteArray(), StandardCharsets.UTF_8)));
            PackageInfo installed = context.getPackageManager().getPackageInfo(context.getPackageName(), 0);
            return release.number > versionCode(installed) ? release : null;
        } catch (JSONException error) {
            throw new Failure("更新資料格式無效。");
        } finally {
            connection.disconnect();
        }
    }

    void download(Release release) throws IOException, PackageManager.NameNotFoundException {
        File target = UpdateFileProvider.apk(context);
        File directory = target.getParentFile();
        if (!directory.isDirectory() && !directory.mkdirs()) throw new Failure("無法建立更新暫存資料夾。");
        File temporary = File.createTempFile("download-", ".apk", directory);
        try {
            downloadTo(release, temporary);
            verifyArchive(release, temporary);
            Files.move(temporary.toPath(), target.toPath(), StandardCopyOption.ATOMIC_MOVE,
                    StandardCopyOption.REPLACE_EXISTING);
        } finally {
            Files.deleteIfExists(temporary.toPath());
        }
    }

    private void downloadTo(Release release, File temporary) throws IOException {
        URL address = new URL(new URL(UpdateSource.MANIFEST), release.file);
        HttpsURLConnection connection = connect(address);
        try (InputStream source = connection.getInputStream(); FileOutputStream output = new FileOutputStream(temporary)) {
            long length = connection.getContentLengthLong();
            if (length >= 0 && length != release.size) throw new Failure("更新檔大小不符。");
            MessageDigest digest = sha256Digest();
            byte[] buffer = new byte[16384];
            long bytes = 0;
            long deadline = SystemClock.elapsedRealtime() + 120000;
            for (int count; (count = source.read(buffer)) != -1; ) {
                checkInterrupted(deadline);
                bytes += count;
                if (bytes > release.size) throw new Failure("更新檔大小不符。");
                digest.update(buffer, 0, count);
                output.write(buffer, 0, count);
            }
            if (bytes != release.size || !hex(digest.digest()).equals(release.sha256)) {
                throw new Failure("更新檔完整性驗證失敗。");
            }
        } finally {
            connection.disconnect();
        }
    }

    private void verifyArchive(Release release, File apk) throws IOException, PackageManager.NameNotFoundException {
        PackageManager manager = context.getPackageManager();
        int flags = Build.VERSION.SDK_INT >= 28 ? PackageManager.GET_SIGNING_CERTIFICATES : PackageManager.GET_SIGNATURES;
        PackageInfo installed = manager.getPackageInfo(context.getPackageName(), flags);
        PackageInfo archive = manager.getPackageArchiveInfo(apk.getAbsolutePath(), flags);
        if (archive == null || !context.getPackageName().equals(archive.packageName)
                || versionCode(archive) != release.number || !release.name.equals(archive.versionName)
                || release.number <= versionCode(installed)) {
            throw new Failure("更新檔的應用程式或版本不符。");
        }
        Signature[] expected = signers(installed);
        Signature[] actual = signers(archive);
        if (expected == null || expected.length != 1 || !Arrays.equals(expected, actual)) {
            throw new Failure("更新檔的簽章與目前的 Wisp 不符。");
        }
    }

    static long versionCode(PackageInfo info) {
        return Build.VERSION.SDK_INT >= 28 ? info.getLongVersionCode() : info.versionCode;
    }

    private static Signature[] signers(PackageInfo info) {
        if (Build.VERSION.SDK_INT < 28) return info.signatures;
        return info.signingInfo == null ? null : info.signingInfo.getApkContentsSigners();
    }

    private static HttpsURLConnection connect(URL address) throws IOException {
        if (!"https".equals(address.getProtocol()) || address.getUserInfo() != null) throw new Failure("更新入口無效。");
        HttpsURLConnection connection = (HttpsURLConnection) address.openConnection();
        connection.setInstanceFollowRedirects(false);
        connection.setConnectTimeout(8000);
        connection.setReadTimeout(15000);
        connection.setUseCaches(false);
        connection.setRequestProperty("Accept-Encoding", "identity");
        try {
            int status = connection.getResponseCode();
            if (status == 404 || status == 410) throw new Failure("更新入口目前沒有可下載的版本。");
            if (status == 401 || status == 403) throw new Failure("這台手機目前無法存取更新入口。");
            if (status != 200) throw new Failure("更新入口暫時無法使用。");
            return connection;
        } catch (IOException error) {
            connection.disconnect();
            throw error;
        }
    }

    private static void checkInterrupted(long deadline) throws IOException {
        if (Thread.currentThread().isInterrupted() || SystemClock.elapsedRealtime() >= deadline) {
            throw new Failure("更新操作已逾時或中止。");
        }
    }

    private static MessageDigest sha256Digest() {
        try {
            return MessageDigest.getInstance("SHA-256");
        } catch (NoSuchAlgorithmException error) {
            throw new AssertionError(error);
        }
    }

    private static String hex(byte[] bytes) {
        String digits = "0123456789abcdef";
        StringBuilder result = new StringBuilder(bytes.length * 2);
        for (byte value : bytes) {
            result.append(digits.charAt((value & 0xff) >> 4));
            result.append(digits.charAt(value & 0x0f));
        }
        return result.toString();
    }
}
