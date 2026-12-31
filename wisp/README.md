# Wisp 0.1.4 預覽版

[5090 → Ubuntu 4090 接手紀錄與驗收入口](../docs/handoffs/wisp-5090-to-4090-2026-12-09.md)

在原生 Ubuntu 桌面輸入 `wisp`，以獨立視窗開啟 Wisp。Windows 標準安裝預設開啟 Webapp。另有經 5090 筆電實測的 Git Bash 設定，可開啟 Windows 原生桌面並連到 WSL2 的開發後端。日常對話、專案與開發工具沿用 Hermes。[5090 的入口、設定範例與驗收紀錄](../docs/handoffs/wisp-wsl-development-2026-11-21.md)

原始碼另提供選用的 **Wisp 開發流程插件**。它在 Hermes 對話中管理任務批准，用 OpenCode SDK 產生候選修改，支援 Diff、離線驗收、套回、撤回與接續。Ubuntu Webapp 有操作者協助的交付驗證。安裝方式、執行限制和驗收方法見 [Wisp 開發流程](../docs/wisp-opencode-workflow.md)。

同一面板另可查看來源／本地請求用量、執行前置條件，並在任務卡保存有來源的決策與待辦。接續摘要保留有效決策和未完成項目；保存紀錄不會派發新工作。帳戶額度可在桌面主動查詢。Broker 模型接入與跨專案知識圖譜尚未完成。

追蹤目標的功能叫 **Wisp**。從對話輸入框旁的「Wisp」可以回到目前工作區。專案對話中的卡片先顯示進度與目標，等待檢閱時會說明下一步。點「查看任務卡」才展開測試、檔案差異和批准操作。這個入口反映原任務的狀態；跨對話的常駐監控尚未啟用。

Wisp 回報先說目前可用的成果、會影響使用的限制與要你操作的步驟。任務卡把模型、額度和時間收在「執行細節」。新版首次開啟會透過 Hermes 外觀設定將對話文字提高到至少 125%，之後可在「外觀 → 對話文字大小」自行調整。

在已儲存的對話開啟「Wisp 任務 → 模型來源與用量」，可查看目前 profile 的模型來源與 Hermes 回報的聊天用量。點「開啟 Hermes 模型設定」可調整預設模型與推理強度。手機與電腦連到同一個 Wisp profile 時，新對話和新任務共用預設模型。使用 ChatGPT／Codex 訂閱時，可在 Hermes 選擇 `gpt-6.3-astra` 和 `high`，複雜工作可選 `xhigh`。已批准的任務沿用卡片上的模型設定。

開發請求帳本依 UTC 日期顯示 Wisp 的派送收據，並列出目前對話中各張任務卡的用量。供應商有回報才列 tokens，分開顯示缺少回報與明確回報的零值。舊版聊天計數留在原資料庫，新聊天用量採用 Hermes。

從這份原始碼安裝 Wisp Core 後，可以對 Wisp 說「把這個需求整理成我能交給 agy 的目標文件」。Wisp 也可以在遇到適合獨立完成的子任務時提出這個建議。原對話中的 Markdown 附件列出必要背景、工作範圍、依序執行的子任務、每步交付物與驗收方式。你可以檢查文件、親自交給官方 agy，之後把結果帶回原對話。

0.1.4 原始碼與本機安裝流程在本 repo；既有網站下載仍是 0.1.3，不能用網站安裝指令取得尚未部署的 0.1.4。舊版封包不覆寫。

## 整理專案類別

原生桌面版的專案列表和「切換專案」側欄會按類別分組，標題右側顯示專案數。點標題或用鍵盤的 Enter、空白鍵可單獨收合及展開。在專案列表點「全部收合」就能只看類別，再展開想找的一組。搜尋或篩選類別時，符合的群組會暫時展開，清除條件後回到原本的收合狀態。未指定專案的對話仍從「未分類」開啟。

手機和電腦連到同一台主機的同一個 Wisp profile 時，未封存專案首頁會共用類別收合狀態。初次同步會採用第一台成功匯入的裝置上已收合的類別。之後回到首頁或切回視窗會讀取最新設定，停留在首頁時約每 15 秒更新一次。暫時離線的變更會保留在本機，恢復連線後再同步。如果另一台裝置已改過同一類別，會保留主機上較新的設定。

桌面側欄和封存清單仍依設定檔及連線保存在本機。連到尚未支援同步的舊版主機時，首頁也會沿用本機設定。

在網頁或桌面的「總覽」和「專案」裡，用「全部類別」篩選，也能在「專案」搜尋類別、專案或對話。按專案旁的「更改類別」，選擇類別或輸入自訂名稱，再按「儲存類別」。同專案的對話一起更新。選「未設類別」會記住這次清除。主機上的 Wisp profile 各自保存設定。

依專案的主要用途選類別，例如 Wisp 歸「AI 與開發」、Notes 歸「研究與寫作」、Selfhost Models 歸「系統與服務」、KaChing 歸「生活與財務」、Maker Studio 歸「創作與興趣」。熟悉的專案名稱有預設值，其餘可以留空。分類不會掃描檔案、加入工作區或變更已核准的權限。

要把單一對話移到另一個專案，請用該對話旁的「移至專案」。想引用或編輯資料夾，請另外在「Wisp → 工作區」選擇唯讀參考或主寫入。

## 從 Wisp 開發 Wisp

開發版可直接在同一台電腦分配 Codex 與 Gemini 的工作。打開「Wisp 任務 → 模型來源與用量」，點「查詢兩家訂閱額度」查看各自的剩餘比例與重置時間。「讀取來源與用量」只看本機紀錄。在原對話問 Wisp 兩家各做了多少工作，也只會讀取該對話的本機統計。

在 4090 的開發版選定一個專案後，可以直接說「請讓分工卡在規劃時顯示負責的服務，規劃完成再報修改進度」。Wisp 會先在本機找程式和測試，提出一張「專案自主開發」卡。預覽額度和可分享範圍，按一次「批准整批開發」，接著由 Wisp 排順序、派工、執行測試與有限次修正。交回檢閱時，仍由操作者核對差異後決定是否套回。支援範圍及停止條件見[訂閱協作](AGY.md)。

在 4090 上，開工前從動態微調或聚焦 Goal 的任務卡展開「訂閱分工開發」。選「自動分工」或指定一家，點「預覽分工」。核對可分享的目標、檔案和離線測試後，按一次「批准整批開發」。Wisp 會依剩餘額度把實作、測試和文件分給不同服務，再把修改合成同一份候選版本，重跑測試並交回原卡檢閱。專案原檔在最後套回前維持原狀。[使用範圍和限制](AGY.md)

在可檢閱或已套回的開發卡，選「查看任務卡 → 用訂閱協作」。點「從本卡起草」或自行輸入一段可以分享的獨立工作，預覽服務後再確認。回覆留在原卡，原本負責改檔和驗收的工作者繼續沿用原模型。[分派規則、登入條件與斷線處理](AGY.md)

已授權的操作人可用[兩台電腦的 agy 協作檢閱](AGY.md)，由工作類型分配主機或手動指定。工作結果附在同一張任務卡，人工核對取回的內容另有標示。跨機工作包仍由指定的操作人交接。

在開發版原生桌面選「專案」，打開 Wisp 的對話。對話右側的「檢閱進度」顯示目前的修改、測試和差異。寬視窗會自動打開，窄視窗可由下方展開。從輸入框旁的「Wisp」選擇實際開發目錄。在同一段對話說明目標、可修改的檔案和驗收方法。批准前核對路徑與指令，檢查通過後從原任務卡檢閱、預覽套回，再決定是否套回。切換對話會收起前一段的檢閱內容。

「文件已保存」表示可從交付物開啟文件。「已套回本機」只說明指定的專案目錄。Git 提交、推送、部署和手機安裝各自需要核對。若結果未確認，保留原工作，先查紀錄再行處理。

### 從既有的本機記憶接續

原始碼工具 `python3 wisp/import-history.py --ledger <本機 ledger.json> --thread T07 --project <專案絕對路徑>` 預設只顯示統計。T07 是範例，使用前應先核對該批資料的對話對照。可重複指定同一專案的對話。只採用有本人來源的決定與需求原句，略過模型建議、未解衝突和可辨識的敏感內容。改口保留來源，部分改口可查看先前原句。模型分類仍可能有誤，這些資料不構成操作授權。

指定 `--save --hermes-home <profile 絕對路徑>` 才會保存到該 profile。替換既有資料需要 `--replace`。只在同一專案已開啟分享、對話的任務可確定共同專案時顯示節錄。若另加 `--include-in-chat`，最多四則紀錄會隨同專案對話上下文傳給所選模型，可能是外部服務。未指定時只供檢閱。關閉專案分享後停止使用。工具不會自動掃描 Codex 或同步其他電腦。

### 離線回覆範例

`wisp/examples/reply-examples.jsonl` 提供合成草稿，預設均未批准。先在本機另存已審核的合成範例，僅將通過的項目設為 `approved: true`。執行 `python3 wisp/prepare-replies.py <已核准的 JSONL> <新的輸出目錄>` 產生分開的訓練和驗證檔。相同情境的 group 不可跨組，重複或不符合欄位規格會被拒絕。工具只處理輸入檔，不會呼叫模型、讀取聊天紀錄或訓練權重。

## 專案對話與手機連線

原生桌面的專案頁可搜尋已載入的專案、對話標題與摘要。有下一頁時可繼續載入。寬視窗選擇專案後，左欄切換專案，中欄開啟對話，右欄自動檢閱第一段對話。窄視窗可按對話旁的「檢閱」。按「更新」重讀任務，按「回到原對話」接續工作。僅在檢閱現有執行中任務時，視窗會隨首頁每 15 秒檢查新進度。展開差異、鍵盤焦點留在任務內容、視窗隱藏或檢閱封存對話時不會自動刷新。

檢閱僅讀取目前 profile 中同一對話最近更新的六張任務卡，包含壓縮前的對話片段。優先顯示待決定事項、符合目前候選版本的檢查、人工驗收、有效決定與待辦。每張卡最多預覽十二個檔名及八千字差異。原卡保留完整紀錄與批准操作。檢閱不會啟動工作、重新派工或更改批准狀態。

原生桌面與 Android 預設開啟「專案」。選擇專案可瀏覽或新增對話，「未分類」保留尚未歸檔的對話；「已封存對話」有獨立入口。兩端讀取同一個 profile 的 Hermes 專案、Wisp 分類與對話摘要。變更 Wisp 分類會移動對話在清單中的位置。任務卡和案件待辦可從「我的任務」開啟。

對話清單顯示短標題和一句摘要。第一個目標清楚後，Wisp 可在原對話中保存這份整理。尚在討論時顯示暫定主題，已有手動名稱的對話會保留原名。舊對話優先取用保存的摘要、已確認的 Goal 或可辨識的使用者決定。

Android 可安裝 [Wisp APK 預覽版](android/README.md)，iPad 用 Safari 開既有 HTTPS Wisp 入口。兩者使用服務端原有的對話、任務卡與登入。遠端主機需更新並啟用 Wisp Core，才會顯示「專案」。

### iPad 工作總覽

用 Safari 登入 [Wisp](https://wisp.momonong.me/)，從首頁進入對話時自動顯示「工作總覽」。關閉後可從輸入框旁的「總覽」再打開。如果曾手動停用，請到「設定 → 外掛」啟用「Wisp 開發流程」。從正式網址進入，通過網站帳密驗證後會自動登入工作區，不用另外註冊 Nous Research。主動登出工作區後，點「進入工作區」才能重新進入。瀏覽器可能仍記得網站帳密，共用裝置請使用私密瀏覽，用完關閉所有私密分頁。若看到「使用工作區帳密登入」，代表自動登入未完成，請勿填入模型供應商密碼。

總覽依目前工作區的未封存對話分類，顯示每個專案的卡片進度。展開「其餘任務卡」可看同專案的其他工作。總覽可見時每 15 秒讀取本機進度，並顯示所連主機回報的 GPU 狀態。開啟、回到頁面或手動更新時另查這台主機的 Codex 和 Gemini 訂閱額度。查不到時保留未知，不跨裝置合計，也不會送模型請求。

選「可分工」開啟符合條件的原卡，以「自動分工」預覽規劃。核對可讀與可改範圍、測試和訂閱後，按「批准整批開發」。Wisp 在已批准範圍內依任務與剩餘額度安排工作。回覆不明時先查原卡，不重送。檢閱與套回仍由使用者決定。詳見[訂閱協作](AGY.md)。

## 日常事務 Goal

在已儲存的對話打開「Wisp 任務」，點「建立日常 Goal」。填寫目標，為每份 Markdown 或靜態 HTML 交付物填好標題與簽核條件。也可在聊天用 `/goal daily` 討論草稿。核對規格後按「確認定稿並開工」。大型 Goal 在階段檢查點停下，按「暫停保留」可稍後接續，等候期間暫停計時。

Goal 完成後，從原對話點交付物名稱。文件畫面會標出驗收條件，可直接確認或說明要修改的地方。複雜的流程和方案可先約定交付一頁靜態 HTML 與 Markdown 原稿。需要使用 Answer Me With HTML 等外部技能時，須使用已配置、已核准的執行方式，產物也須符合原任務的預覽格式。

工作者只在該 profile 的任務專屬資料夾製作核准文件。從原卡開啟每份交付物，再選「符合預期」或附註「需要調整」。點「依此意見追修」後會沿用同一張卡與工作階段。「本次修訂前後差異」顯示本輪修改。每次修訂皆須重新逐項簽核，再點「接受交付」。

新對話式 Goal 使用 ChatGPT／Codex 訂閱。從表單起草後，也在原對話核對成果與驗收。在聊天補充待確認問題後，原卡會標出本輪更新的欄位。開工前須回答標記為必要的問題，並核對操作步驟、預期結果及工作上限。

一般對話的記憶由 Hermes 管理。Wisp 的「Goal 偏好」保留既有的個人與專案偏好，供草稿與批准後的交付採用。適用偏好會附帶日期和出處。「只改這次」僅影響本卡，「以後都這樣」可儲存為個人或本專案預設。`goal-preferences.json` 可從同一 profile 的 `plugin-data/wisp-core/` 提供建議，檔案須為本人所有且權限為 `0600`。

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

已有 5090 的 Windows／WSL2 路由時，可從現有 Hermes Desktop 建置獨立的 Wisp 視窗。在 Windows 原始碼目錄執行：

```powershell
python -B wisp/examples/windows-wsl/build-desktop.py --engine "$env:LOCALAPPDATA/Wisp/engine-source" --output "$env:LOCALAPPDATA/Wisp/desktop-wsl-client/wisp-native"
```

使用新版本的 `launch-wsl-desktop.ps1` 取代已備份的同名路由腳本。原本的 Git Bash `wisp` 會開啟 Wisp 的「專案」首頁。它仍連到同一個 WSL2 gateway，Windows 工作列使用 `org.momonong.wisp` 與 Wisp 圖示。這條入口的首頁從本機 WSL2 以唯讀方式取得任務，使用 WSL2 現有的 Node 22.19 以上版本。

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
| `wisp smoke --offline` | Linux／WSL：用隔離範例檢查 Diff、測試、套回及新程序讀回 |
| `wisp migrate-profile [--dry-run] [--destination <path>]` | Linux／WSL：搬移目前 Wisp profile，保留時間戳備份 |
| `wisp prepare` | 準備獨立依賴與官方 Webapp；Linux 每個長步驟最長 20 分鐘 |
| `wisp --no-open` | Linux：在私人終端顯示一次性登入連結 |
| `wisp -NoOpen` | Windows：同上；不要分享或貼到聊天 |

離線 smoke 使用已安裝的 wisp-core、OpenCode 與 Bun。每次建立新的 `/tmp/wisp-smoke-*`，將範例、任務資料庫及 `receipt.json` 留在這個目錄。它以固定回應驅動 OpenCode，用 Linux 隔離執行測試，套回範例後由新程序核對同一個任務的 Diff、測試與套回紀錄。通過會輸出 `WISP_SMOKE_OK` 和 `model_requests=0`。

### Ubuntu 桌面入口

在已設定桌面引擎的 4090，點選 Wisp 圖示或輸入 `wisp` 會開啟 Wisp 獨立桌面應用程式。「專案」首頁提供對話分類，「我的任務」讀取正式 profile 的任務卡，點選有聊天紀錄的卡片即可在同一視窗接續原對話。「進入對話」開啟本機對話介面，下方的「我的任務」可回首頁。Wisp 沿用 Hermes 的原生對話元件，另有自己的視窗身分與桌面偏好。`wisp webapp` 仍可明確開啟網頁入口。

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
