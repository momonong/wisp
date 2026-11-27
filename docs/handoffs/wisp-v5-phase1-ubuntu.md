# Wisp v5 Phase 1 Ubuntu 驗收

2026-11-27，原任務卡已通過「追修前先檢核範圍 → 拒絕並檢視原成果 → 再提案 → 批准後用同一個 OpenCode session 接續」的離線驗收。開發基準與當日抓取的 `origin/main` 均為 `2ca3439dd7f19e7666afc3206cc8ee83b24aaa9c`。[v5 原始規格](../goals/wisp-goal-v5.md)

## 真實專案副本

驗收從指定 Git 提交取出八個 Calcifer 任務規劃／模型路由來源、測試及 fixture 檔。第一輪交辦只描述「自己依賴自己卻只顯示一般循環」，Wisp 唯讀搜尋找出 `src/task-plan.mjs` 與測試。第二輪指定功能行為「同優先權的路由偏好 OpenCode」，另提供三個已知的唯讀測試相依檔。Wisp 推得新增的可改路徑 `src/model-router.mjs`、測試檔 `test/model-router.test.mjs` 與該測試的精確 argv。請求上限依回饋從 5 提到 10。

| 驗收點 | 實際觀察 |
| --- | --- |
| 範圍內追修 | 舊版任務卡可直接接續原 session，沒有擴張卡。額度用盡後，明確獲准增加額度才可再開工 |
| 待批准與拒絕 | Linux inotify 在原專案及候選所有既有目錄收到 0 個寫入事件。5 個候選目錄項目與 13 個來源目錄項目的內容、權限及修改時間完全一致。worker 啟動與模型派發增量均為 0，執行時間維持第一輪結算值 |
| 拒絕後 | 回到 `REVIEW`。第一輪版本、候選、Diff、20/20 測試輸出及 session 均保留。可接受第一輪，也可在同一卡重提。舊批准按鈕無法批准新請求 |
| 批准後 | 第一輪 20/20。第二輪規劃器 20/20、路由器 7/7。兩個行為探針在原始碼都失敗，在修正後都通過。第二輪獨立 Diff 只有路由器，累計 Diff 同時包含兩個模組 |
| 重新開啟 | 執行程序 PID `1334038`。待批准時由 PID `1334199` 讀回同一卡，套用後由 PID `1334468` 再讀。兩次均比對完整持久任務、事件、Diff 與測試輸出。最終候選 `ACCEPTED`，套回 `APPLIED` |
| 安裝版 smoke | 在全新暫存 profile 安裝此分支插件。候選與套回後檢查均為 exit 0。PID `1331806` 套回後，由 PID `1331878` 重開讀回 `APPLIED` |

此案例的卡號為 `547fa5d93d454ca2afbdada77878ae83`，兩輪共用 `ses_de4434b5fffeKBDhPeXaVmr1gg`。專案驗收使用 10 個合成模型回應，安裝版 smoke 使用 4 個。兩者的真實模型請求各為 0。實際執行 Bun 1.4.4、OpenCode SDK 2.1.4、Linux bubblewrap、SQLite 和 FastAPI。Ubuntu 為 24.04.5 x86_64，Hermes 安裝紀錄與來源標籤均為 0.23.3。Wisp 專用 profile 沒有 `.env`，目前程序也沒有 `OPENAI_API_KEY`，本次未驗證兩款模型的線上推論。[機器驗收收據](assets/wisp-v5-phase1-ubuntu/acceptance.json)

Ubuntu Chrome 158 以 React 渲染同一次 E2E 的待批准卡。兩個按鈕產生原任務、版本和擴張請求 ID。畫面呈現原／新增路徑、完整 argv、原因、5 → 10 額度，以及上一輪 Diff 與測試輸出。這次瀏覽器驗證使用本機按鈕轉接。正式 Hermes Gateway、已安裝桌面殼與使用者親自驗收仍待實測。[範圍批准卡畫面](assets/wisp-v5-phase1-ubuntu/pending-card.png) · [第一輪成果畫面](assets/wisp-v5-phase1-ubuntu/round-one-evidence.png)

## 回歸與重現

| 測試組 | 通過 | 跳過 | 失敗 |
| --- | ---: | ---: | ---: |
| Wisp Python，含真實專案副本 E2E | 186 | 0 | 0 |
| 桌面插件、官方 OpenCode SDK、CLI 人工交接 | 46 | 0 | 0 |
| 啟動器 | 33 | 28 | 0 |
| **合計** | **265** | **28** | **0** |

跳過的 28 項需要 Windows／可攜 PowerShell，與 Ubuntu 基準相同。驗收使用專用暫存 profile，既有使用者環境未部署。[逐項測試輸出](assets/wisp-v5-phase1-ubuntu/regression.txt)

在已有固定版 runtime 及支援本機 socket、bubblewrap 的 Ubuntu 測試環境，可於分支根目錄以包含 FastAPI 與 httpx 的 Python 重跑。

```bash
WISP_OFFLINE_INTEGRATION=1 python -B -m unittest discover -s wisp/tests -p 'test_*.py' -v
node --experimental-vm-modules --test --experimental-test-isolation=none --test-concurrency=1 wisp/tests/desktop.test.mjs wisp/tests/opencode.test.mjs test/live-cli.test.mjs
python -B -m unittest discover -s wisp -v
WISP_CONFIG="$fixture_config" python -B wisp/launcher.py smoke --offline
```

`WISP_SCOPE_E2E_RECEIPT` 可指向檔案以輸出真實專案案例的 Diff、測試原文、兩次重開比對與待批准卡。smoke 使用 `fixture_config` 指向已安裝此分支插件的專用測試設定。

## 後續階段

Phase 1 已驗證等待範圍批准時不扣秒數，以及批准後遇到中斷或候選衝突時的安全接續。既有程序中止計時修補在本分支仍通過 `git apply --check`。Phase 2 接續整合該修補、既有命令等候計時及 Goal 檢查點。Phase 3 接續交付物與逐項人工簽核。這兩階段的驗收均待後續執行。[狀態與資料契約](../wisp-opencode-workflow.md)

## 本機提交檔案清單

| 路徑 | 檔案 |
| --- | --- |
| `docs/goals/` | `wisp-goal-v5.md` |
| `docs/` | `wisp-opencode-workflow.md` |
| `docs/handoffs/` | `wisp-v5-phase1-ubuntu.md` |
| `docs/handoffs/assets/wisp-v5-phase1-ubuntu/` | `acceptance.json`、`regression.txt`、`pending-card.png`、`round-one-evidence.png` |
| `wisp/extensions/core/` | `__init__.py`、`collaboration.py`、`revision_scope.py`、`scope_approval.py`、`service.py`、`store.py`、`verification.py`、`workspace.py` |
| `wisp/extensions/core/dashboard/` | `plugin_api.py` |
| `wisp/extensions/core/desktop/` | `plugin.js` |
| `wisp/tests/` | `desktop.test.mjs`、`test_revision_scope.py`、`test_scope_approval.py`、`test_scope_e2e.py`、`test_scope_rest.py` |
