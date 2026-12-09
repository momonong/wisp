# Wisp｜Hermes 對話中的 OpenCode 開發流程

`wisp-core` 0.1.0 是隨原始碼提供的選用開發插件。Wisp 啟動器版本為 0.1.4，網站下載版本為 0.1.3。


## 操作方式

Hermes 保留原對話、日常助理與工具；Wisp 擁有開發任務、批准、額度、候選、驗收及套回狀態；OpenCode 官方 SDK 2.1.4 負責開發迴圈。沒有嵌入另一個 CLI 視窗，也沒有 fork Hermes／OpenCode。

| 操作 | 實際效果 |
| --- | --- |
| 在原對話描述單點問題 | Wisp 提出 Quick Fix 任務卡，列出可讀與可修改檔案、測試指令、模型與請求上限。按「批准開發」才會建立候選並啟動 OpenCode |
| 先討論需求 | 範圍待釐清時可在對話中起草小型或大型 Goal。輸入 `/goal draft` 加上想法會展開同一對話的 Wisp 任務面板。草稿卡可繼續討論或切換層級，資料齊備後才能按「確認定稿並開工」 |
| 批准開發 | 先檢查平台、隔離工具與固定執行環境；通過後才在候選副本執行核准工作。大型 Goal 從第一個已定稿的階段開始 |
| 批准驗收命令 | 每次核對精確 argv；唯讀候選、無網路、無主機 home 的 Linux 檢查環境 |
| 檢視 Diff 與結果 | 真實檔案差異、測試輸出／退出碼及額度；完整交辦與唯讀範圍可展開 |
| 在同一對話追修 | 若僅有一張待驗收的 Quick Fix 卡，可直接說明要改哪裡。也可在指定卡按「繼續調整」。下一輪沿用原候選、OpenCode session 和剩餘額度，卡片保留上一輪 Diff 和測試紀錄 |
| 追修需要另一個模組、測試或更多額度 | Wisp 先唯讀檢索專案。範圍擴張卡對照原範圍、新增可讀／可改檔案、測試 argv、額度與原因。按「批准擴張並繼續」才接續原 OpenCode session；按「拒絕擴張（保留第一輪）」回到原卡，仍可接受原成果或重寫回饋 |
| 大型 Goal 做完一個階段 | 在檢查點檢視本階段的 Diff、測試與累計執行時間。按「確認並進入下一階段」才派工；「在本階段繼續調整」沿用原 session；「暫停保留」讓同一卡下次仍可接續 |
| Goal 交付報告或畫面 | 在原卡檢視自動命令的退出碼與輸出，開啟各項交付物，逐項按「符合預期」或「需要調整」。按「依此意見追修」會把已保存的意見帶回原 session |
| 批准套用 | 當前候選的檢查全部通過後，按「批准套用」開啟來源檔案預覽，再按「確認套回這些檔案」寫回原專案 |
| 撤回／回復本次套用 | 只恢復仍符合本次套用內容的檔案；後來人工修改保留，衝突標示需處理 |
| 額度已用完／已確認停止 | 可先在候選目錄補完，再「預覽重新驗證 → 批准離線檢查」；僅跑原命令，0 次模型請求、總計最多 120 秒 |
| 重開接續 | 同一對話讀回狀態、收據、Diff、套用結果與來源，不重派；長交辦先壓縮再加入進度，驗收數只計當前版本與指紋 |
| 決策與待辦 | 在任務卡明確保存、標記待辦完成／重開或撤回決策；來源、版本與原文保留，不啟動新工作 |
| 專案接續與進度 | 讀取精簡摘要與下一步；同專案跨對話分享預設關閉，可明確開啟／關閉 |
| 模型來源與用量 | 面板上方展開後點讀取；只看本地設定與此對話全部 worker 帳本，分來源／模型統計，0 次模型請求。帳戶餘額、到期、tokens、費用未查詢 |
| 取消 | 先記 CANCEL_REQUESTED，再確認程序與請求結果；UNKNOWN 不自動重派或轉投其他模型 |

本機套回不等於 Git 提交、推送、合併或部署。這些都不會由插件順便執行。

## 原卡追修與範圍擴張

追修先比對目前已批准的路徑、命令和請求上限。範圍內的追修能直接接續。需要擴張時，後端以同一個任務 ID 保存卡片；人決定前，候選、原專案、模型請求數與執行秒數維持在上一輪的值。檢索不能安全辨認目標時，可以補充模組、相對路徑或完整測試命令。

| 任務狀態 | 使用者可觀察的結果 |
| --- | --- |
| `WAITING_SCOPE_APPROVAL` | 原輪的 Diff、測試輸出與 session 仍可檢視。重開可繼續決定同一個請求 |
| 拒絕後回到 `REVIEW` 或 `FAILED` | 稽核留下拒絕紀錄，上一輪的版本、候選及測試有效性保留 |
| `SCOPE_APPROVED` | 人的批准與來源指紋已持久化。如果補入候選檔案時中斷，可在同一卡上接續這次批准 |
| `SCOPE_RECOVERY_REQUIRED` | 批准後候選若被其他操作改動，卡片保存批准與現有檔案，原對話仍可討論或提出其他工作。核對並回復候選後可用同一筆批准重試 |
| `RUNNING` → `REVIEW` | 下一輪沿用 OpenCode session，舊輪次封存。卡片可分開查看每輪 Diff／測試與從最初基準起算的累計差異 |

SQLite 任務保留 `original_scope`、`scope_request` 與逐筆 `scope_history`。每筆由任務版本和一次性請求 ID 綁定，記錄前次已核准範圍、新增項目、回饋、原因、決定者和時間。只有原對話的人工決策端點能批准。新增上限併入原帳本，已用請求保留。

讀取 API 的 `execution_state` 回傳執行類型及 `waiting_for`。大型 Goal 用 `checkpoint` 保存待決定的階段與成果，決定後存入 `checkpoint_history`。交付清單以 `artifacts` 保存檔案版本、摘要及大小，`manual_reviews` 保存每項人工簽核歷史。既有自動驗收項目回傳 `type=command`。舊卡讀取時會補齊空值。[v5 唯一規格](goals/wisp-goal-v5.md)

## 階段檢查點與時間

定稿前可逐階段檢查標題、工作指示、可改檔及命令。最後一階段對累計候選重跑所有核准命令。第一階段完成後，OpenCode worker 結束，檢查點保存該次摘要、差異、測試輸出、session 與時間。核准接續後，在同一 session 啟動下一階段。在檢查點要求新檔或額度，仍需經過範圍擴張批准。

SQLite 分開保存已結算的執行秒數及當前活動區間。草稿、測試批准、擴張、檢查點、驗收與套用決策期間，執行時鐘凍結。監督程序看到 worker 退出會結算該區間；若兩者同時消失，重開時使用最後一次已記錄的執行心跳，並保留未確認請求。

## 怎麼使用

啟用插件後，開啟 Wisp 的應用程式或 `wisp webapp`。一般對話用 Hermes 側欄的「依專案分組」瀏覽。移動既有對話到另一個 Hermes 專案時，該對話會改用新專案的工作目錄。

要交辦開發，再在 Wisp 任務面板指定主工作區及必要的唯讀參考資料夾。對話歸在哪個專案僅供整理，任務卡的讀寫與執行範圍由批准決定。實際開發會使用已設定的模型額度。[功能界線](wisp-feature-comparison.md)

5090 上可在 Git Bash 執行 `wisp status` 查看 WSL2 Ubuntu 的 `127.0.0.1:18769` 是否 `active`。輸入 `wisp` 開啟連到該服務的桌面。

在儲存按鈕範例專案中，可以直接說「儲存按鈕連按兩下會送出兩次」。第一輪 Diff 出現後，在同一對話說「如果儲存失敗，按鈕要能再按重試」。套回後重開原對話，即可在同一張卡查看兩輪紀錄。[儲存按鈕範例](../wisp/examples/save-button/README.md)

小型 Goal 的草稿列出問題邊界、改動範圍與實作方式。大型 Goal 列出目標對象、成品樣貌、架構、介面、分階段驗收及停止條件。每項驗收列明操作步驟與預期結果。自動項目連到核准命令，人工項目連到要檢查的交付物。定稿清單保留在原卡。


## 在同一卡驗收測試和交付物

定稿時用 `spec.artifacts` 列出交付物的相對路徑與標題。文字交付物須在該 Goal 的可改清單內。舊式驗收條目會照常以自動命令驗收。下例可放入同一份已具備 `fields` 的 Goal 規格。其中 `plan-tests` 須對應提案中的核准命令。

```json
{
  "artifacts": [{"path": "reports/planner-review.md", "label": "任務計畫診斷報告"}],
  "acceptance": [
    {"type": "command", "steps": "執行規劃器回歸", "expected": "所有測試通過", "command_id": "plan-tests"},
    {"type": "manual_review", "id": "report-example", "steps": "開啟報告查看範例", "expected": "操作人能依範例修正自我依賴", "artifact_paths": ["reports/planner-review.md"]}
  ]
}
```

在卡片點交付物即可開啟該次交付的快照。可預覽純文字、Markdown、靜態 HTML 與 PNG。HTML 保留可安全呈現的文字與格式。PNG 是獨立的交付附件，worker 只可在定稿允許的最後階段提交有效 PNG，每張上限 256 KiB。每個版本最多 16 項，預覽內容合計上限 1 MiB。文字檔依原流程套回，PNG 保存於原卡的本機資料庫。追修文字時，未更換的 PNG 會沿用原圖並標明來源版本，該輪仍須重新簽核。只交付附件的 Goal 可在沒有可寫檔案的情況下開工，簽核後直接完成。

兩個視窗同時修改同一條簽核時，後端核對畫面版本。決定會記錄原對話、人工操作者、時間、意見、候選指紋與交付物 SHA-256。未提供意見時，追修帶入該項的操作步驟與預期結果。新輪次需要重新簽核；在同一版本手動調整候選並離線重驗後，也須按新的候選與交付物重新核對。所有已宣告交付物都可讀、所有必過命令成功且人工項目逐項通過，才可接受並預覽套用。

## 保存決策與待辦

在原任務卡展開「決策與待辦」，選類型、填寫內容，再按「保存這筆紀錄」。紀錄只附在這個任務，帶原對話、任務 ID、批准版本、GUI／委託操作來源與時間；最多 32 筆，每筆 1000 字。

待辦可標記完成或重新開啟，決策可撤回；原文與狀態事件保留。標記完成只改待辦，不代表程式驗收通過或 UNKNOWN 已解決，也不會啟動模型。兩視窗同時修改時，舊紀錄版本會被拒絕。

原對話會讀到有效決策與未完成待辦；其他對話仍須先有同專案分享批准。GUI 摘要最多 4 筆×280 字，模型每輪最多 2 筆×140 字，文字或筆數省略會明示；必要時以 `wisp_status(objective_id=...)` 查看完整來源。未建立全域偏好、跨專案知識圖譜或排程提醒。

## 限制與保護

- **已驗證平台**。Ubuntu x64 與 5090 筆電上的 Ubuntu WSL2 使用 Linux worker、Bun 1.4.4 和 OpenCode SDK 2.1.4。Hermes 0.23.2 已跑過真實模型開發範例。5090 的 0.23.3 已用真實模型完成 Quick Fix 兩輪追修與 Goal 逐條驗收。安裝器、GUI 與工作者共用前置檢查。缺少隔離工具或有效 runtime 時，會在啟動前保留提案。Windows 原生 worker 仍待移植。[Phase 1 實機驗收](handoffs/wisp-phase1-5090-2026-11-21.md)
- **檢查界線**：檔案與版本前置檢查不主動測 kernel／AppArmor／user namespace。實際驗收仍使用原 Linux 隔離；不自動調整系統設定。離線驗收不依賴模型 runtime。
- **模型**：支援 `hermes-openai-codex`（Hermes 的 ChatGPT／Codex 訂閱）與 `hermes-openai-api`（OpenAI Responses API）。提案依 Hermes profile 所選的供應商建立，已批准的任務保留其供應商和模型。OpenCode worker 只收到主機轉送的回應。Broker、自架模型尚未接入。若要交給 agy，可請 Wisp 整理 Markdown 目標文件，下載後親自交給官方 agy。
- **候選範圍**：最多 64 個明列 UTF-8 檔、每檔 256 KiB、總計 2 MiB，拒絕隱藏／秘密檔名、symlink、binary、越界。這適合小型明確任務，尚不能接任意大型 repo。
- **編輯**：`replace` 要唯一精確匹配；`replace_many` 同一檔最多 16 段，全部預驗後單次寫入，任一失敗則零修改。`edit` 可新增／整檔寫入。`search` 為 literal，提供 path 時只查核定檔。
- **檢查**：支援 `python3`／`python`／`node`／`npm` 精確 argv，不安裝依賴、不接網路或正式資料。輸出每串流約 16 KiB 保留頭尾；截斷明示，超過每串流 1 MiB 或時間上限停止。
- **額度**。預設 8 次請求、600 秒。主動開發與獲准執行測試時才計時，等人決定時凍結。獨立離線重驗使用自己的 120 秒上限。各輪修正共用已批准的總額度，worker 可看到剩餘請求及時間。
- **離線驗證**：只限已確定停止、請求均已結算的候選；不允許 UNKNOWN、活躍 worker、額外檔案、讀取範圍被改或刪檔。驗證綁定批准版本、候選內容與檔案權限。既有檔案沿用來源的普通權限，新檔案使用 `0644`。候選中的額外目錄會擋下驗證。早期已接受但尚未套回的候選須先核對權限並重新驗證。
- **套回**：逐檔原子替換與持久備份；多檔不是檔案系統交易。外部編輯器不遵守 Wisp 鎖時仍可能競爭，不能宣稱防禦任意惡意同使用者程序。
- **記憶**：帶來源的任務／批准／進度摘要；分享只在同 profile、同 repo。沒有跨專案知識圖譜、偏好自動學習、排程提醒或統一用量頁。

取消尚未提交的 reservation 可阻止派發；已提交的 in-flight 請求可能仍被供應商處理或扣額度。本機程序停止不等於遠端撤銷。原生 Hermes 的其他工具仍沿用原權限，本插件不是整個主程序的 OS 沙箱。

## OpenAI API 設定

在 Wisp 專用 Hermes profile 執行 `hermes model`，選 **OpenAI → OpenAI API**，在隱藏提示輸入該組織的 API key，再選擇支援 Responses API 與工具呼叫的模型。Wisp 從同一 profile 的 `.env` 讀取 `OPENAI_API_KEY`，並固定使用 `https://api.openai.com/v1/responses`。使用贈額時，請在 API 平臺的 Credit grants 核對組織、剩餘額度及到期日。

## 安裝及更新插件

請指定已存在的 Wisp 專用 Hermes home。升級既有插件前，先確認沒有活動任務，正常關閉使用該 profile 的 gateway，再執行安裝。

```bash
python3 -B wisp/install-core.py --hermes-home /完整路徑/Wisp專用HermesHome --npm-cache /既有npm快取
```

只用本機 npm 快取與固定 lock；不足就停止，不改上網。安裝保留舊插件備份，不更改 auth/config／啟用狀態，遇活動任務、驗證、套回或未受管修改時拒絕升級。

初次安裝在 **Capabilities → Plugins → Rescan** 找到 **Wisp 開發流程／wisp-core**，開啟 Agent 與 Desktop 部分。後端 Python 變更後，Rescan 或重新整理網頁不足以替換已掛載的 API；先確認無活動工作，再用 **Backend → Restart gateway**，或正常退出並重開專用 Wisp。保留原 profile、專案及登入。

5090 的 `wisp` 原生視窗從 `%LOCALAPPDATA%\Wisp\desktop-wsl-client\hermes\desktop-plugins\wisp-core\plugin.js` 載入前端。更新 WSL 插件時，也要備份並核對這份檔案與同版 `wisp/extensions/core/desktop/plugin.js`。在新瀏覽器初次使用 Webapp 時，若回覆只顯示 `::wisp-task{…}`，可從 **Capabilities → Plugins** 查看 Wisp 的 Desktop 開關，再開原對話。

## 驗證界線

Ubuntu Webapp 有操作者協助的任務交付與重開接續驗證。5090 的 Windows 原生桌面也已連到 WSL2，開啟原任務查看 Diff 與套回結果。Git Bash 的 `wisp smoke --offline` 使用合成模型回應，在真實 Linux 隔離環境執行測試，另開程序核對同一任務。全新 Windows 機器從公開安裝包重建此組合仍待驗收。[5090 實機紀錄與範例來源](handoffs/wisp-wsl-development-2026-11-21.md)

操作錯誤會保留至下一次明確操作或「關閉操作提示」，背景更新不會清掉。來源改變時先比對 Diff，候選改變時重驗；未確認結果先查原收據，不盲目重送。切換對話不沿用舊錯誤或成功提示。專案摘要核對已消失的 worker，UNKNOWN 保留而不重派。

「模型來源與用量」的模型設定連到 Hermes，聊天用量直接採用 Hermes 回報。Wisp 的開發用量來自已批准的任務收據。手動讀取本機收據不會呼叫供應商。已批准任務的 provider 綁定傳輸接點；未知來源在 owner 啟動前拒絕，不默認改投 Codex。Broker 尚未接入。agy 的人工交接只產生文件。

一般對話使用 Hermes 的記憶。Wisp 的「Goal 偏好」保存原有資料，只在規劃 Goal 或交付任務時採用。專案偏好從原對話的任務卡綁定專案。當輪明示要求、已批准的規格及執行額度優先。

```bash
# 使用已具備 FastAPI/httpx 的 Hermes Python；須容許本機子程序及 user namespaces。
WISP_OFFLINE_INTEGRATION=1 python3 -B -m unittest discover -s wisp/tests -p 'test_*.py' -v
node --experimental-vm-modules wisp/tests/desktop.test.mjs
```
