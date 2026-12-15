# Wisp 自主派工離線原型

在同一張 Wisp Goal 裡試驗自動選擇、手動指定、修正和驗收。只用合成資料，未安裝進 Hermes。正式外掛、原始工作區、帳號和手機程式都不會被這個原型更新。

## 在 Ubuntu 重跑

從 Wisp 原始碼根目錄使用已有 Hermes、FastAPI、httpx 的 Python。檢查沿用 Wisp 的 Linux user namespace 與 Bubblewrap，程序內 API 測試需要可用的本機事件通知。每次都建立新的私人暫存目錄。

```bash
HERMES_PYTHON="$HOME/.hermes/hermes-agent/venv/bin/python"
"$HERMES_PYTHON" -B -m wisp.experiments.dispatch.demo
"$HERMES_PYTHON" -B -m wisp.experiments.dispatch.demo --example mobile --route google-pro
"$HERMES_PYTHON" -B -m wisp.experiments.dispatch.demo --example memory --route hermes-local
"$HERMES_PYTHON" -B -m unittest discover -s wisp/tests -p test_dispatch.py -v
```

第一個指令會印出資料夾位置。可用 `--output-parent` 指定已存在的測試資料夾。讀 `summary.json` 取得各案例結果，每個子目錄都有 `receipt.json`、只含合成對話的 Hermes profile 與未套回的候選檔。測試用的原始檔是 `source/result.json`。未提供連接實際服務的參數。

| 案例 | 要觀察的行為 |
| --- | --- |
| decision | 有待決定的私人內容範圍時保留草稿，其餘案例繼續 |
| mobile | 自動選取模擬 Codex Pro，第一次回覆錯誤，核對後只回報失敗項目，在同一個模擬對話修正 |
| fallback | 第一次送出前已知模擬 Codex 額度用完，選用已批准的模擬 Google Pro，後續修正沿用該對話 |
| memory | 限本機，整理改口、先前決定和助理建議，不建立 Orca 交接 |
| manual | 手動指定模擬 Google Pro，驗收標準相同 |
| unavailable | 手動指定未登入的模擬 Google Plus，保留草稿 |
| private | 手動指定雲端仍不能送出僅限本機的資料 |

## 實際執行的部分

- 使用 Wisp 的 Service、Goal 定稿、原有任務資料庫、額度預留與提交、候選寫入、白名單檢查和驗收指紋。保留原有 Hermes 任務來源欄位，另以 `simulation.route` 記錄模擬選擇。範例授權只供這個臨時專案使用。
- 三個獨立程序分別建立工作、接續原工作、重開驗收。用 Hermes SessionDB、Wisp 專案 API 和 `wisp_status` 核對同一專案、對話和任務，並確認另一對話查不到這張卡。沒有開啟正式閘道。
- 代理只能回傳一個 JSON 文件。固定檢查程式由主機提供，候選目錄唯讀，測試失敗才可在上限內追修。每個案例最多兩次模擬請求，最多 300 秒工作時間，外層每個程序另限 45 秒。只到 `REVIEW`，不代替人工接受或套回。
- 已有回條的逾時只查原請求。缺少回條、無法證明同一輪或對話已被替換就停止，不重送。代理提出核准要求時保持待決定，原型不提供批准外部權限的操作。
- 跨程序核對鎖定的目標、可用指令、資料限制、代理與預算，若內容不一致就停止。此核對用於發現意外改動，無法抵禦能直接重寫整份任務資料庫的人。

## 模擬與限制

路由依工作種類、已批准對象、資料限制及模擬的可用狀態選擇。兩個 Google 方案分開處理，缺乏可辨識的登入或額度就不選用。這是可調整的實驗規則。沒有查詢真實配額，不切換帳號，沒有串接 Meta Muse 或付費 API。

模擬器依 [Orca 對話型別](https://github.com/stablyai/orca/blob/main/src/shared/agent-conversations/agent-conversation-contracts.ts) 和 [CLI 說明](https://orca.dev/docs/cli/reference) 重現已解碼的 send、wait、read 結果，假設已有專用的聊天工作階段。只接受同一主機、工作階段、請求及獨立成功回合，要求未截斷的歷史和精確匹配的當輪提問。請求 ID 由模擬端回傳，與 Wisp 內部識別分開。拒絕 terminal、共用回合和不完整結果。

代理答案、登入、配額、手機行為資料與記憶內容都是固定樣本。這輪能證明派工、資料傳遞及驗收規則，無法證明真實模型的判斷能力、Orca 程序相容性或 Android 操作體驗。尚未處理正式登入、排程喚醒、真實配額計費、任意程式修改、真人核准入口或跨機傳輸。
