# Wisp v12 原卡 Gmail 寄件收據

原卡的「核對 Gmail 寄件收據」讀取目前待確認的寄件或上一次已寄出的收據。核對成功會顯示草稿版號。待確認時可使用原卡的「核對是否已寄出」更新案件狀態。寄件請求逾時或讀回失敗時，原授權維持鎖定，後續操作只核對寄件證據。

## 核對依據

原生寄件先持久化授權版本和送出用的 RFC Message-ID。Gmail 的 POST 回應 ID 可用於定位收據，原卡在讀回證據後才標為已寄出。

- 核對 OAuth 信箱和原信串，確認信串中僅有一封符合送出用 RFC Message-ID 的郵件。該郵件含 Gmail 的 SENT 標籤，且符合已知的 Gmail 郵件 ID。
- 由 Gmail 讀回郵件原文，核對寄件人、唯一收件人、主旨、純文字正文，以及回覆的 In-Reply-To 和完整 References 鏈。送出的 MIME 及讀回的 MIME 均未加入副本與密件副本欄位。正文比對容許 SMTP 換行序列化，保留空白及多個末尾換行。
- 既有匯入案件保留原寄件紀錄。缺少本機原生寄件資料時，收據入口回報尚無可核對的原生 Gmail 收據。
- 原卡 API 為 `GET /cases/{task_id}/send-receipt?session_id=…`。可帶同一案件的 `draft_id` 與 `version` 核對指定版本。回應提供結果、來源、版本與核對項目，原始郵件、帳號、信串與郵件識別值留在 profile。 [Gmail 原串回覆條件](https://developers.google.com/workspace/gmail/api/guides/threads) · [Gmail 郵件原文讀取](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.messages/get)

## 合成計時器送修驗收

`test_case_mail_native.py` 使用暫存 profile、合成 OAuth refresh 和 `GmailClient` 的正式 Request 建構及 MIME 編解碼。測試只替換 HTTP opener，信箱狀態儲存在隔離 fixture，第二個程序重新掛載原卡 REST 入口讀回。

- 合成案件詢問計時器顯示異常。客服在同一信串詢問使用情境及是否嘗試歸零。Wisp 保存來信與回覆第 1 版，第 2 版補上教室的使用情境和重設後仍閃爍的觀察。
- 舊版授權拒絕。第 2 版只授權一次，原信串共有一封初始寄件、一封客服來信和一封回覆。第二個程序查到 `VERIFIED`、`gmail-oauth`、第 2 版與各項核對通過，原卡仍在等回覆，客服來信仍可讀取。
- 刻意改動帳號、寄件人、收件人、主旨、回覆標頭、Cc/Bcc、正文、信串、SENT 標籤及唯一郵件條件時，核對拒絕，既有已寄出狀態維持。
- 模擬 POST 回應遺失及讀回暫時失敗。查到相符證據後，原卡可結算為已寄出。查無證據時，重複核對及再次使用相同的舊授權只保留待確認，合成信箱只收到一次送出請求。

執行 Wisp/Hermes 的 Python 測試環境及 Node 測試。

```sh
python -B -m unittest discover -s wisp/tests -p 'test_case*.py'
python -B -m unittest discover -s wisp/tests -p 'test_*gmail*.py'
node --experimental-vm-modules wisp/tests/desktop.test.mjs
```

公開候選在隔離環境通過 607 項回歸，涵蓋核心 394 項、桌面與 SDK／CLI 98 項、啟動器 115 項。上述來信、OAuth 與投遞皆使用合成信箱。[公開候選回歸收據](assets/wisp-v12/regression.json)
