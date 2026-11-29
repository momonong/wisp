# Wisp 日常對話式交辦與主區檢閱 · 4090 驗收

在 Ubuntu RTX 4090 的隔離 Wisp 桌面工作區，已從原對話建立會籍轉讓草稿、開工、逐件檢閱、只退回客服文案，最後保存三件交付物。重啟 gateway、重新開啟 Chrome 後，從會話列表回到同一則訊息，讀回 `ACCEPTED` 與 `profile_delivery / APPLIED`。程式驗收版為 `bb0589c27002`，分支為 `feat/wisp-conversation-review`。本次交付到本機功能分支，4090 正式安裝仍使用原版本。

## 在原對話完成交辦

1. 未選主資料夾時，直接在輸入框交代會籍轉讓。聊天主區顯示預計交付的三份文件、各自的驗收方式，以及月費與剩餘期數待補時可先做的事。「確認開工」才啟動工作者，「調整需求」回到同一個輸入框。[初始工作區](assets/wisp-conversation-review/00-chat-default.png) · [原處草稿](assets/wisp-conversation-review/01-draft.png)
2. 直接點文件名稱，Hermes 主區開啟該文件的分頁。在費用試算表與流程清單各按一次「確認簽核」。兩件都取得獨立的第一版收據。費用試算表是靜態 HTML，列出待填欄與計算方式。[三份交付](assets/wisp-conversation-review/02-three-deliveries.png) · [試算表主區預覽](assets/wisp-conversation-review/03-estimate-main-preview.png)
3. 在客服文案按「退回修改」，輸入「幫我改口語一點，像傳訊息問櫃檯。問最近哪天方便，我會先確認轉讓費」。同一個 OpenCode 工作會話只取得 `customer-service.md` 的寫入權。文案第二版在「Diff」顯示修改位置，其他兩份仍顯示原版與原簽核。[退回意見](assets/wisp-conversation-review/04-copy-return-from-preview.png) · [文案第二版 Diff](assets/wisp-conversation-review/05-only-copy-v2-diff.png)
4. 確認文案後，在原卡按「簽核並保存交付」。重啟後從原對話再次開啟文案，檢查三份文件的內容雜湊、全部簽核紀錄及保存紀錄與重啟前一致。這些 GUI 動作由 Playwright 在原生 Hermes Webapp 中執行。[保存後](assets/wisp-conversation-review/06-saved.png) · [跨程序重開原對話](assets/wisp-conversation-review/07-reopened-original-chat.png)

## 文件與收據

| 已保存的交付物 | 初版 SHA-256 前 12 碼 | 重開後 SHA-256 前 12 碼 | 最終簽核 |
| --- | --- | --- | --- |
| [費用估算試算表](assets/wisp-conversation-review/transfer-estimate.html) | `606c92d6fa8f` | `606c92d6fa8f` | 第 1 版 |
| [轉讓流程清單](assets/wisp-conversation-review/transfer-checklist.md) | `484f7eadf37a` | `484f7eadf37a` | 第 1 版 |
| [詢問客服文案](assets/wisp-conversation-review/customer-service.md) | `c939b3ea8c3f` | `9f88775f4488` | 第 2 版 |

每一列均比對工作目錄實際位元組、資料庫預覽快照、簽核所綁定的檔案雜湊及最後保存的雜湊。試算表與清單另比較完整的原簽核收據，包括決策 ID、簽核者、內容、時間與版本。上表附的文件就是最後簽核的位元組。[完整去敏收據與逐件 Diff](assets/wisp-conversation-review/receipts.json)

## 行為與相容性

- 日常 focused Goal 的交付範圍在 `spec.fields.scope`，full Goal 則在 `spec.fields.deliverable`。表單和對話都從經驗證的交付物標題補齊缺少的欄位，保留人已填的範圍。舊的日常草稿在讀取時即可補齊，每份文件仍需有獨立人工驗收條件。可選的 `pending_inputs` 顯示待補資料與先行做法。
- 對話卡使用 Hermes 原生訊息 directive。這次規劃器確實呼叫了 Wisp 建卡工具，最後文字刻意省略 directive。Wisp 在同一 Desktop 回合補入一張卡，重開後原訊息仍有且只有一張。草稿出現時工作者請求為 0。
- 文件修訂沿用原工作會話、總預算及工作目錄。後端拒絕對同批其他文件的寫入，完成及簽核時重新檢查內容。只有退回文件重新開放簽核。單件退回意見已保存而派工尚未完成時，預覽提供「繼續修改」。
- 專用 Wisp profile 首次使用 Hermes 原生簡潔模式，兩個右欄預設收起。在附件旁按「工作區」可開啟工作與資料夾設定。使用者後續切換的模式會保留。具備主區分頁 API 的 Hermes 使用原生分頁，較舊宿主保留訊息內預覽。

這次在 1480 px 視窗量測主區，共檢查 23 次。Wisp 任務欄與 Files 欄每次均收合。左側的 Hermes 會話列表可用，主區最右緣離視窗邊界為 0 px。

## 驗收環境

| 項目 | 驗證結果 |
| --- | --- |
| 原生介面與執行鏈 | Chrome 158、Hermes Webapp 0.23.3、先後兩個 gateway 程序、實際 Wisp 工具及 SQLite、Bun 1.4.4 與 OpenCode SDK 2.1.4。會籍資料為虛構案例。 |
| 模型邊界 | 獨立網路命名空間只有 loopback。聊天規劃器 3 次、工作者 6 次、輔助標題 1 次均由本機模型協定 fixture 回應。工作者首稿 4 次，單件修訂 2 次，對外模型呼叫 0 次。此證據涵蓋介面、派工與持久化，模型自由規劃與文案品質仍待真人實際使用評估。 |
| Ubuntu 全量回歸 | Core Python 308、Desktop／SDK／CLI 80、Launcher 83，合計 471 通過、0 失敗。另 28 個 Windows／PowerShell 專用案例於 Linux 跳過。 |
| 安裝版 | 以 checkout 安裝獨立 CLI 和插件，核對安裝收據與桌面插件雜湊。`wisp smoke --offline` 通過，4 次合成回應，另一程序讀回 `APPLIED`。 |

驗收從空白 profile 開始，先在 Hermes 的 Capabilities 啟用 Wisp Desktop 插件。瀏覽器從原生輸入框送出任務，全程經操作按鈕進行。資料庫僅供事後比對。隔離環境從本機快取載入 Hermes 在 Python 3.11 執行聊天需要的 `snowballstemmer 3.1.1`。正式服務與上游套件沒有接受這項測試設定。

功能提交與驗收文件均保存在本機功能分支。本輪沒有合併、推送或部署至正式服務。
