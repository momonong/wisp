# Wisp Android 預覽版

Wisp Android 0.1.12 的專案首頁會顯示類別標題與專案數。點標題可收合或展開，點「全部收合」或「全部展開」可一次調整多個類別。

在同一個 Wisp profile 上，電腦和手機會共用專案首頁的收合狀態。手機停留在首頁時約每 12 秒更新一次，重新開啟首頁也會更新。若連線中斷，手機會按配對保留尚未送出的變更，連線恢復後在首頁補送。同一類別已有較新的設定時，以伺服器為準。舊版伺服器仍使用手機本機設定。首次同步時，若伺服器尚無設定，會沿用先同步的裝置上已收合的類別。

搜尋或篩選期間會暫時展開符合的類別，清除條件後還原。點「全部類別」選一類，或輸入專案名稱縮小範圍。返回首頁會保留這次的篩選。電腦版調整類別後，在手機首頁點「⋮ → 更新專案」。尚未設定類別的專案列在「未設類別」，沒有指定專案的對話仍從「其他 → 未分類」進入。

同一段對話中也可以翻閱較早的任務卡。從專案打開舊對話，點「查看這段對話的任務卡」，選擇一張卡就能讀取原始目標、驗收條件和 Goal 文件。對話接續後也能查到之前的卡片。沿用原有配對和對話。

開啟預設工作區時，第一次會顯示十碼配對碼。在 4090 的應用程式選單開啟「Wisp 手機配對」，輸入自己手機畫面上的代碼，回手機點「已核准，進入工作區」。之後開啟 App，使用 Android 系統指紋或支援的強式生物辨識即可進入 morris 的工作區。手機更換金鑰或重新安裝時需再次配對。一般瀏覽器沿用網站原有登入。

配對後，預設開啟專案清單。點資料夾即可看到對話的標題與一行摘要，再開啟原對話。可在資料夾內新增空白對話，或從「新增專案」建立專案與第一段對話。在既有對話點「變更專案」即可重新分類。從「我的任務」可查看保留的任務卡、驗收條件與 Goal 文件。「已封存對話」可唯讀開啟原對話。「其他操作」中的「完整工作區」可開啟網頁版的進階操作。

手機工作區頂端的「手機設定」可變更 HTTPS 連線位置及檢查更新。已啟用 Wisp Core 桌面外掛的工作區，也可從設定列表開啟「Wisp 手機設定」。離線時可長按手機桌面的 Wisp 圖示選「Wisp 設定」。自訂 HTTPS 位置沿用瀏覽器及該網站的登入方式。

在手機和 iPad 開同一個 Wisp profile，會看到相同的對話與任務卡。服務端更新 Wisp Core 後，輸入區旁的「專案」會顯示專案對話，並可更改分類。iPad 可從 Safari 的「分享」選「加入主畫面」。

## App 內更新

在 Wisp 手機設定的「應用程式更新」列點「檢查更新」。有新版時點「下載更新」，首次使用請在 Android 設定允許 Wisp 安裝應用程式，再確認更新。App 會核對 APK 大小、SHA-256、套件名稱、版本及目前安裝的簽章。更新檔由 [固定的 HTTPS 版本清單](https://momonong.me/sites/wisp/android/latest.json) 提供。

## 建置與驗證

使用 Python 3、JDK 17、Android SDK Platform 35 或 36 和 Android SDK Build Tools 35 或 36。編譯、對齊與簽名會在同一個命令完成，輸出支援 Android 8.0 以上。升級既有安裝時，沿用原本的預覽簽名金鑰與密碼。建置工具會提示輸入密碼，自動建置可由秘密管理工具提供環境變數 `WISP_ANDROID_KEYSTORE_PASSWORD`。金鑰保存在原始碼目錄外。

```text
python wisp/android/build-apk.py --java-home /path/to/jdk-17 --build-tools /path/to/build-tools/36.0.0 --android-jar /path/to/platforms/android-36/android.jar --preview-keystore /private/path/wisp-preview.p12 --output /path/to/Wisp-Android.apk
```

建置第一次從 Maven Central 下載 SHA-256 固定的 Java-WebSocket 與 SLF4J。離線建置可用 WISP_ANDROID_DEPENDENCIES 指向已快取的相同版本。

發佈更新時，遞增 `AndroidManifest.xml` 的 `versionCode` 並更新三段式 `versionName`。沿用使用者已安裝版本的簽名金鑰，將輸出命名為 `Wisp-Android-<versionName>.apk`，並加上 `--emit-latest /path/to/latest.json`。先發佈版本化 APK 並從公開網址核對大小及 SHA-256，再原子替換同資料夾的 `latest.json`。保留既有版本化 APK，讓已開始的下載仍可完成。
