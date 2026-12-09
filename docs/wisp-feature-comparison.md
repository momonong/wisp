# Wisp、Hermes 與 OpenCode 的功能界線

## 2026-12-08 盤點

**Hermes 負責助理、對話與外部工具。Wisp 負責 Goal、任務卡和人工批准。OpenCode SDK 負責執行已批准的開發工作。** Wisp 的桌面啟動器負責品牌、連線及開啟原有任務，對話 UI 由 Hermes 提供。

盤點基準為 5090 的 Wisp `7e2acd1`、另一路現有的 `feat/project-conversation-mobile` 候選，以及本機 Hermes `v0.23.3`（`caafe5389ae585ef77387a962aee05b1bcf17029`）。網站、APK 和 4090 的發布狀態各自以部署收據為準。

### 可以直接沿用的 Hermes 功能

| 功能 | Wisp 裡的實際位置 | 使用方式 |
| --- | --- | --- |
| 對話、串流、歷史與接續、登入、Webapp、Skills／MCP | `launcher.py`、`native_desktop.py` 和插件入口已接 Hermes | 用 Hermes 的 Profile、Desktop、Gateway 和原有設定。Wisp 首頁只列原有任務和連回對話。 |
| Discord 與其他訊息平台 | 未查到 Wisp 自建 Discord bot；Hermes v0.23.3 有原生 adapter | 有需求時用同一 profile 的 Hermes Gateway。 |
| 專案與對話自動分組 | Hermes 已有 `projects.tree`／`projects.project_sessions`。手機候選又建立 `conversation-projects` 列表 | 有工作區的對話優先用 Hermes Projects。把對話搬到另一個原生專案會變更 `cwd`，不能用來取代只改標籤的操作。既有候選的手動標籤和無工作區對話需要另驗相容性。 |
| 一般記憶與搜尋 | Hermes 有 `memory`／`session_search`。Wisp 的 `memories.py` 和 `memory_context.py` 另維護個人／專案偏好，會帶進一般對話 | 一般記憶使用 Hermes。Wisp 保留 Goal 拿來定稿的偏好值、來源和版本。已存的 Wisp 偏好須先核對範圍和遷移方式，才能縮掉重複入口。 |
| 一般模型選擇及聊天用量 | Wisp `model_selection.py` 另有兩個 GPT 型號的 profile 寫入介面，`model_ledger.py` 另記 Hermes 聊天請求 | 通用設定和聊天用量由 Hermes 顯示。Wisp 保留每張卡鎖定的模型、推理強度、額度與已派送次數。切換入口前，須核對原生設定能寫入同一份 profile 預設值及每模型推理強度。 |
| 排程與通知 | Hermes 有 Cron 與平台通知。Wisp 另有案件到期檢查、Web Push 及 Gmail 輪詢 | 一般提醒使用 Hermes。案件的到期狀態與 Gmail 觸發的流程保留在現有路徑，等 Gmail 階段一併評估。 |
| Markdown 與文件預覽 | Wisp 文件檢閱已使用 Hermes SDK 提供的 `Streamdown`，另有舊宿主的相容渲染 | 通用預覽用 Hermes。Wisp 簽核讀取綁定版本與雜湊的交付快照。相容渲染要能覆蓋目前支援的引擎版本才可拿掉。 |

[Hermes Desktop](https://hermesagent.com/docs/user-guide/desktop) · [原生工具](https://hermesagent.com/docs/reference/tools-reference) · [記憶](https://hermesagent.com/docs/user-guide/features/memory) · [Cron](https://hermesagent.com/docs/user-guide/features/cron)

### Wisp 自己的開發流程

- Hermes `/goal draft` 產生完成條件後便建立執行中的 Goal。Wisp 先在原對話來回起草，待人確認鎖定的規格、檔案、指令和預算才開工。後續階段、擴張範圍、人工交付驗收與套回各自有批准紀錄。Hermes Kanban 已有任務、工作者與審查相關功能，可以當底層候選。舊卡與它的狀態無法直接互換。[Hermes Goals](https://hermesagent.com/docs/user-guide/features/goals) · [Hermes Kanban](https://hermesagent.com/docs/user-guide/features/kanban) · [Wisp 批准與驗收](wisp-opencode-workflow.md)
- Hermes v0.23.3 的官方 OpenCode 選用技能已支援委派、日誌、取消與 ID 接續，做法是用 Hermes 終端工具呼叫 OpenCode CLI。Wisp 已經使用 OpenCode 官方 SDK 跑開發迴圈，自寫的部分是批准後的派工和候選隔離。Worker 只能使用核准的檔案與工具，主程序逐次記錄模型派送，綁定測試和候選版本後才可套回。官方技能的 CLI 委派本身無法保證這份任務契約。[Hermes OpenCode 技能](https://hermesagent.com/docs/user-guide/skills/optional/autonomous-ai-agents/autonomous-ai-agents-opencode) · [Wisp worker](../wisp/executors/opencode-worker.mjs)
- Wisp 的 Codex 執行路徑已沿用 Hermes 的 `credentialed_provider_request`。OpenAI API 執行路徑另有直接 Responses transport。本機 v0.23.3 的 plugin 憑證請求介面僅註冊 `openai-codex`。換掉直連前須有能保留 profile 隔離、禁止隱式 fallback 和逐次請求核對的上游介面。[Wisp provider](../wisp/extensions/core/provider.py)
- Gmail OAuth、Gmail API 和原串寄件由 Wisp 自行維護，與 Hermes Google Workspace 技能重疊。本輪只盤點。Android 安裝與更新屬於 Wisp APK 的發行流程，App 內的對話仍交給 Hermes Webapp。repo 根目錄的舊版 Calcifer CLI 與研究程式是歷史執行路徑，與現行 Wisp 插件安裝範圍分開。

### 這次的驗證

- 實際執行 Hermes v0.23.3 的 38 項原生專案樹測試，涵蓋工作區、分支、worktree 和未分類對話。
- Wisp 桌面測試 102 項通過。5090 `wisp smoke --offline` 完成候選驗收、套回與跨程序讀回，合成回應 4 筆，真實模型請求 0。
- 原生專案測試驗證的是合成資料。既有手動標籤、個人／專案偏好和任務卡的遷移尚未驗證。本次更新功能界線文件，保留執行程式及現有資料。

## 2026-11-18 歷史盤點

**Wisp 是以 Hermes 為入口的個人助理。** 選用的 `wisp-core` 開發插件以 OpenCode SDK 作為開發執行器，提供任務批准、候選驗收、備份套回與接續。[Wisp 開發流程](wisp-opencode-workflow.md)。

### 三者的分工

| 比較面向 | Wisp 目前 | 原生 Hermes Agent | OpenCode |
|---|---|---|---|
| 產品方向 | 日常與開發共用個人助理；目前以 Hermes 實現 | 通用助理與工具執行，包含開發 | 以程式開發為核心的 coding agent |
| 介面與 agent loop | 沿用 Hermes Desktop / Webapp | 官方提供並維護 | 自有 CLI、Desktop、Web 與執行器 |
| 模型供應商 | 沿用 Hermes 接點；目前驗證的登入路徑是 ChatGPT/Codex | 支援供應商設定 | 支援多種供應商與自訂設定 |
| Skills / MCP | 使用 Hermes 已有能力，沒有另造標準或接完所有外掛 | 原生擴充能力 | 也支援 Skills / MCP，不是 Wisp 獨有 |
| 記憶與接續 | 沿用 Hermes 記憶／對話；已驗證文件與歷史找回 | 有跨 session 的持久記憶機制 | 有專案指示與對話上下文；不推論其等同個人長期記憶圖譜 |
| 安裝與隔離資料 | Wisp 專用設定、固定封包、同名命令保護、重裝保留 | 官方安裝、profile 與更新機制 | 官方安裝與自身設定 |
| 開發閉環 | Hermes 原生隔離案例已驗證。選用插件也完成操作者協助的開發、驗收及套回 | 真正執行該案例的引擎 | 開發插件使用 OpenCode SDK 2.1.4 |
| 主動進度／額度治理 | 插件提供任務進度、本對話請求用量與離線收尾 | 可用原生能力作基礎 | 可用自身 agent 與擴充作基礎；本輪未實測 |

OpenCode 官方將它定位為開源 coding agent，提供三種介面與多供應商接點。[OpenCode 官方文件](https://opencode.ai/docs/) 明列這些能力；[MCP 文件](https://opencode.ai/docs/mcp-servers/) 與 [Skills 文件](https://opencode.ai/docs/skills/) 說明擴充方式。這些是上游能力，沒有因此自動整合到 Wisp。

Hermes Desktop 與其 CLI／gateway 共用 agent 核心及資料機制，Wisp 正在使用這個架構。[Hermes Desktop 官方文件](https://hermes-agent.nousresearch.com/docs/user-guide/desktop)。Hermes 的持久記憶本來就能保存偏好與專案資訊；這不能算成我們新開發的記憶系統。[Hermes 記憶文件](https://hermes-agent.nousresearch.com/docs/user-guide/features/memory)。

### 我們實際新增的功能

1. **Wisp 統一命令**：版本、診斷、狀態與準備入口。0.1.4 的 Linux 桌面設定讓命令與應用程式選單開同一個官方桌面；保留明確的瀏覽器入口。
2. **跨平台安裝包**：Linux Python／Shell，Windows PowerShell／CMD／Git Bash；安裝固定版 ZIP 並核對 SHA256 與檔案 manifest。
3. **安裝保護與可回復版本**：候選版本探測、逾時停止、同名命令與使用者修改保護；重裝復用設定，保留舊 releases。
4. **專用 profile 整合**：指定既有登入的 Hermes home，隔離資料路徑並清除會導向其他 profile 的繼承設定。這不是 OS 權限沙箱。
5. **舊 Windows Hermes 的相容準備**：把所需固定版引擎準備在 Wisp 目錄，保留原 Hermes 安裝與登入。
6. **安裝網站及操作文件**：提供固定下載與測試說明。現行網站仍是 0.1.3；不是託管私人聊天或 agent 的雲端服務。

### 我們完成的驗證，與沒有新增的功能

日常研究、保存與修訂文件、找回歷史、應用內提醒、拒絕、停止及斷線接續已有 Hermes 原生實測證據。這些成果證明底座可用，不能說是 Wisp 重寫了它們。

開發案例在隔離的 Knowledge Hub 副本完成閱讀紀錄搜尋：交辦、實作、Diff、一次真實退回修正、40 項測試、五檔接受套用及重開結案。搜尋功能是該驗證專案的成品，尚未合入正式 Knowledge Hub，也不是 Wisp 引擎的新功能。

Ubuntu 0.1.4 桌面已對齊 Hermes 0.23.2；使用者確認獨立視窗、原專案與對話正常。Windows 0.1.3 已確認安裝、登入、基本對話與立即重開；0.1.4 的 Windows 實機升級、完整開發流程和原生 Desktop 尚不能標為通過。OS 通知送達也沒有因此通過。

### 還沒有做出的產品能力

- 根據目標、自動選擇 Hydrogen／Codex／其他執行器的 Wisp router。
- API Quota Broker 與 Hermes 主流程的完整整合及切換驗收。
- 跨供應商額度、到期時間、成本和 fallback 的統一控制面板。
- Wisp 自有的長期記憶／知識圖譜、跨裝置同步與公司資料邊界。
- 跨工具的一致管理層。Wisp 目前管理自己的明確批准、取消、候選與驗收流程。
- 自訂瀏覽器、computer-use 執行環境或虛擬機。

供應商替換需在 Wisp 核對主模型、輔助模型、fallback 與實際任務。要把工作交給 agy，可請 Wisp 整理獨立目標與子任務，從對話下載 Markdown，親自交給官方 agy。

### 舊成果如何保留

舊版 `calcifer` CLI 保留 Codex 執行、任務契約、隔離與恢復功能。歷史 agy 工作階段與結果仍可查閱。含已啟用 agy 的舊路由若收到新的派工，就會提示人工文件交接。

目前最有價值的進展，是確認一套現成引擎可以承接日常和開發，並把啟動、安裝與保護流程做成可延續的成果。Wisp 更進一步的差異化，仍要由已確認的使用需求決定；這份說明不啟動下一階段。
