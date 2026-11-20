# Gmail OAuth 與原串回覆實機驗收

本程序從目標 gateway 和桌面已載入 Gmail 版本、能開啟 **Wisp Gmail** 面板開始。5090 共用服務載入哪一版，見[晨間交接報告](wisp-overnight-2026-11-21.md)。用自己控制的兩個信箱測試，先從第二個信箱寄一封「Wisp 測試・會議改期」，再於同串補上新時間。預留約七分鐘作授權和回信驗收。首次建立 Google Cloud 專案、同意畫面或測試帳號所需時間另計。

## 首次設定

1. 在自己的 Google Cloud 專案啟用 Gmail API、設定 OAuth 同意畫面，並將測試中的 Gmail 帳號加入可用的測試使用者。建立應用程式類型為「桌面應用程式」的 OAuth 用戶端，下載 JSON。Wisp 使用 Gmail 唯讀與寄信兩項權限。[Google 桌面應用程式 OAuth](https://developers.google.com/identity/protocols/oauth2/native-app) · [Gmail 權限表](https://developers.google.com/workspace/gmail/api/auth/scopes)
2. 從 Git Bash 執行 `wisp`。首次使用可到 **Capabilities → Plugins → Wisp 開發流程** 啟用 Desktop 外掛。開啟 **Wisp Gmail** 面板，或在對話輸入「檢查 Gmail 授權狀態」查看設定卡。缺憑證時，畫面會列出用戶端設定檔、登入權杖檔與當前 profile 的登入指令。把下載的 JSON 安全存到下列第一個路徑。在 Ubuntu 執行以下指令，授權檔由 Wisp 自動建立。

   ```bash
   chmod 600 ~/.local/share/wisp/hermes/google_client_secret.json
   python3 ~/.local/share/wisp/hermes/plugins/wisp-core/gmail_oauth.py login \
     --hermes-home ~/.local/share/wisp/hermes --no-browser
   ```

3. 在同一台 5090 的瀏覽器開啟終端顯示的短效本機網址，選定測試用帳號並同意權限。終端回報「Gmail OAuth 已保存於 Wisp profile」後，按 **重新檢查 Gmail 授權**。成功時顯示已設定讀取與寄信授權。權杖位置是 `~/.local/share/wisp/hermes/plugin-data/wisp-core/gmail/token.json`。憑證、權杖與授權回呼網址都留在自己的裝置。

## 七分鐘驗收

| 時間 | 操作與通過條件 |
| --- | --- |
| 0–3 分 | 完成上述登入。在 Wisp 開一個 Gmail 對話，輸入「幫我讀完整串『Wisp 測試・會議改期』，用最新時間擬回覆，先給我看」。確認草稿反映第二封信的新時間。 |
| 3–5 分 | 在授權卡核對收件人、原郵件串主旨與完整正文。按 **修改草稿** 加一個容易辨識的字句，按 **保存草稿**。重整返回同一張卡，確認修訂仍在。此時用 Gmail 檢查寄件備份，應還沒有該回覆。 |
| 5–7 分 | 只在這封測試信的卡上按 **授權寄出**。卡片應顯示「已寄出」與 Gmail 收據。從另一個自有收件匣打開原郵件串，應只新增一封含修訂字句的回覆。關閉並重開 Wisp，同卡應仍是「已寄出」。[Gmail 郵件串回覆條件](https://developers.google.com/workspace/gmail/api/guides/threads) |

若畫面顯示授權過期且無法更新，依面板的登入指令重新授權，再按重新檢查。Google 明確拒絕寄送後，可修改並保存為新草稿版本，再重新授權。顯示「寄送結果待確認」時，先按寄件 Message-ID 核對 Gmail 寄件備份或原串。Wisp 會保留收據並阻止重送。
