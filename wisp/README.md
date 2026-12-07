# Wisp 0.1.4 預覽版

在原生 Ubuntu 桌面輸入 `wisp`，以獨立視窗開啟 Wisp。Windows 標準安裝預設開啟 Webapp。另有經 5090 筆電實測的 Git Bash 設定，可開啟 Windows 原生桌面並連到 WSL2 的開發後端。日常對話、專案與開發工具沿用 Hermes。[5090 的入口、設定範例與驗收紀錄](../docs/handoffs/wisp-wsl-development-2026-11-21.md)

原始碼另提供選用的 **Wisp 開發流程插件**。它在 Hermes 對話中管理任務批准，用 OpenCode SDK 產生候選修改，支援 Diff、離線驗收、套回、撤回與接續。Ubuntu Webapp 有操作者協助的交付驗證。安裝方式、執行限制和驗收方法見 [Wisp 開發流程](../docs/wisp-opencode-workflow.md)。

同一面板另可查看來源／本地請求用量、執行前置條件，並在任務卡保存有來源的決策與待辦。接續摘要保留有效決策和未完成項目；保存紀錄不會派發新工作。帳戶配額、Broker 模型接入與跨專案知識圖譜尚未完成。

在已儲存的對話開啟「Wisp 任務 → 模型來源與用量」，可查看目前 profile 的 OpenAI API 或 ChatGPT／Codex 訂閱來源。選擇 Sol 6.2、Astra 6.2 和推理強度後，按「儲存模型設定」更新新對話與新任務的預設。既有任務依卡片上的模型設定繼續執行。

請求帳本依 UTC 日期顯示 profile 累計，並列出目前對話及其各張任務卡的用量。帳本含 Wisp 已提交派送的任務請求，以及 Hermes 可觀測的聊天請求嘗試。供應商有回報才列 tokens，分開顯示缺少回報的筆數與明確回報的零值。送出前取消的名額仍循原任務的額度規則處理。

從這份原始碼安裝 Wisp Core 後，可以對 Wisp 說「把這個需求整理成我能交給 agy 的目標文件」。Wisp 也可以在遇到適合獨立完成的子任務時提出這個建議。原對話中的 Markdown 附件列出必要背景、工作範圍、依序執行的子任務、每步交付物與驗收方式。你可以檢查文件、親自交給官方 agy，之後把結果帶回原對話。

0.1.4 原始碼與本機安裝流程在本 repo；既有網站下載仍是 0.1.3，不能用網站安裝指令取得尚未部署的 0.1.4。舊版封包不覆寫。

## 日常事務 Goal

在已儲存的對話打開「Wisp 任務」，點「建立日常 Goal」。填寫目標，為每份 Markdown 或靜態 HTML 交付物填好標題與簽核條件。也可在聊天用 `/goal daily` 討論草稿。核對規格後按「確認定稿並開工」。大型 Goal 在階段檢查點停下，按「暫停保留」可稍後接續，等候期間暫停計時。

工作者只在該 profile 的任務專屬資料夾製作核准文件。從原卡開啟每份交付物，再選「符合預期」或附註「需要調整」。點「依此意見追修」後會沿用同一張卡與工作階段。「本次修訂前後差異」顯示本輪修改。每次修訂皆須重新逐項簽核，再點「接受交付」。

新對話式 Goal 使用 ChatGPT／Codex 訂閱。從表單起草後，也在原對話核對成果與驗收。在聊天補充待確認問題後，原卡會標出本輪更新的欄位。開工前須回答標記為必要的問題，並核對操作步驟、預期結果及工作上限。

適用偏好會附帶日期和出處。「只改這次」僅影響本卡，「以後都這樣」可儲存為個人或本專案預設。可另外帶入本人所有且權限為 `0600` 的 `goal-preferences.json`，放在該 Hermes profile 的 Wisp 資料目錄 `plugin-data/wisp-core/`，每個鍵含建議文字及來源。它保存選出的條目，供新草稿採用。

選用 Agent Playbook 時，在上述私人設定的偏好鍵下用單一 `playbook` 物件取代 `text` 與 `source`。欄位為 `commit`（40 位指南版本）、`document`、`line`（從 1 計）、`sha256`（原始文件完整指紋）和 `date`（選錄日 YYYY-MM-DD）。只支援 Codex home 的 `AGENTS.md` 及固定快照的 `guides/engineering.md` 和 `guides/collaboration.md`。Codex home 取自 `CODEX_HOME` 或使用者主目錄下的 `.codex`。新草稿依需要核對核心首行、快照的 `SOURCE_COMMIT` 和文件指紋，只讀取指定條目作為建議。來源不符時先修正設定。既有卡保留原快照，已儲存的專案及個人偏好依序優先。沒有配置 Playbook 時不讀取 Codex 的檔案。

規劃與工作者使用卡片上核對過的偏好。未儲存的編輯會擋下開工，合計超過 3,800 位元組的偏好資料需先縮短。設定僅影響建議內容，無法授予操作權限。

「交付動作與授權」分別記錄私人預覽、合併、推送與部署的目標。驗收時仍可核對實際候選並重新確認。已開啟同專案跨對話接續時，重複核准過的目標可在新草稿顯示為建議。插件的 `POST /goal-delivery/check` 檢查這次授權、當前版本與精確目標，供交付操作執行前核對。

## 使用條件

- 已安裝官方 Hermes；本版驗證基準為 **0.23.1**，原始碼 commit `72c880370ff2e47dd587982ddded1b1ce90cfde4`。
- Ubuntu 桌面另對齊 **0.23.2**，commit `ae2a81ccc00e9b7c06301523e5bb09608397149c`。Windows 的引擎準備仍固定 0.23.1，沒有因 Linux 維護而升級。
- Linux：Python 3.10+、curl、瀏覽器。Windows：Windows 10/11、PowerShell 5.1+、瀏覽器。
- 安裝新的 Wisp profile 時，安裝器會用官方 Hermes 準備這個 profile 的鎖定依賴與 Webapp；首次需要下載，可能等候數分鐘。明確沿用既有 profile 時不自動重建；若缺少成品，另執行 `wisp prepare`。
- 模型使用自己的供應商帳號與配額。Wisp 安裝不包含免費模型額度，也不會自動派發任務。

尚未安裝 Hermes 時，先依 [Linux 官方安裝文件](https://hermes-agent.nousresearch.com/docs/getting-started/installation) 或 [Windows 原生安裝文件](https://hermes-agent.nousresearch.com/docs/user-guide/windows-native) 完成安裝。可用官方 installer 的 `--commit` / `-Commit` 固定上述版本。Wisp 安裝器不重裝或更新現有 Hermes。

Hermes 0.16.0 沒有本版使用的 `webapp` 命令，不能直接作為此入口的引擎。Windows 已有舊 Hermes 時，可先用隨版本提供的 `prepare-windows-engine.ps1` 在 `%LOCALAPPDATA%\Wisp\` 準備固定版引擎。它只執行官方固定版的 runtime stages，另寫入該目錄的 launcher，不更新原 Hermes、不發佈新的全域 `hermes` 命令，也不搬移登入。需要明確傳入既有 Python 的完整位置；既有 Wisp 設定或無法確認歸屬的資料目錄會使它停止。

這條相容性準備路徑已在 Windows 的 0.1.3 安裝中確認：引擎準備、Webapp 建置、登入、基本對話與立即重開均可用。0.1.4 的 Windows 實機升級與完整開發流程尚未驗收。新的 Wisp profile 須由本人登入一次。Chromium／Computer Use 選用套件不在這次初始準備內；瀏覽器 Webapp 仍會在 `wisp prepare` 建置。

## 安裝

從 [Wisp 安裝頁](https://momonong.me/sites/wisp/) 下載對應安裝腳本。先下載到本機、檢視，再執行；腳本會校驗固定版 ZIP 的 SHA256。

Linux：

```bash
curl -fL https://momonong.me/sites/wisp/install.sh -o /tmp/wisp-install.sh
bash /tmp/wisp-install.sh
wisp doctor
wisp
```

如果 shell 還找不到命令，使用 `~/.local/bin/wisp`。將 `~/.local/bin` 加入自己的 PATH 即可；安裝器不改 shell 設定。

Windows PowerShell：

```powershell
Invoke-WebRequest https://momonong.me/sites/wisp/install.ps1 -OutFile "$env:TEMP\wisp-install.ps1"
powershell -NoProfile -ExecutionPolicy Bypass -File "$env:TEMP\wisp-install.ps1"
```

Git Bash 可直接呼叫 Windows 安裝器：

```bash
powershell.exe -NoProfile -Command 'Invoke-WebRequest -UseBasicParsing https://momonong.me/sites/wisp/install.ps1 -OutFile (Join-Path $env:TEMP "wisp-install.ps1")'
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command '& (Join-Path $env:TEMP "wisp-install.ps1")'
```

這兩組安裝指令擇一執行。先裝好官方 Hermes；若已有 Wisp，直接重裝會沿用原設定與登入所在的 profile。不要為升級刪除資料目錄。

完成後關閉整個 Git Bash／Windows Terminal，再從開始功能表開啟新終端，輸入 `wisp doctor`、`wisp`。只新增使用者 PATH，不改系統 PATH。Git Bash 的 `wisp` 與 PowerShell／CMD 的 `wisp.cmd` 共用同一安裝、設定與登入。Windows 套件仍標預覽，實機驗收另記。

若 Windows 安裝目錄有使用者自行設定的 `git-bash-router.bash`，Git Bash 的 `wisp` 會將參數交給它。直接執行入口也會讀取此設定。路由腳本可再呼叫原入口，以處理沿用的命令。

### Windows 第一次使用與接續

1. `wisp doctor` 應顯示實際安裝的 Wisp 版本、已設定的 Hermes 路徑與版本。
2. `wisp` 應開啟本機 Hermes Webapp。已有登入會沿用；新的獨立 profile 由本人依畫面登入，不搬移認證檔。
3. 交辦「請建立今天的三項待辦，先只在對話中整理，不操作其他檔案」，核對能收到正常回覆。
4. 關閉分頁與終端，再開 Git Bash 輸入 `wisp`，應能找回同一對話及剛才的待辦。

若找不到 `wisp`，在新開的 Git Bash 用下列命令直接開啟已安裝入口。這不修改 shell 設定；成功後核對 Windows 使用者 PATH 是否包含該 `bin` 目錄，不要改用另一個 profile 重裝。

```bash
bash "$(cygpath -u "$LOCALAPPDATA")/Wisp/bin/wisp" doctor
```

0.1.3 納入候選探測逾時保護：15 秒仍無法確認版本時保留舊入口，停止安裝。新增 Git Bash 入口也有所有權與 hash 檢查；偵測到其他工具或手動修改時停止，不覆寫。

## 命令

| 命令 | 效果 |
| --- | --- |
| `wisp` | 原生 Ubuntu：啟動或連接 Wisp 使用者服務，開啟獨立應用程式視窗 |
| `wisp install-desktop` | 原生 Ubuntu：安裝 Wisp 應用程式捷徑與圖示 |
| `wisp open` | Linux／WSL：有桌面設定時開 Hermes Desktop，否則開 Webapp |
| `wisp desktop` | Linux：明確開啟設定的桌面；成品缺少時停止，不自動換入口 |
| `wisp webapp` | Linux：明確開啟瀏覽器介面；保留同一 profile |
| `wisp status` | 查 gateway／Webapp 狀態；不啟動服務 |
| `wisp doctor [--json]` | Linux 查 gateway 監聽位址與程序、前後端插件一致性、固定版 runtime、憑證檔權限與 SQLite 完整性 |
| `wisp secretary --engines` | 列出本機秘書引擎及設定狀態 |
| `wisp secretary --output <新檔>` | 從 stdin 提供任務，在私人檔接收待審建議 |
| `wisp smoke --offline` | Linux／WSL：用隔離範例檢查 Diff、測試、套回及新程序讀回 |
| `wisp migrate-profile [--dry-run] [--destination <path>]` | Linux／WSL：搬移目前 Wisp profile，保留時間戳備份 |
| `wisp prepare` | 準備獨立依賴與官方 Webapp；Linux 每個長步驟最長 20 分鐘 |
| `wisp --no-open` | Linux：在私人終端顯示一次性登入連結 |
| `wisp -NoOpen` | Windows：同上；不要分享或貼到聊天 |

離線 smoke 使用已安裝的 wisp-core、OpenCode 與 Bun。每次建立新的 `/tmp/wisp-smoke-*`，將範例、任務資料庫及 `receipt.json` 留在這個目錄。它以固定回應驅動 OpenCode，用 Linux 隔離執行測試，套回範例後由新程序核對同一個任務的 Diff、測試與套回紀錄。通過會輸出 `WISP_SMOKE_OK` 和 `model_requests=0`。

### 本機秘書

在 4090 的工作台開啟「本機秘書」，送出要整理的內容即可取得待審建議。這個入口和 `wisp secretary` 使用同一個 `local-secretary-v1` 引擎。建議包含草稿、證據、待補資訊、風險及決策，採用草稿後仍由既有的編輯、核對和寄送操作處理。

在**要使用的 Wisp profile** 建立 `plugin-data/wisp-core/local-secretary.json`，檔案須由當前使用者持有，權限為 `0600`。三個路徑欄位使用本機既有的絕對路徑。

```json
{
  "python": "/absolute/inference-environment/bin/python",
  "base": "/absolute/model-cache/851bf6e806efd8d0a36b00ddf55e13ccb7b8cd0a",
  "adapter": "/absolute/wisp-checkout/models/adapters/secretary-v1",
  "device": "cpu"
}
```

推論環境需要 Python 3.11 或相容新版、PyTorch、Transformers 與 PEFT。配置 `cpu` 使用 FP32，可和占用 GPU 的 Ollama 同時運作。配置 `cuda` 使用 BF16，需要支援 BF16 的 GPU 與至少 10 GiB 空閒顯存，省略 `device` 時沿用 `cuda`。模型使用 Qwen3.5-4B 的固定離線快照，adapter 須符合已驗收的 secretary-v1 權重指紋。[已驗證的套件版本](../data/distillation/secretary-v1/finetuning/requirements.txt)

```bash
wisp secretary --engines
wisp secretary --output /absolute/private-directory/new-review.json < /absolute/private-directory/material.txt
```

如需多輪輸入，可加 `--input-json` 並以標準輸入提供 `{"messages":[{"role":"user","content":"請核對現行條款。"}]}`。訊息須從 user 開始並與 assistant 交替，以最後一則 user 訊息結束。引擎執行完整任務，最多產生 1024 tokens。CLI 只輸出生成狀態，完整建議寫入新建的 `0600` 結果檔。來源 checkout 可用 `python3 -B wisp/launcher.py secretary --profile /absolute/scratch-profile` 指向隔離資料。

引擎列表的 `configured` 確認路徑及權限。推論另檢查權重指紋及可用顯存。缺顯存、已有進行中的推論或輸出格式錯誤均有獨立狀態，等待本機資源後可重新提交。

### Ubuntu 桌面入口

在已設定桌面引擎的 4090，點選 Wisp 圖示或輸入 `wisp` 會開啟 Wisp 獨立桌面應用程式。「我的案件」以待我決策、進行中、工作區及歷史分區。點選案件即在中間開啟原對話，右側可核對待補資料、原信引用和草稿版本變更。退回意見會先加入同一對話的輸入框，寄件仍須在檢查台核對當前版本並確認。「所有對話」可開啟 Hermes 原有對話清單，工作區、一般對話與開發功能仍由原引擎處理。Wisp Webapp 使用相同工作台，窄視窗的上方按鈕可在案件、對話與檢閱間切換。

4090 本機服務使用獨立 profile 和回環介面。可用 `systemctl --user status wisp-gateway.service` 檢查服務，並用 `wisp doctor --json` 核對六項狀態。[4090 本機服務交接](../docs/handoffs/wisp-v7-daily-launch-4090.md#4090-正式版)

執行 `wisp install-desktop` 後，可從 Ubuntu 應用程式清單開啟 Wisp，並加到 Dock 的最愛。辨識到既有 Hermes Desktop 版捷徑時，原檔會備份至 `$XDG_DATA_HOME/wisp-desktop/backups/wisp.desktop.hermes`。未設定 `XDG_DATA_HOME` 時使用 `~/.local/share`。

### 從 checkout 同步 Linux 安裝

在已核對版本的原始碼根目錄執行 `python3 -B wisp/install.py --from-checkout`。既有設定和已驗證歸屬的入口會沿用，安裝後的 `wisp` 可直接執行 `doctor --json`、`migrate-profile` 和 `smoke --offline`。

現有 profile 請先結束活動任務並正常關閉該 gateway，執行 `python3 -B wisp/install-core.py --hermes-home "$HERMES_HOME"` 更新後端和 Webapp 的插件。安裝器將已知的舊鏡像同步至同版，遇到手動變更時會保留現場。開啟 `wisp webapp` 後執行 `wisp doctor --json`，所有檢查通過時其 `ready` 為 `true`，exit code 為 0。缺少憑證檔會回報 `env_absent`，權限合格只代表檔案屬於目前使用者且為 `0600`。初次安裝且尚未建立任務庫時會回報 `task_database_absent`。

### 搬移現有 profile

Linux／WSL 上先關閉使用這份 profile 的 Hermes gateway、Desktop 和資料庫連線，再執行 `wisp migrate-profile --dry-run` 核對來源與目的地。執行 `wisp migrate-profile` 後，啟動器改讀 `~/.local/share/wisp/profile`。要指定其他位置請使用 `--destination`，目的地須尚未存在。重新安裝時會沿用現有設定。

命令將原 profile 與原設定留在舊位置同層的私人時間戳備份目錄。若程序中斷，重跑同一條遷移命令會先恢復或確認上次切換，再依目前設定處理。遷移完成後可執行 `wisp doctor` 檢查新路徑。

對 Hermes 套件管理器建立的可搬移 Python 環境，遷移器會將直譯器綁定到 profile 內同一版本與建置的工具。該工具須已存在。pnpm 指向外部 checkout 的專案索引由 pnpm 重建，其他外部連結會使乾跑與遷移停止。

### Linux 桌面設定與版本對齊

在既有 Wisp `config.json` 加入下列 `desktop` 物件。各路徑須換成當前主機已準備、已驗證的完整路徑；不改 `hermes_home` 或 `desktop_data`。本版不自動下載桌面或自動追蹤最新版。

```json
{
  "desktop": {
    "executable": "/absolute/pinned-source/apps/desktop/node_modules/electron/dist/electron",
    "app": "/absolute/pinned-source/apps/desktop",
    "hermes_root": "/absolute/existing-hermes-agent",
    "cwd": "/absolute/existing-workspace",
    "version": "0.23.2"
  }
}
```

`wisp doctor` 列出設定的桌面版本與後端版本；不同時提示對齊。`wisp` 只確認程序是否立即失敗，不把程序啟動當成 UI 驗收。桌面輸出保存在 `desktop_data/logs/wisp-desktop.log`，權限限本人；日誌可能含私人資訊，不公開上傳。重裝會保留整個桌面設定。

Linux 入口會清除繼承的 `HERMES_DESKTOP_*` 環境變數，再套用 Wisp 明確設定的資料、引擎與工作目錄。這可避免開發終端殘留的遠端 URL、測試模式或另一份介面覆寫本機設定。

保留舊 source/build、Wisp release、config、命令與 install receipt 後才切換版本。詳細建置與退回步驟見 repo 中的 `docs/wisp-preview-0.1.4.md`。舊版 0.1.3 安裝器不認識新增桌面設定，退回時應使用保存的入口與設定，不能假設重跑舊安裝器就會降版。

首次使用新的 Wisp profile，依 Hermes 畫面登入自己的模型供應商。關閉分頁不會停止 gateway 或背景工作；本版不提供一鍵終止所有工作的命令。

## 資料與現有登入

預設資料在 Linux `~/.local/share/wisp/profile`、Windows `%LOCALAPPDATA%\Wisp\hermes`；Wisp 設定在 Linux `~/.config/wisp/config.json`（遵循 XDG_CONFIG_HOME）、Windows `%LOCALAPPDATA%\Wisp\config.json`。原 Hermes home、登入與設定保留。這是設定與資料分離，**不是作業系統沙箱**；Hermes 執行工具仍有該使用者的權限。

若要沿用已登入的獨立 profile，可在首次安裝時明確指定 `--hermes-home` / `-HermesHome`，不複製憑證。還可指定 `--hermes` / `-HermesCommand`、`--desktop-data` / `-DesktopData`、`--webapp-dist` / `-WebappDist`。**重裝會讀取並沿用既有設定，不必重填這些參數，也不呼叫 Hermes 或重建依賴。** 自訂安裝位置仍需指定原本的 `--prefix`／`--config`／`--bin-dir` 或 `-InstallRoot`。明確傳入不同設定時，安裝器停止並保留現況。新 profile 預設只綁定 `127.0.0.1:18767`，停用背景 review，單次 agent 上限 20 turns。沿用的 profile 保持原設定。

同名 `wisp` 命令若不屬於此安裝，或已被使用者修改，安裝器拒絕覆寫。已修改的 release 也會保留。安裝器先驗證候選版本入口可執行，再切換 `wisp`；候選啟動失敗時保留現行命令與收據。這項檢查不代表模型登入或整體介面已驗收。安裝內容沒有 Hermes 原始碼、登入、模型 key、對話或專案資料。

## 回復與排查

- 找不到依賴或介面成品：先 `wisp doctor`，再 `wisp prepare`。只有偵測到官方「尚無已登記的依賴環境」錯誤時才呼叫 `hermes pm repair` 準備該 profile，其他錯誤停止；不執行 `hermes update`。指定預建成品時不重建介面；未指定時，官方工具會使用 Hermes 安裝中的建置快取。
- 首次準備中斷：命令與獨立 profile 會保留，修正錯誤後執行 `wisp prepare`。再次安裝只更新入口，不會自動重試下載或模型工作。
- 瀏覽器未開啟：在自己的終端執行 `wisp --no-open` / `wisp -NoOpen`。連結只用一次，請勿分享。
- 啟動逾時／狀態不明：先 `wisp status`，確認現有程序與任務；不要盲目重啟或重送。
- 想停用 Wisp：移除 Wisp 安裝收據列出的 `wisp` 命令（Windows 另移除其使用者 PATH 項目）；先保留 Hermes home、desktop 及 release 資料。這不會停止已在執行的 gateway，也不會解除原 Hermes 安裝。
- 網站只有公開安裝檔與文件；不託管你的聊天或本機 agent。主機可能保留一般 HTTP 存取紀錄；頁面沒有第三方分析程式。

本專案沿用 [Nous Research Hermes Agent](https://github.com/NousResearch/hermes-agent) 的官方介面與引擎；Wisp 為獨立入口，並非官方 Hermes 發行版。
