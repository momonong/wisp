# Wisp v5 晨間交接｜Ubuntu Phase 2 與 Phase 3

v5 的三個桌面開發目標已在本機功能分支完成。範圍擴張沿用已驗收的 Phase 1。大型 Goal 現在會停在階段檢查點，混合 Goal 能在同一卡開啟交付物、留下人工判定並依意見追修。下一個實機驗收是 5090 的真實模型與已安裝 Windows 桌面殼。[v5 原始規格](../goals/wisp-goal-v5.md) · [Phase 1 驗收](wisp-v5-phase1-ubuntu.md)

## 版本

驗收時間為台北時間 2026 年 11 月 27 日夜間至 28 日凌晨。

| 項目 | 本機 Git 提交 |
|---|---|
| 指定 main 基準 | `2ca3439dd7f19e7666afc3206cc8ee83b24aaa9c` |
| 已驗收 Phase 1 | `7723fcb5679ab9fa91c0934516b54a5d8afd1396` |
| Phase 2 計時與檢查點 | `6ecf530cd73ccc05660321672c2747ba74b30693` |
| Phase 3 交付物與簽核 | `f723edbeb5a2d4ff8ddc9a39be271f16394f3551` |

分支是 `feat/wisp-v5-core-durability`，工作目錄為 `/tmp/wisp-v5-core-durability`。這份交接另外提交在兩個功能提交之後。唯一規格 `docs/goals/wisp-goal-v5.md` 與原附件逐位元組相同，長度 12,104 bytes，SHA-256 為 `2459f3fe63a524354e6e45f8c91b2d2a81b131e5dd1bf18986965fefd29ba279`。

## Phase 2 驗收

| 驗收點 | 觀察結果 |
|---|---|
| 程序中止 | 整合既有計時修補。實測子程序在兩次檢視之間退出，監督程序即結算最後一段。取消、逾時、重複結算、獨立離線驗證、舊等待卡重開均有回歸測試 |
| 離開後返回 | 真實 SDK 與 SQLite 流程中，測試將系統看到的牆鐘分別推進 7,200 秒。等待命令批准及階段確認時，剩餘秒數均凍結。第一階段累計 1.017 秒，第二階段結束累計 2.280 秒 |
| 第一階段邊界 | 真實 Calcifer 規劃器副本先完成第一階段，20/20 測試通過。未來階段的讀、寫與測試命令均被主機拒絕。等待期間 inotify 偵測到 0 次候選寫入，第二階段啟動次數為 0 |
| 明確接續 | 暫停卡跨程序完整讀回，階段摘要、Diff、測試輸出、session 與時間一致。按確認後在同一個原生 OpenCode session 進入第二階段，累計候選通過 20/20 與 7/7。原階段及第二階段的獨立 Diff 均可讀 |
| 替代入口 | 中間階段停止時的離線重驗只執行該階段獲准的命令。重驗完成仍須回原檢查點。階段內如需新增路徑或請求額度，保留 Phase 1 的擴張批准流程 |
| 真實 Chrome | 卡片顯示階段、Diff、測試、凍結時間與三種決定。Chrome 按「暫停保留」後重啟本機 API，仍讀回同一卡。按「確認並進入下一階段」只送出一次派工。這次瀏覽器案例記錄派工，另一個真實 SDK 案例獨立驗證第二階段實際執行 |

專案案例卡號 `7cb8865775fe4282a185bd9a9cd70b6f`，執行、恢復與最後讀回的 PID 為 `1656441 → 1656566 → 1656822`。測試實際執行 Bun、SDK、bubblewrap、FastAPI 及 SQLite。兩次推進的是測試時鐘。專案案例用了 11 次合成模型回應。[Phase 2 機器收據與兩階段輸出](assets/wisp-v5-phase2-ubuntu/acceptance.json) · [檢查點畫面](assets/wisp-v5-phase2-ubuntu/checkpoint-waiting.png) · [重開後畫面](assets/wisp-v5-phase2-ubuntu/checkpoint-reopened.png)

## Phase 3 驗收

| 驗收點 | 觀察結果 |
|---|---|
| 開啟實際成果 | 同一卡有規劃器測試及兩項人工驗收。worker 在候選副本建立 `reports/planner-review.md`。原卡可開啟 UTF-8 報告、展開命令與測試輸出。兩輪實際測試各通過 20/20 |
| 人工閘門 | 在未簽核、有人要求調整或新版仍待確認時，直接呼叫接受端點皆回 HTTP 409。兩個視窗競爭同一條簽核時，只接受仍對應當前讀取版本的決定 |
| 同卡追修 | 操作者先認可可讀性，再要求補自我依賴範例。儲存的中文原文進入同一個 OpenCode session 的下一輪請求。第一輪兩筆決定保存於歷史，第二輪重新簽兩項。四筆紀錄均保有決定者、時間、候選指紋與交付物 SHA-256 |
| 完整接受與重開 | 新版自動與人工三項全部通過後接受並套回。第三個程序從 SQLite 讀回同卡、簽核、報告內容及 `APPLIED` 收據。事後暫時改動測試候選檔也能讀到原來已簽的快照 |
| 圖片與純交付 | 另一個真實 SDK 案例只追修 Markdown，PNG 完整沿用第一輪的位元組、SHA-256 與來源版本，該項仍須重新簽核。純 PNG Goal 可以用零個可寫原始檔開工，簽核即完成。純人工 Goal 手動調整候選後，可離線更新快照並重新簽核 |
| 真實 Chrome | 在 380 px 任務欄操作原卡，開啟 Markdown、要求修改、重啟後讀回短評、按原意見追修、批准真實本機測試、重簽並再次重開。Chrome 讀回 `ACCEPTED`。另有靜態 HTML 與行內 PNG 的渲染檢查 |

專案案例卡號 `83668a865406400e98d452bdd9edf2f8`，三個 PID 為 `1686294 → 1686453 → 1686607`。報告摘要從 `cfd99674…` 變成 `12d838a7…`。報告案例用了 9 次合成回應，獨立 PNG 追修案例用了 5 次。Chrome 另用獨立卡片及本機 API，收據記錄實際點擊、重開、畫面版本及預覽檢查。[Phase 3 機器收據、Diff 與簽核紀錄](assets/wisp-v5-phase3-ubuntu/acceptance.json)

[同一卡的指令與人工項目](assets/wisp-v5-phase3-ubuntu/mixed-command-and-manual.png) · [開啟候選報告](assets/wisp-v5-phase3-ubuntu/mixed-waiting.png) · [要求調整](assets/wisp-v5-phase3-ubuntu/mixed-changes-requested.png) · [重開已接受交付](assets/wisp-v5-phase3-ubuntu/mixed-accepted-reopened.png) · [靜態 HTML](assets/wisp-v5-phase3-ubuntu/html-static-preview.png) · [PNG 預覽](assets/wisp-v5-phase3-ubuntu/png-inline-preview.png)

## 回歸、安裝版與證據邊界

| 功能提交 | 核心 Python | Desktop、SDK、CLI | 啟動器通過 | 通過合計 | 失敗 | 平台跳過 |
|---|---:|---:|---:|---:|---:|---:|
| Phase 2 | 208 | 50 | 33 | **291** | 0 | 28 |
| Phase 3 | 230 | 56 | 33 | **319** | 0 | 28 |

28 項需要可攜 PowerShell 或 Windows 環境。每個提交都在獨立暫存 profile 實際安裝插件，再跑 `wisp smoke --offline`。每次 4 個合成回應、0 次真實模型請求，另一個程序核對候選檢查退出碼 0 及套回狀態 `APPLIED`。最終版安裝的 26 個插件與 worker 來源檔也逐一比對相同。[Phase 2 回歸與 smoke](assets/wisp-v5-phase2-ubuntu/regression.txt) · [Phase 3 回歸與 smoke](assets/wisp-v5-phase3-ubuntu/regression.txt)

本機為 Ubuntu 24.04.5 x86_64，本輪使用 Hermes 0.23.3、Bun 1.4.4、OpenCode SDK 2.1.4。按 Wisp 實際讀取憑證的方式檢查，已設定 profile 缺少可用的 OpenAI API key，當前程序也沒有 `OPENAI_API_KEY`。所有案例的真實模型請求均為 0。Chrome 使用真正的 Wisp React 插件及本機 FastAPI，桌面宿主介面由測試轉接。5090 的真實模型、已安裝殼和使用者親自驗收仍待實測。

監督程序與 worker 同時突然消失時，只能按最後一次已持久化的活動心跳結算。心跳目標間隔為一秒，作業系統排程可能增加誤差。待決策時間維持凍結，狀態不明的外部請求仍保留原收據。交付預覽以版本及 SHA-256 綁定，支援純文字、Markdown、靜態 HTML 與 PNG，每版最多 16 項、預覽內容合計 1 MiB。[工作流與格式上限](../wisp-opencode-workflow.md)

## 5090 最短實機驗收路徑

1. **取得相同版本。** 這次為本機提交，可在 Ubuntu 的功能分支匯出下列增量 bundle，經自己的私人管道帶至 5090。5090 的既有 Wisp repo 須有上述 main 基準。用一個新的工作目錄讀取 bundle，現有工作目錄可繼續使用。

   ```bash
   # Ubuntu，功能分支所在 repo
   git bundle create /tmp/wisp-v5.bundle refs/heads/feat/wisp-v5-core-durability ^2ca3439dd7f19e7666afc3206cc8ee83b24aaa9c

   # 5090 WSL2，在既有 Wisp repo 執行，將路徑替換成實際傳入位置
   git bundle verify /private/path/wisp-v5.bundle
   git fetch /private/path/wisp-v5.bundle refs/heads/feat/wisp-v5-core-durability
   git worktree add --detach ../wisp-v5-acceptance FETCH_HEAD
   cd ../wisp-v5-acceptance
   git merge-base --is-ancestor f723edbeb5a2d4ff8ddc9a39be271f16394f3551 HEAD
   ```

2. **更新專用安裝並跑 smoke。** 確認 5090 專用 profile 無活動任務，正常關閉該 gateway，再在驗收工作目錄執行 `python3 -B wisp/install-core.py --hermes-home "$HOME/.local/share/wisp/hermes"`。安裝器會尋找相同 lock 的既有 runtime。備份 Windows 的 `%LOCALAPPDATA%\Wisp\desktop-wsl-client\hermes\desktop-plugins\wisp-core\plugin.js`，用同提交的 `wisp/extensions/core/desktop/plugin.js` 更新，核對 SHA-256 為 `94d7eb4d45e4d0ab3a1321e6e8c0d236c3dbaa460e380301d793d10c75ac89ba`。恢復專用 gateway，在 Git Bash 跑 `wisp status`、`wisp smoke --offline`，確認 WSL 端點與 `APPLIED`。[5090 桌面與 WSL 的既有設定](wisp-wsl-development-2026-11-21.md)

3. **在已安裝原生視窗實際做一張 Goal。** 用 Git Bash 的 `wisp` 開原生殼，選一份可丟棄的 Calcifer 專案副本。在原 profile 選擇已獲授權的 OpenAI API 模型（`gpt-6.2-sol` 或 `gpt-6.2-astra`），核對卡上請求上限。在同一個 Goal 定稿兩階段。第一階段改善任務依賴自己的診斷並跑規劃器測試，第二階段產出含操作範例的 Markdown 報告。驗收同時放該命令與人工閱讀報告這兩項。

4. **按完再決定是否接受。** 第一階段點「暫停保留」，記下卡號、已用執行秒數，讓等待跨過預設 10 分鐘後重開。核對 Diff、計時、階段與 session，按確認才進第二階段。開報告，留一則要求調整的具體意見並追修。新版測試成功且人工重新簽核後，在副本接受、套回並重開。保存卡片畫面、模型名稱、請求帳本與 `APPLIED` 收據，作為這次 v5 真機驗收。[先前 5090 的 v4 實機紀錄](wisp-phase1-5090-2026-11-21.md)

## 提交檔案清單

### Phase 2（22 檔）

| 目錄 | 檔案 |
|---|---|
| `docs/handoffs/assets/wisp-v5-phase2-ubuntu/` | `acceptance.json`、`checkpoint-reopened.png`、`checkpoint-waiting.png`、`regression.txt` |
| `docs/` | `wisp-opencode-workflow.md` |
| `wisp/executors/` | `opencode-worker.mjs` |
| `wisp/extensions/core/` | `__init__.py`、`checkpoints.py`、`collaboration.py`、`execution_clock.py`、`executor.py`、`service.py`、`store.py`、`verification.py` |
| `wisp/extensions/core/dashboard/` | `plugin_api.py` |
| `wisp/extensions/core/desktop/` | `plugin.js` |
| `wisp/tests/` | `desktop.test.mjs`、`test_candidate_verification.py`、`test_checkpoint_rest.py`、`test_checkpoints.py`、`test_execution_clock.py`、`test_phase2_e2e.py` |

### Phase 3（28 檔）

| 目錄 | 檔案 |
|---|---|
| `docs/handoffs/assets/wisp-v5-phase3-ubuntu/` | `acceptance.json`、`html-static-preview.png`、`mixed-accepted-reopened.png`、`mixed-changes-requested.png`、`mixed-command-and-manual.png`、`mixed-waiting.png`、`png-inline-preview.png`、`regression.txt` |
| `docs/` | `wisp-opencode-workflow.md` |
| `wisp/executors/` | `opencode-worker.mjs` |
| `wisp/extensions/core/` | `__init__.py`、`artifacts.py`、`checkpoints.py`、`collaboration.py`、`integration.py`、`manual_reviews.py`、`revision_scope.py`、`scope_approval.py`、`service.py`、`verification.py`、`workspace.py` |
| `wisp/extensions/core/dashboard/` | `plugin_api.py` |
| `wisp/extensions/core/desktop/` | `plugin.js` |
| `wisp/tests/` | `desktop.test.mjs`、`test_goal_artifacts.py`、`test_manual_reviews.py`、`test_mixed_rest.py`、`test_phase3_e2e.py` |
