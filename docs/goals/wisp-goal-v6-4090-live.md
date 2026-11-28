# Wisp 4090 切換 OpenAI API 與雙模型總驗收目標書（v5/v6 Live Acceptance）

> **本階段定位**：正式將 4090 原生 Ubuntu 上的 Wisp 升級至 v5/v6 並切換為 **OpenAI API**（使用 Doppler 中已配置的共用 OpenAI API key，消耗 2026/12/03 到期的 API 額度），完成雙模型真實總驗收，讓 4090 立即進入「可穩定承接日常開發與非寫碼生活 Goal（如耳機報修規劃、健身房會籍轉移試算）」的就緒狀態。

---

## 1. Outcome（最終成果）

在 **4090 原生 Ubuntu（`127.0.0.1:18766`）** 上達成以下四項成果：

1. **遠端安全備份**：本機 `feat/wisp-v6-4090-host`（`3893bc4a115cb248e6c0522dcec5b31a9742dfb0`）完成敏感資訊檢查並安全推送至 `origin`。
2. **4090 正式升級並切至 OpenAI API**：使用 Doppler 中既有的共用 OpenAI API key（明確授權包含共用 Broker 對應之上游 OpenAI API key），將系統安裝版 CLI 與現行專用 profile 插件升級至 v5/v6，並由訂閱制（`openai-codex`）切換至 `openai-api`，通過 `wisp doctor --json` 與 `wisp smoke --offline`。
3. **v5 雙模型真實總驗收過關**：以真實模型完成兩張隔離副本驗收卡，完整實證 Phase 1（範圍擴張與拒絕保留）、Phase 2（真實暫停超過 10 分鐘並重開 gateway 驗證計時凍結）與 Phase 3（開啟報告、退回修改、重新簽核並套回）。
4. **日常可用與交接就緒**：確認 `127.0.0.1:18766` 處於升級後且走 `openai-api` 的健康狀態，執行 `wisp migrate-profile --dry-run` 確認日後獨立遷移無阻，讓使用者開啟 `wisp webapp` 即可直接開始日常寫碼或生活 Goal 任務。

---

## 2. 系統基準、憑證授權與安全紅線

### 2.1 明確憑證授權（使用者明示同意）
* **授權來源**：明確授權 Codex 透過本機 Doppler CLI 查詢並讀取已存在的**共用 OpenAI API key**（包含先前盤點刻意略過之共用 API Quota Broker 對應的上游 OpenAI API key）。
* **落盤規範**：僅允許以程式安全寫入專用 profile `.env`（`/home/ubuntu/projects/calcifer/spikes/.runtime-wisp-hermes/native-01/hermes-home/.env`），並立即強制設為權限 `0600`、確認位於 `.gitignore` 保護範圍內。
* **零外洩紅線**：**嚴禁**在終端標準輸出、錯誤日誌、截圖、交接報告、程式碼或任何 Git commit 中印出或殘留明文 API key、Doppler token 或私密連線資訊。

### 2.2 環境錨點與保護邊界
* **永久開發目錄**：`/home/ubuntu/projects/wisp-v5-core-durability`（分支 `feat/wisp-v6-4090-host`，基準 commit `3893bc4a115cb248e6c0522dcec5b31a9742dfb0`）。
* **現行 Wisp profile**：`/home/ubuntu/projects/calcifer/spikes/.runtime-wisp-hermes/native-01/hermes-home`（服務埠 `127.0.0.1:18766`）。
* **不可破壞清單**：
  * **嚴禁更動、清理或重置** `/home/ubuntu/projects/calcifer` 既有 Git 工作樹。
  * **嚴禁刪除或覆蓋**原 profile 內既有之兩張 `ACCEPTED` 與一張 `TERMINATION_UNKNOWN` 舊卡收據。
  * **嚴禁修改**上游 Hermes (`0.23.3`) 套件原始碼。
  * **嚴禁**在本輪對 HP Server 做任何修改或重啟、**嚴禁**無驗證暴露任何對外埠口、**嚴禁**將 profile 實機搬離原位（僅執行 `--dry-run`）、**嚴禁**自動合併到 `main`。

### 2.3 額度止損與異常處理
* 兩張真實模型驗收卡合計請求上限設為 **60 次**（單卡上限 **30 次**），推理強度設為 `high`。
* 若單一模型連續出現 API 錯誤超過 3 次（如權限不足、額度異常或模型不支援），立即停止重試並記錄確切 HTTP 狀態碼與錯誤類型（不含 key）；若僅 `gpt-6.2-astra` 未開通，記明原因後改以 `gpt-6.2-sol` 完成實測卡 2。

---

## 3. 分階段執行里程碑與驗收標準

### Milestone 0：備份推送 v6 分支
1. 核對 `/home/ubuntu/projects/wisp-v5-core-durability` 在 `feat/wisp-v6-4090-host`（`3893bc4`）工作樹乾淨，並將本規格文件逐位元組落地保存於 `docs/goals/wisp-goal-v6-4090-live.md` 後提交。
2. 執行敏感資訊掃描確認零外洩，將 `feat/wisp-v6-4090-host` 以非 force 方式推送至 `origin` 並核對遠端 SHA 一致。

### Milestone 1：升級 4090 環境並切換至 OpenAI API
1. 確認 `127.0.0.1:18766` 無執行中或套回中任務後，正常停止該 profile 的 gateway。
2. 執行升級與同步：
   * `python3 -B wisp/install.py --from-checkout`
   * `python3 -B wisp/install-core.py --hermes-home "$wisp_profile"`
3. 透過 Doppler 取得授權之共用 OpenAI API key 寫入 `"$wisp_profile/.env"`（權限 `0600`），將 profile 模型來源切換為 `openai-api`（`gpt-6.2-sol`），並重新啟動 gateway。
4. **驗收檢查**：
   * `cmp wisp/extensions/core/desktop/plugin.js "$wisp_profile/desktop-plugins/wisp-core/plugin.js"` 退出碼為 `0`。
   * `wisp doctor --json` 六項檢查全過（含僅監聽 `127.0.0.1`、`.env` 權限 `0600`、資料庫完整）。
   * `wisp smoke --offline` 通過（0 真實請求、跨程序讀回 `APPLIED`）。
   * 原 profile 舊卡（含 `TERMINATION_UNKNOWN`）與 `/home/ubuntu/projects/calcifer` 差異指紋均維持原樣。

### Milestone 2：4090 雙模型真實總驗收（v5 Phase 1～3 完整閉環）

#### 實測卡 1（`gpt-6.2-sol` · `high` · 驗證 Phase 1 範圍擴張）
1. 使用獨立、可丟棄的 Calcifer 專案副本建立新任務卡，確認卡片標示來源為 `OpenAI API` 與預期模型、請求上限設定正確。
2. **Round 1**：僅描述症狀「任務依賴自己時，只顯示一般循環錯誤」，不手動指定檔名，由 Wisp 自行定位檔案與測試並產出第一輪修正。
3. **Round 2 觸發範圍擴張**：於同一張卡追補「同優先權的模型路由偏好 OpenCode」，觸發新增檔案、新增路由測試與補額度的「範圍擴張批准卡」。
4. **閘門與拒絕驗證**：等待批准期間確認候選檔案與請求數均為零增加；先點擊 **`拒絕擴張（保留第一輪）`** 並重開確認第一輪 Diff、測試與 OpenCode session ID 皆完好無損。
5. **批准與完成驗證**：於同一張卡重提並點擊 **`批准擴張並繼續`**，驗證沿用**同一個 OpenCode session** 完成第二輪修改，兩組測試全數通過，套回副本後由另一程序重開讀回 `APPLIED`。

#### 實測卡 2（`gpt-6.2-astra` · `high` · 驗證 Phase 2 真正暫停與 Phase 3 混合驗收）
1. 將測試模型切換為 `gpt-6.2-astra`（若該 API 專案無權限呼叫 Astra，清楚記錄 HTTP 錯誤並回退使用 `gpt-6.2-sol`）。
2. 使用第二份可丟棄的 Calcifer 副本建立兩階段 Goal：
   * **階段 1**：修正規劃器並通過自動測試（`type=command`）。
   * **階段 2**：產出一份附帶實際操作範例的 Markdown 說明報告，設為需人工檢視的交付物與簽核項目（`type=manual_review`）。
3. **真實逾時跨度暫停驗證**：階段 1 完成並停在檢查點後點擊 **`暫停保留`**，**真實等待超過 10 分鐘**，期間重開 gateway，驗證重開後仍停在原卡原檢查點、有效執行秒數凍結未增加、階段 2 尚未啟動。
4. **交付物退回與重簽驗證**：確認進入階段 2 產出報告後，從卡片開啟該交付物，點選 **`需要調整`** 並留下具體修訂短評；驗證將意見帶回**同一個 OpenCode session** 產出新版報告，測試維持通過、人工重新簽核通過後套回副本，跨程序重開讀回 `APPLIED`。

### Milestone 3：日常就緒確認、遷移乾跑與晨間交接
1. 確保 4090 現行 profile 維持在已驗證通過的 `openai-api`（預設設回你偏好的 `gpt-6.2-sol` 或保留實測表現較佳者並說明原因），且 `127.0.0.1:18766` 處於 `active` 與 HTTP 200，方便使用者開啟 `wisp webapp` 立即進行日常開發與生活 Goal 任務（如耳機報修規劃、健身房會籍轉移規劃）。
2. 執行一次 `wisp migrate-profile --dry-run`（**只跑乾跑，不實際搬移**），確認後續若要遷出 `calcifer/spikes/` 路徑與權限皆無阻礙。
3. 執行最終回歸確認（373+ 項通過、0 失敗）與全分支敏感資訊掃描（確認零 API key、零 token 外洩）。
4. 將兩張實測卡的模型名稱、原生 session ID、實際請求數、耗時凍結數據、測試輸出、重開收據與去敏截圖整理存至 `docs/handoffs/wisp-v5-4090-live-acceptance.md`，commit 於 `feat/wisp-v6-4090-host` 並推送至 `origin`。

---

## 4. 停止條件
* 完成 Milestone 0～3 並將更新後的 `feat/wisp-v6-4090-host` 推送至 `origin` 後**立即停止並回報摘要**。
* **切勿自動合併至 `main`**、切勿實機搬移 profile、切勿更動 HP Server。待使用者核對實測報告後，再決定最終合併 `main` 與上線遷移時機。