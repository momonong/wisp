# iPad 與 Tailscale 實機驗收

5090 的桌機與 iPad 使用同一個 WSL Wisp gateway。先讓 Windows Tailscale 與 iPad 加入可互訪的同一個 tailnet，在 Tailscale 裝置頁取得 5090 的完整 MagicDNS 名稱，確認已開啟 HTTPS 憑證。以下 `<5090 的完整名稱>` 需換成實際的 `…ts.net` 名稱。[Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve)

## 首次準備

1. 在 Git Bash 用 **`wisp`** 開啟連到 WSL 的桌面。到 Providers 登入可用於 Web Access 的 Nous 帳號。第一次設定 Tailscale、憑證或帳號所花的時間另外計算。
2. 在專案根目錄的 PowerShell 設定 `$origin = 'https://<5090 的完整名稱>'`。用下面的第一行註冊 Wisp 專用的登入回呼。確認 Wisp 卡片與對話都已停止執行後，在 Ubuntu 執行它輸出的專用 gateway 重啟指令。第二行會核對 Windows 能連到同一個 WSL listener、運行中的 HTTPS 登入網址與匿名 API 拒絕結果，然後建立或確認私人 Serve。

   ```powershell
   wsl.exe -d Ubuntu -- python3 -B wisp/private_access.py configure --origin $origin
   python -X utf8 wisp/private_access.py serve --wsl Ubuntu --origin $origin
   ```

3. 在 iPad Safari 開啟 `$origin` 的實際網址並登入。若首次看不到 Wisp 卡片，到 **Capabilities → Plugins → Wisp 開發流程** 啟用 Desktop 外掛。使用 Safari 分享選單的「加入主畫面」，並啟用「打開為網頁 App」。[Apple 主畫面 Web App 設定](https://developer.apple.com/library/archive/documentation/AppleApplications/Reference/SafariWebContent/ConfiguringWebApplications/ConfiguringWebApplications.html)

## 3 分鐘驗收

| 時間 | 操作與通過條件 |
| --- | --- |
| 0–1 分 | 從主畫面點 **Wisp**。確認無 Safari 網址列，在對話列表搜尋 **建立手動儲存可靠性大型 Goal 草稿**。展開該對話的 `full-save` 範例卡，Round 1 的 `save-button.mjs` 有候選 Diff，「單按儲存」和「連按兩次」各有一項通過的測試。 |
| 1–2 分 | 直向上下讀同一欄的 `-`／`+` Diff，再旋轉為橫向。捲動內容時確認主要按鈕可點且避開手勢條。在範例卡按「批准套用」，核對預覽的檔名、目的地，再點「確認套回這些檔案」。 |
| 2–3 分 | 關閉並重開主畫面 App，以 Git Bash 的 `wisp` 重開桌面。兩端均應顯示已套回、同一個 Round、相同的 Diff 及兩項測試。 |

## 連線與復原

`private_access.py plan --origin …` 顯示 origin、回呼與本機上游。`check` 只查目前服務。`serve` 限定已登入裝置的 MagicDNS 名稱、私人 HTTPS 443、實際 loopback 監聽與啟用中的 Hermes 登入。既有 443 路由衝突或 Funnel 已啟用時，命令顯示原因並停止。在 Windows 執行 `python -X utf8 wisp/private_access.py stop --wsl Ubuntu --origin $origin` 可移除這一條經核對的 Wisp 路由。切回本機登入前先停用此 Serve。[Serve CLI](https://tailscale.com/docs/reference/tailscale-cli/serve)

遷至家用 Ubuntu 時，在該裝置執行同一支程式並省略 `--wsl`，以 `--upstream` 指定該 profile 的 loopback 位址。在既有反向代理使用自有 hostname 時，`configure`、`check` 接受該完整 HTTPS origin，例如 `https://wisp.momonong.me`。登記同一 origin 的 `/auth/callback`，由代理保留原 Host、HTTPS 與 WebSocket，並維持私有存取控制。家中域名、DNS 與代理的實際變更留待遷移時處理。
