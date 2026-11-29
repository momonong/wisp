# Wisp v8 目標規格書：桌面應用體驗、多資料夾工作區與 v7 日常模式正式上線

- 基準提交：`origin/main` 於 `41d93d1`（v6 正式常駐上線點）；v7 分支於 `origin/feat/wisp-v7-daily-launch`（`1f5d3f4`）
- 目標分支：`feat/wisp-v8-app-workspaces`（自完成 Stage 1 合併後的 `main` 切出）
- 執行主機：4090 原生 Ubuntu（`127.0.0.1:18766`，systemd 常駐，profile 位於 `~/.local/share/wisp/profile`）

---

## 0. 全域安全護欄與執行原則
1. **憑證與私密性**：嚴禁印出任何 API Key、Token 或 `.env` 內容；正式 profile `.env` 權限維持 `0600`。
2. **現場保護**：嚴禁修改或清理 `/home/ubuntu/projects/calcifer` 既有 Git 狀態；服務僅監聽 `127.0.0.1:18766`，嚴禁對外暴露未授權埠口。
3. **額度防線**：Stage 1 真實模型外呼上限為 25 次，遇連續 3 次網路或 API 錯誤即中止實測並保留離線成果。

---

## 1. Stage 1：v7 真實模型日常卡驗收與正式合併上線

### 背景與修復
前一輪 `feat/wisp-v7-daily-launch`（`1f5d3f4`）已完成 398 項離線測試（0 失敗），先前因沙盒隔離缺少 `/etc/resolv.conf` 導致 DNS 報 `EAI_AGAIN`。本階段需在已修復 DNS 掛載的環境中，使用真實模型跑通無 repo 日常 Goal 的端到端閉環。

### 驗收標準
1. **真實日常 Goal 流程**：
   - 使用 `openai-api / gpt-6.2-sol` 建立生活事務測試卡（無個資、無 Git 專案綁定）。
   - 產出 Markdown 清單交付物。
   - 觸發人工退回修改一次（`needs_revision` 帶入意見）。
   - 取得修訂版交付物並完成人工簽核。
   - 跨程序重開後讀回 `APPLIED` 狀態，有效計時不含等待審核時間。
2. **正式合併與部署**：
   - 測試全綠後，更新正式安裝版 CLI 與插件。
   - 重啟 `systemd --user` 服務，確認 `wisp doctor --json` 6 項全過。
   - 將 `feat/wisp-v7-daily-launch` 合併至 `main` 並非強制推送至 `origin/main`。

---

## 2. Stage 2：Wisp v8 桌面應用體驗與多資料夾工作區

### Milestone 1：裸指令 `wisp` 與獨立桌面視窗（App Mode）
- **裸指令呼叫**：
  - 終端機直接輸入 `wisp`（無任何參數）時，自動檢查 `127.0.0.1:18766` 狀態；若未啟動則喚起 systemd/gateway，並自動開啟使用者介面。
  - 原有子命令（`wisp doctor`、`wisp smoke`、`wisp webapp`、`wisp migrate-profile`）行為完全相容保留。
- **Ubuntu 桌面 App 整合（`wisp install-desktop`）**：
  - 實作 `wisp install-desktop` 命令，自動在 `~/.local/share/applications/wisp.desktop` 建立標準 XDG 捷徑並部署應用程式圖示。
  - 啟動指令優先使用系統 Chrome / Chromium 之 `--app=http://127.0.0.1:18766` 參數，啟動無網址列、無分頁標籤的獨立應用視窗。
  - 支援釘選於 Ubuntu 左側 Dock，可透過 `Alt+Tab` 獨立切換，關閉視窗不中斷背景服務。

### Milestone 2：介面工作區選擇器（Workspace Picker）
- **中性啟動狀態**：
  - 開啟 Wisp 時不再強制綁定當前終端機所在路徑，首頁提供清楚的工作區規劃狀態列。
- **工作區互動能力**：
  - **最近使用**：列出最近操作過的目錄歷史，支援一鍵切換。
  - **目錄瀏覽與選擇**：提供安全的本機目錄挑選介面（限制存取安全範圍，避免遍歷系統敏感目錄）。
  - **無目錄日常模式**：未選擇任何目錄時，自動以「日常事務模式」運作，直接支援生活規劃、文件整理與簽核。

### Milestone 3：「主寫入 ＋ 多唯讀」多資料夾支援
- **權限與角色架構**：
  - **主寫入目錄（Primary Workspace）**：限 0 或 1 個。作為主要修改目標，完整繼承候選副本、Unified Diff、動態範圍擴張、原子套回與一鍵撤回機制。
  - **附加唯讀目錄（Read-Only Contexts）**：支援 0 到多個。作為跨專案代碼、文件、規範庫或筆記參考。
- **嚴格唯讀閘門**：
  - 後端與 OpenCode Worker 嚴格限制對附加目錄僅能進行檢索與讀取，任何寫入意圖直接阻斷並報錯。
  - 任務卡核准範圍中清楚標註主寫入路徑與唯讀參考路徑清單。

---

## 3. 回歸測試與驗收標準
1. **離線自動化測試**：既有 398+ 項測試全數維持通過，新增針對裸指令引導、`.desktop` 生成規格、多資料夾角色設定與唯讀阻斷的單元與整合測試。
2. **完整性檢查**：`wisp doctor --json` 6 項全過，安裝版 `wisp smoke --offline` 通過。
3. **交付成果**：產出 `docs/handoffs/wisp-v8-app-workspaces-4090.md`，包含各 Milestone 提交 Hash、測試收據與功能截圖。