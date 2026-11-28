# Wisp 4090 正式上線與日常可用化目標書（v6 Cutover + v7 Phase 1）

> **本輪核心目標**：結束反覆預備階段，今晚透過「雙保險兩段式」讓 **4090 原生 Ubuntu 的 Wisp 正式上線（`main`＋獨立 profile＋`systemd` 常駐＋OpenAI API）**，並同步補齊讓 Wisp 成為**日常可用個人助理（寫碼與生活事務雙棲）**的關鍵能力，使明天打開 `wisp webapp` 即可直接投入使用。

---

## 1. Outcome（最終成果）

完成本目標後，4090 原生 Ubuntu（`127.0.0.1:18766`）將處於以下就緒狀態：

1. **Stage 1（正式上線保底里程碑）**：
   * 使用 Doppler 已配置的共用 OpenAI API key，跑通 v5 雙模型真實總驗收（Phase 1 範圍擴張、Phase 2 逾時暫停重開、Phase 3 交付物退回簽核）。
   * 驗收全綠且零外洩後，正式將 `feat/wisp-v6-4090-host` 合併回 `main` 並推送、將 profile 安全遷移至獨立目錄 `~/.local/share/wisp/profile`（保留原舊卡與時間戳備份）、並啟用 `systemd --user` 常駐服務。
2. **Stage 2（v7 日常可用化核心開發）**：
   * **日常事務 Goal 模式（Non-Repo Goal）**：不綁程式碼儲存庫也能開正式 Goal，直接承接耳機報修、健身房會籍轉移、研究整理等生活／行政任務，產出可開啟的 Markdown／HTML 交付物並走 `manual_review` 簽核與多輪修訂。
   * **可攜跨對話偏好記憶（Portable Preferences & Decisions）**：讓 Wisp 跨對話記住使用者常用偏好與非敏感決策，提供檢視、編輯與刪除控制。
   * **介面模型切換與 API 用量面板**：清楚顯示 `OpenAI API` 與當前模型，支援在 `gpt-6.2-sol` 與 `gpt-6.2-astra` 間直覺切換，並顯示累積請求與帳本統計。
   * 若 Stage 2 亦通過完整回歸、真實模型 E2E 與安全掃描，則直接部署至 4090 常駐服務並合併推送 `main`；否則保留於分支，4090 維持 Stage 1 穩定線上版。

---

## 2. 系統基準、憑證授權與硬性安全護欄

### 2.1 明確憑證授權
* **授權來源**：明確授權 Codex 透過本機 Doppler CLI 讀取既有的**共用 OpenAI API key**（包含先前盤點略過之共用 API Quota Broker 對應的上游 OpenAI API key），以消耗即將到期的 OpenAI API 額度。
* **落盤規範**：僅以程式安全寫入目標 profile 的 `.env`，立即設為權限 `0600` 並確認受 `.gitignore` 保護。
* **零外洩紅線**：**嚴禁**在終端輸出、日誌、截圖、交接報告、程式碼或任何 Git commit 中印出或殘留明文 API key、Doppler token 或私密連線資訊；每次合併或推送前必跑全物件敏感資訊掃描。

### 2.2 環境保護與操作紅線
* **起點工作目錄**：`/home/ubuntu/projects/wisp-v5-core-durability`（分支 `feat/wisp-v6-4090-host`，基準 `3893bc4a115cb248e6c0522dcec5b31a9742dfb0`）。
* **不可破壞清單**：
  * **嚴禁修改、清理或重置** `/home/ubuntu/projects/calcifer` 既有 Git 工作樹（profile 遷移僅安全複製／搬移受忽略之 runtime 目錄並保留完整時間戳備份）。
  * **嚴禁刪除或遺失**既有舊卡收據（兩張 `ACCEPTED` 與一張 `TERMINATION_UNKNOWN`）。
  * **嚴禁修改**上游 Hermes (`0.23.3`) 套件原始碼。
  * **嚴禁修改或重啟 HP Server** 任何服務；**嚴禁**無驗證暴露任何埠口至公網（gateway 僅監聽 `127.0.0.1:18766`）。

### 2.3 額度止損與容錯規則
* 本輪總計真實模型請求上限為 **90 次**（Stage 1 兩張實測卡合計上限 60 次、單卡上限 30 次；Stage 2 實測上限 30 次），推理強度設為 `high`。
* 若單一模型連續 API 錯誤超過 3 次，立即停止重試並記錄 HTTP 狀態碼與錯誤類型（不含 key）；若僅 `gpt-6.2-astra` 無權限，記明後改用 `gpt-6.2-sol` 完成。

---

## 3. Stage 1：4090 v5 雙模型總驗收與正式上線（保底里程碑）

### 3.1 備份與升級切至 OpenAI API（M0–M1）
1. 將本規格檔逐位元組落地至 `docs/goals/wisp-goal-v7-daily-launch.md`，提交於 `feat/wisp-v6-4090-host` 並先非強制推送至 `origin` 完成備份。
2. 確認 `127.0.0.1:18766` 無執行中任務後停止舊 gateway，從 checkout 同步安裝系統版 CLI（`wisp/install.py --from-checkout`）與 profile 插件（`wisp/install-core.py`）。
3. 透過 Doppler 將授權之共用 OpenAI API key 寫入現行 profile `.env`（權限 `0600`），模型來源切換為 `openai-api`（`gpt-6.2-sol`），重啟並確認 `plugin.js` 逐位元組一致、`wisp doctor --json` 六項全過、`wisp smoke --offline` 通過。

### 3.2 v5 雙模型真實總驗收（M2）
1. **實測卡 1（`gpt-6.2-sol` · Phase 1）**：使用可丟棄的 Calcifer 副本，Round 1 僅描述症狀「任務依賴自己時，只顯示一般循環錯誤」；Round 2 追補「同優先權的模型路由偏好 OpenCode」觸發範圍擴張卡 → 驗證批准前零寫入與零請求增加 → 先點 `拒絕擴張（保留第一輪）` 並重開確認第一輪 Diff／測試／session 完好 → 同卡重提並點 `批准擴張並繼續`，驗證沿用同一 session 完成兩輪修改與兩組測試通過，跨程序重開讀回 `APPLIED`。
2. **實測卡 2（`gpt-6.2-astra` · Phase 2／3，若無權限記錯回退 `gpt-6.2-sol`）**：用第二份可丟棄副本定稿兩階段 Goal（階段 1 修規劃器跑測試；階段 2 產出附範例 Markdown 報告）。階段 1 停在檢查點點 `暫停保留`，**真實等待超過 10 分鐘並重開 gateway** 確認秒數凍結且階段 2 未啟動 → 接續產出報告 → 開啟交付物點 `需要調整` 附短評 → 同 session 產新版 → 重新簽核套回副本並跨程序重開讀回 `APPLIED`。

### 3.3 Stage 1 條件式正式上線閘門（M3）
**僅在**「373+ 離線回歸全過、兩張實測卡均過關、敏感資訊掃描零外洩」同時成立時，依序執行：
1. 將去敏實測證據與截圖寫入 `docs/handoffs/wisp-v5-4090-live-acceptance.md` 並 commit。
2. 將 `feat/wisp-v6-4090-host` 合併回 `main` 並非強制推送至 `origin`（先將 v5/v6 鎖定為乾淨主線）。
3. 確認無活動任務後，執行 `wisp migrate-profile`（先跑 `--dry-run` 確認無誤再實機遷移至 `~/.local/share/wisp/profile`，保留時間戳備份與原舊卡，強制 `.env` 權限 `0600`）。
4. 啟用並驗證 `systemd --user` 服務，確認 `127.0.0.1:18766` 為 `active`、HTTP 200、`wisp doctor --json` 六項全過，且原有舊卡與兩張實測卡收據皆可從新獨立 profile 完整讀回。
* **若 Stage 1 任一驗收未通過**：**立即停止**，不要合併 `main`、不要實機遷移 profile，記錄原因並回報。

---

## 4. Stage 2：v7 日常可用化核心開發（`feat/wisp-v7-daily-ready`）

確認 Stage 1 穩固上線後，從最新 `main` 開立分支 `feat/wisp-v7-daily-ready`，專注打通「開發以外也能順手每天用」的三個能力：

### 4.1 日常事務 Goal 模式（Non-Repo / Life-Admin Goal）
* **痛點**：目前 Goal 與任務卡預設圍繞程式碼 repo、候選副本 Diff 與測試指令；若使用者交辦「耳機保固報修規劃」、「健身房會籍轉移試算與文案」等日常任務，不應被迫指定 Git 專案或跑程式測試。
* **需求規格**：
  1. 支援建立 `workspace_mode = "general"`（或無 repo 模式）的任務卡與小型／大型 Goal，自動在獨立 profile 下為該任務建立安全隔離的交付資料夾（例如 `~/.local/share/wisp/workspaces/<task-id>`，做好路徑遍歷防護）。
  2. 免除必選程式碼檔案與程式碼測試的限制；預設以**產出可檢視交付物（Markdown 清單、比較表、信件／貼文草稿、靜態 HTML）＋ `manual_review` 逐項人工簽核**作為核心驗收流程。
  3. 完整支援「先定稿後開工」、階段暫停不扣逾時、以及人工標記 `需要調整` 後於**同一對話與同一任務卡連續修訂交付物**（保留前後版本差異檢視）。
  4. 關閉重開與跨程序讀回後，交付物檔案、修訂紀錄與簽核狀態完全一致。

### 4.2 可攜跨對話個人偏好與決策記憶（Portable Memory Lite）
* **痛點**：每次開新對話或切換不同事務都要重講習慣（例如使用繁體中文、所在地區慣例、偏好簡潔表格式回覆、常用開發紀律）。
* **需求規格**：
  1. 於 SQLite 新增結構化個人記憶表（`user_memories`：含類別、內容、來源對話／任務、建立與更新時間、啟用狀態），預設於新對話與 Goal 規劃時依範圍注入相關記憶。
  2. 於現有前端介面提供精簡的「記憶管理」區塊，讓使用者能清楚**檢視、手動新增、編輯、停用或刪除**任何一條記憶（不黑箱）。
  3. **隱私過濾硬性護欄**：實作儲存前過濾檢查，禁止自動存入看似 API key、密碼、token、信用卡號或身分證字號的敏感字串。

### 4.3 介面模型切換與 API 用量帳本
* **需求規格**：
  1. 在現有 Wisp 面板清晰顯示目前作用中的模型供應商（`OpenAI API` vs 訂閱）與模型名稱。
  2. 提供安全的模型快速切換控制（支援在 `gpt-6.2-sol` 與 `gpt-6.2-astra` 及推理強度間切換並持久化至 profile 設定，已批准執行中的舊卡維持原模型不受干擾）。
  3. 補齊面板上的**累積 API 用量帳本視圖**（依日期／任務顯示請求次數、token 統計若有提供，以及單次對話與總計），並於後端預留對接自架 API Quota Broker 的欄位結構。

### 4.4 Stage 2 驗收標準與條件式自動部署
1. **離線回歸與自動化測試（必過）**：
   * 既有 373+ 項與所有 v7 新增測試 **100% 通過、0 失敗**。
   * 覆蓋：Non-Repo 日常 Goal 完整生命週期（建立 → 產出交付物 → 標記需要調整 → 修訂新版 → 人工簽核完成 → 跨程序重開讀回）、記憶 CRUD 與敏感字串攔截、模型切換持久化與用量統計、以及 `wisp smoke --offline`。
2. **真實模型 E2E 驗收（使用 `openai-api`）**：
   * 實際跑通一次**真實日常事務 Goal**（以「台灣藍牙耳機保固報修行動清單與客服信草稿」為模擬案例，完全不綁程式碼 repo）：驗證先定稿再開工 → 產出可從卡片直接開啟的 Markdown 清單與草稿 → 點選 `需要調整` 要求補充「送修前拍照錄影防爭議步驟」→ 同卡產出修訂版 → 人工簽核完成並重開讀回。
   * 驗證寫入一條個人偏好記憶（如「交付清單優先附檢核方塊並使用繁體中文」），開啟新對話時可正確讀取套用，刪除後不再注入。
3. **Stage 2 條件式上線閘門**：
   * **僅在**上述離線回歸（0 失敗）、`wisp smoke --offline`、真實模型日常 Goal 與記憶 E2E、以及全分支零憑證外洩掃描 **全部通過** 時：
     1. 同步安裝 v7 CLI 與插件至已遷移的獨立 profile（`~/.local/share/wisp/profile`），於閒置時重啟 `systemd --user` 服務，並驗證 `wisp doctor --json` 全過與 `127.0.0.1:18766` HTTP 200。
     2. 將 `feat/wisp-v7-daily-ready` 合併回 `main` 並非強制推送至 `origin`。
   * **若 Stage 2 任一項目失敗或未達標**：**絕不部署、絕不合併 `main`**；保持 4090 穩定運行 Stage 1 的正式版，將目前進度提交推送至 `origin/feat/wisp-v7-daily-ready` 並詳述卡點後停止。

---

## 5. 本輪非目標與晨間交付

* **本輪明確不做**：不修改 HP Server 反代設定、不啟用實體 iPad / Gmail 外部帳號登入、不修改上游 Hermes 套件原始碼、不強制接入複雜的跨供應商 Quota Broker 路由。
* **晨間總結報告**：無論停在 Stage 1 還是 Stage 2 全數上線，最終皆須產出 `docs/handoffs/wisp-4090-daily-launch-report.md`（完全去敏），清楚列出：
  1. `main` 最新 commit hash、目前 4090 `systemd` 實際運作版本與獨立 profile 路徑。
  2. Stage 1 與 Stage 2 各自的真實模型請求數、測試通過數、截圖與驗收證據。
  3. 給使用者的「**起床 1 分鐘立即開工指南**」（如何直接打開 `wisp webapp` 啟動耳機報修與健身房會籍轉移兩個日常 Goal）。