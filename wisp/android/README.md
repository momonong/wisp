# Wisp Android 預覽版

點 Wisp 圖示會直接開啟上次的工作區，預設為[Wisp 遠端入口](https://momonong.me/wisp/)。瀏覽器沿用原有登入和 Cookie；App 只儲存入口網址。在已更新 Wisp Core 的 Android 工作區，開啟「設定 → Wisp 手機設定」即可變更 HTTPS 連線位置或查看應用程式更新。使用支援 Custom Tabs 的瀏覽器時，工作區右上方選單也有「Wisp 設定」。離線或工作區尚未登入時，可長按手機桌面的 Wisp 圖示選「Wisp 設定」。儲存新位置後會直接開啟該工作區。

在手機和 iPad 開同一個 Wisp profile，會看到相同的對話與任務卡。服務端更新 Wisp Core 後，輸入區旁的「專案」會顯示專案對話，並可更改分類。iPad 可從 Safari 的「分享」選「加入主畫面」。

## App 內更新

在 Wisp 手機設定的「應用程式更新」列點「檢查更新」。有新版時點「下載更新」，首次使用請在 Android 設定允許 Wisp 安裝應用程式，再確認更新。App 會核對 APK 大小、SHA-256、套件名稱、版本及目前安裝的簽章。更新檔由 [固定的 HTTPS 版本清單](https://momonong.me/sites/wisp/android/latest.json) 提供，Wisp 的工作區仍使用原有登入。

## 建置與驗證

使用 Python 3、JDK 17、Android SDK Platform 35 或 36 和 Android SDK Build Tools 35 或 36。編譯、對齊與簽名會在同一個命令完成，輸出支援 Android 8.0 以上。升級既有安裝時，沿用原本的預覽簽名金鑰與密碼。建置工具會提示輸入密碼，自動建置可由秘密管理工具提供環境變數 `WISP_ANDROID_KEYSTORE_PASSWORD`。金鑰保存在原始碼目錄外。

```text
python wisp/android/build-apk.py --java-home /path/to/jdk-17 --build-tools /path/to/build-tools/36.0.0 --android-jar /path/to/platforms/android-36/android.jar --preview-keystore /private/path/wisp-preview.p12 --output /path/to/Wisp-Android.apk
```

發佈更新時，遞增 `AndroidManifest.xml` 的 `versionCode` 並更新三段式 `versionName`。沿用使用者已安裝版本的簽名金鑰，將輸出命名為 `Wisp-Android-<versionName>.apk`，並加上 `--emit-latest /path/to/latest.json`。先發佈版本化 APK 並從公開網址核對大小及 SHA-256，再原子替換同資料夾的 `latest.json`。保留既有版本化 APK，讓已開始的下載仍可完成。
