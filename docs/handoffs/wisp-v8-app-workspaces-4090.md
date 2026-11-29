# Wisp v8 在 4090 的桌面與工作區驗收

4090 原生 Ubuntu 已安裝 Wisp v8。輸入 `wisp` 或從 Ubuntu 的應用程式清單開啟 **Wisp**，即可使用正式 profile。新對話的「工作區」預設為日常事務。選一個主寫入資料夾即可處理專案，也可另加唯讀資料夾。關閉視窗後，使用者層 gateway 繼續服務。

## 實際交付

| 階段 | 提交 | 已核對的結果 |
| --- | --- | --- |
| v7 日常卡 | `bfcf2da` | 自 `1f5d3f4` 補上日常交付的簽核紀錄。實際模型驗收、398 項測試與正式安裝通過後，遠端 main 由 `41d93d1` 快轉。 |
| v8 規格 | `6fccb51` | 附件逐位元組保存。SHA-256 為 `206b0afdbda5defbd28e3b9611bca6dc73430f6cd2148a608654d38ee8a6c70b`。 |
| v8 桌面 | `3431c4c` | 裸指令管理本機 gateway 並開啟獨立視窗。XDG 註冊保留可辨識的舊捷徑，並將備份保存於專用目錄。 |
| v8 選擇器 | `28737c6` | 每個對話分別選擇資料夾。支援最近使用、書籤、安全瀏覽與完整路徑。 |
| v8 資料夾角色 | `f8146c8` | 建卡時固定主寫入目錄與唯讀清單，規劃、候選副本、工作者、套回與撤回均依卡片角色操作。 |

## v7 真實日常卡

在隔離 profile 使用 `openai-api / gpt-6.2-sol`、推理 `high` 生成耳機送修清單。第一輪共 4 次外呼。驗收時開啟初稿，要求增加「封箱錄影存證」。第二輪沿用同一個 OpenCode session，再用 4 次外呼補上封條編號與影片檔名欄位，並保留原有三節。執行代理依授權檢閱實際 Markdown，透過已安裝 dashboard 的操作 API 送出退回與簽核。另一個程序重新開啟資料庫，讀回 `ACCEPTED` 與 `profile_delivery / APPLIED`。截圖由實際 Webapp 讀回同一張已簽核卡。修訂版 SHA-256 與簽核紀錄相符。[初稿](assets/wisp-v8-app-workspaces/daily-first.md) · [已簽核清單](assets/wisp-v8-app-workspaces/daily-signed.md)

第一輪進入審核與退回後的有效時間均為 19.3396 秒。第二輪的累計值為 35.6386 秒，重開後讀值相同。8 次實際請求全部 HTTP 200 並收到完成事件，總上限為 25 次。此卡與交付物留在隔離驗收資料中，正式六張歷史卡的內容、事件與註記均保持原指紋。

![實際簽核完成的日常卡，顯示批准版本二及交付狀態](assets/wisp-v8-app-workspaces/v8-signed-daily.png)

## 在 Ubuntu 桌面使用

輸入 `wisp` 會檢查 `wisp-gateway.service` 及 profile 的本機控制 socket。服務停止時會自動啟動。按本輪確認的作法，系統 Chrome 以 `--app` 開啟一個 `0600` 的短暫私人登入頁，再於同一視窗進入 `http://127.0.0.1:18766`。啟動器在瀏覽器讀取或逾時後刪除暫存頁。程序參數只帶檔案位置。專用 Chrome 資料目錄屬於目前使用者。

4090 的 GNOME/X11 實測中，裸指令冷啟成功，GIO 開啟捷徑後第二個視窗亦成功。兩者的 `WM_CLASS` 均為 `wisp`，且都列入工作切換器。一般 Chrome 視窗的工具列佔 131 CSS 像素。Wisp 與直接以回環網址啟動的 Chrome App 都是獨立模式，工具列均佔 0 像素。兩個視窗關閉後，gateway 仍以同一 PID 回應。

`wisp install-desktop` 已註冊 `wisp.desktop` 與同名圖示，並通過 `desktop-file-validate`。舊捷徑逐位元組備份於 `~/.local/share/wisp-desktop/backups/wisp.desktop.hermes`，權限為 `0600`。舊版備份目錄保持原狀。4090 已在 Wisp 專用 Chrome profile 啟用桌面插件。若在其他全新瀏覽器 profile 操作，可從 **Capabilities → Plugins → Wisp 開發流程** 啟用 Desktop 開關。可從右側「Wisp 任務」進入工作區。GNOME 可將 Wisp 加入 Dock 最愛，本輪保留使用者既有的最愛排序。

![4090 的正式 Wisp 原生視窗重開後所顯示的日常工作區](assets/wisp-v8-app-workspaces/v8-native-app.png)

## 工作區與權限

在空白對話點「工作區」，即可直接建立日常 Goal。瀏覽器可列出 `~/projects` 的子目錄及 `~/Documents`，也可輸入完整路徑。每個對話允許 0 或 1 個主寫入目錄與最多 16 個唯讀參考。選擇器以開啟的目錄描述符核對掛載身分，排除隱藏或敏感名稱、符號連結與跨掛載的子目錄。

| 實測情境 | 結果 |
| --- | --- |
| 新建空白對話 | 以「日常事務模式」開始，主寫入與唯讀均顯示未設定。連續建立新對話會得到不同的 session。 |
| 選取與重開 | 透過實際介面選「聲音裝置」為主寫入，加入「保固筆記」與「寄送手冊」為唯讀，並把主目錄加為書籤。重開隔離 gateway 後讀回三筆最近使用、一筆書籤與同一組任務卡角色。 |
| 規劃與執行 | 規劃器可依當前對話的主目錄列檔、讀檔與搜尋。卡片核准後，OpenCode 可以用受限工具讀取唯讀參考。僅掛載唯讀資料夾的日常 Goal 可在 profile 內生成交付文件。 |
| 寫入、套回、撤回 | 真實 Bun／OpenCode SDK 以合成模型回應驗證參考資料可讀、寫入受阻、主目錄先走候選副本、範圍擴張仍須批准。測試亦核對拒絕後保留原結果、批准後套回及撤回還原檔案。 |

![空白對話中的日常工作區](assets/wisp-v8-app-workspaces/v8-workspace-daily.png)

![工作區介面顯示一個主目錄、兩個唯讀目錄、最近使用及書籤](assets/wisp-v8-app-workspaces/v8-workspace-selected.png)

![重開後，提案卡保留建卡時的三個目錄及角色](assets/wisp-v8-app-workspaces/v8-card-roles.png)

## 回歸與正式服務

| 核對項目 | 結果 |
| --- | --- |
| v8 完整回歸 | Core Python 290、Desktop／SDK／CLI 67、Launcher 83，共 440 項通過，0 失敗。另有 28 個 Windows／PowerShell 專用案例在 Ubuntu 跳過。 |
| 安裝版離線 smoke | 4 次合成回應、0 次真實模型外呼。候選與套回後的檢查通過，獨立程序讀回 `APPLIED`。 |
| 正式服務 | 使用者層 systemd 維持 enabled／active，僅監聽 `127.0.0.1:18766`。健康端點回應 200，匿名存取 Wisp 任務 API 回應 401。 |
| 正式安裝 | 正式 CLI 安裝版本為 `0.1.4-de7e89ebb0334cd7`。CLI、worker 與插件均由 checkout 安裝。來源與正式 `plugin.js` 逐位元組相同。安裝版 `wisp doctor --json` 六項全過，`wisp smoke --offline` 通過。 |
| 現場與機密 | 正式 profile 的 `.env` 權限為 `0600`。Calcifer 原工作樹與六張歷史卡指紋一致。Git 物件、暫存區、修改過的 profile 檔案及收據的實際 OpenAI key 比對均為零命中。截圖逐張檢視。 |

Chromium 可能在專用瀏覽記錄保存已兌換的單次啟動片段。驗收只查詢項數，沒有輸出值。正式模型驗收使用上述 v7 日常卡。v8 的讀寫隔離使用真正的 SDK、作業系統沙箱與合成模型回應。驗收收據包括各套件版本、Linux 測試數、執行狀態與圖檔雜湊。[去敏收據](assets/wisp-v8-app-workspaces/receipts.json)
