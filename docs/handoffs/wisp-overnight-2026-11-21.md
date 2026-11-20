# Wisp 夜間交接 · 5090 · 2026-11-21

四個里程碑的開發和免登入驗證已完成。5090 共用 WSL gateway 正在 `127.0.0.1:18769` 提供已驗證的 iPad/PWA 版本。Gmail 的回覆流程已在隔離環境通過。共用 gateway 與 Windows 桌面載入 Gmail 版仍待部署授權。分支為 `feat/wisp-phase1-collaboration`，本次所有提交都留在本機。[本輪規格](../goals/wisp-goal-v4.md)

## 本機提交與還原點

| 里程碑 | Commit | 內容 |
| --- | --- | --- |
| M0 | `3b678845cb5abc6906d8ca8a0203adf7f81beee4` | 已驗收 Phase 1 的安全還原點，包含正式 v4 規格。 |
| M1 | `3b045e3087a159a4388fe4297269ae33b11c6e14` | 定稿規格進入 worker，兩輪真實改碼、Goal 層級切換及 Astra 連線驗證。 |
| M2 | `f30be493e5d534e624bdf423623e5f0a17eeb5d4` | iPad PWA、私人 HTTPS 連線工具與跨裝置批准及重開證據。 |
| M3 | `3c9d77567d3066223efaaf953d841af485250e98` | Gmail OAuth、整串閱讀、可修改的版本化草稿、原串回覆及 人工寄送授權。 |

晨間交接另作一個純文件提交，以便在這份報告中列入四個實際 commit。分支未合併至 main，也未推送。隔離開發用的五個臨時 worktree 留在本機 `.tmp/worktrees/night-m2-*` 與 `night-m3-*`，可供重看驗收現場。

## 開發與模型

| 實測 | 結果 |
| --- | --- |
| 兩輪真實 Quick Fix | 同一卡、同一個 OpenCode session。Round 2 才要求新錯誤提示與重試測試，Diff 從 `20e5d1507e62fbfc` 變成 `b7e21d6e6613ce07`。測試從 2 項變為 3 項，全數通過。 |
| 正式 Goal | 同卡切換小型 → 大型，定稿前 0 次 OpenCode 請求。首批發現等待定稿的舊提案文字干擾執行，已修正 worker。修正後以新副本和相同舊文句重跑，單次定稿即產生 Diff，Round 1 共 5 次已結算請求。鎖定規格指紋 `3fc719932cf3252c` 前後一致，單按及防連按各自通過。 |
| 模型切換 | Wisp profile 的 `model.default` 可指定 Sol 或 Astra。對實際 `gpt-6.2-astra` 發出 1 次合成工具請求，HTTP 200、`response.completed`、回傳 `wisp_check({"value":"ok"})`。正式設定保留 `gpt-6.2-sol`、`high`。 |

可在卡片逐項核對新副本首次批准的結果。該大型 Goal 的來源專案仍可作為晨間 iPad 驗收範例。[首次定稿的 Diff](assets/wisp-night-2026-11-21/full-first-lock-diff.png) · [單按測試](assets/wisp-night-2026-11-21/full-first-lock-single.png) · [防連按測試](assets/wisp-night-2026-11-21/full-first-lock-double.png) · [完整 Phase 1 補驗](wisp-phase1-followup-2026-11-21.md)

## iPad 與私人連線

現用 WSL gateway 已載入 Wisp 自有 PWA 發行副本。從 `18769` 讀到 Wisp HTML、`viewport-fit=cover`、`application/manifest+json` 與 `standalone`。Manifest、180／192／512 圖示與啟動網址採同源路徑。新套件保留 Hermes 原本的登入與桌面程式。原生 Windows 入口亦支援切到已驗證 HTTPS origin 後的獨立 OAuth 桌面連線。

桌面 A 產生的 Quick Fix Round 2 在 iPad 模擬端 B 顯示單欄 Unified Diff。直向 768×1024、橫向 1024×768 都可捲到內容底部，操作列距可視區底部 8.67 CSS px，捲動前後位置相同，「批准套用」熱區為 80×44 CSS px。B 點批准後核對範圍，再點確認。兩個新瀏覽器 context 重新登入後均讀到 `ACCEPTED / APPLIED`。Round 1 與 Round 2 的完整 Diff 和各輪測試輸出在 A、B 及重開後的 SHA-256 全部相同。資料庫各有一筆接受與套回事件，來源檔重跑 Node 測試 3/3 通過。批准後首次自動讀取遇到同頁兩個狀態提示，調整定位後以唯讀方式重開核對。[直向截圖](assets/wisp-night-2026-11-21/ipad-portrait.png) · [橫向截圖](assets/wisp-night-2026-11-21/ipad-landscape.png) · [瀏覽器量測與來源檔收據](assets/wisp-night-2026-11-21/ipad-relay.json) · [自動驗收程式](../../wisp/tests/ipad-relay.mjs)

私連腳本在開啟 Serve 前逐一核對 loopback 綁定、Hermes 登入閘門、精確的 HTTPS origin、匿名 API 拒絕結果，以及這台裝置的 tailnet 路由。5090 本機模式的拒絕路徑已實測。Windows 安裝了 Tailscale CLI，本次其 daemon 未提供可用狀態。WSL 的 Nous Web Access 帳號也尚未登入。實體 iPad 的主畫面、兩端帳號登入及私網 HTTPS 需在裝置上確認。[iPad 三分鐘步驟與首次設定](wisp-ipad-private-access.md)

在獨立的官方 Hermes 服務驗證登入閘門，loopback 的 health 回覆 200 並要求驗證。對 tasks API 的匿名請求在 loopback 與模擬 HTTPS origin 均回覆 401，經官方密碼登入後同一 API 回覆 200。HTTPS origin 部分由 ASGI 測試，實際 tailnet 路由留待裝置登入。[驗證收據](assets/wisp-night-2026-11-21/private-auth-gate.json)

## Gmail 原串回覆與寄送閘門

Wisp 在目前 profile 檢查 Google 桌面 OAuth 設定、授權範圍與到期時間，並顯示具體路徑及登入指令。讀信時會讀取整串。擬稿時的收件人與回覆標頭來自已讀原信。模型可搜尋、讀信及擬稿，寄送需要使用者點擊精確版本的授權卡。SQLite 會保存人工改稿、送件狀態與 Message-ID。若服務無法確認送件結果，重新開啟也會阻止重送。

| 瀏覽器驗收項目 | 已觀察到的結果 |
| --- | --- |
| 缺憑證、讀串、擬稿 | 顯示用戶端 JSON、權杖檔、登入命令。搜尋後以 `format=full` 讀取合成會議串兩封信，讀到第二封修改的時間。測試用過期憑證更新 1 次。 |
| 寄出前 | 缺憑證、模型擬稿、卡片顯示、人工改稿保存、重載頁面及模型要求寄出，六個檢查點的寄信請求均為 **0**。模型要求寄出被拒，同一 Gmail 對話的 terminal 也被閘門阻擋。 |
| 人工批准 | 在真實 React 卡快速雙擊「授權寄出」。GUI 送出 1 個寄件請求，測試 Google 端收到 **1 次** `messages.send`。解碼 MIME 後，收件人、手改正文、原主旨、原 threadId、父信 In-Reply-To 與兩封 References 均符合預期。 |
| 重開與故障 | 關閉再開 Chromium 仍顯示同一份已寄出草稿。另以兩個獨立 Python 程序從同一 SQLite 讀取收據。在測試中終止等待 Gmail 回執的寄件程序後，逾時讀為 `SEND_UNKNOWN`，再次批准被拒。 |

瀏覽器使用正式 Wisp React 元件、工具處理器、FastAPI 路由、SQLite 與 Gmail HTTP client。外部 Google 服務由只監聽 loopback 的合成 HTTP 端點代替，測試介面提供 Hermes 元件所需的 session。另以真正的本機 OAuth callback 驗證錯誤 state 回覆 400、正確回呼回覆 200 且只兌換一次授權碼。Google 帳號登入與真實郵件投遞留給早晨驗收。[缺憑證畫面](assets/wisp-night-2026-11-21/gmail-missing-credentials.png) · [批准前](assets/wisp-night-2026-11-21/gmail-draft-before-approval.png) · [重開後](assets/wisp-night-2026-11-21/gmail-sent-after-reopen.png) · [逐次呼叫與 MIME 收據](assets/wisp-night-2026-11-21/gmail-browser-receipt.json) · [瀏覽器驗收程式](../../wisp/tests/gmail-browser.mjs)

同一版也載入了 5090 上的獨立 Hermes 0.23.3 gateway。在全新空白 profile 的官方 Webapp 選擇稍後設定模型，到 Plugins 啟用 Wisp 桌面插件，直接打開右側 **Wisp Gmail** 面板。匿名 status 回覆 401，瀏覽器經官方本機登入後讀到 200 與 `missing_client`。用戶端檔、權杖檔和登入指令都逐一核對至該 profile。插件只發出一個 GET、零次寄件，主程式 RPC 錯誤為 0。另外用預先寫入的合成歷史對話試開設定卡也回覆 200，該次 Hermes 的 `session.resume` 出現 4001 提示。早晨可直接從已通過的右側面板開始。[正式面板截圖](assets/wisp-night-2026-11-21/gmail-official-setup.png) · [兩個入口的收據](assets/wisp-night-2026-11-21/gmail-official-setup.json) · [官方密碼登入路由收據](assets/wisp-night-2026-11-21/gmail-official-route.json)

## 離線回歸與服務狀態

最終離線套件從 Milestone 3 的 Git 暫存內容另建乾淨工作目錄，使用本機固定版依賴。暫存版、隔離安裝與現用入口的 smoke 各自建立測試專案並用另一個程序重開資料庫。[測試計數、封裝指紋與 smoke 收據](assets/wisp-night-2026-11-21/offline-regression.json)

| 執行範圍 | 結果 |
| --- | --- |
| Git 暫存版的 Wisp 核心插件 | `python -B -m unittest discover -s wisp/tests`，138/138 通過，含 Gmail OAuth、併發批准、程序中斷與防重送。 |
| 安裝、啟動與平台回歸 | `python -B -m unittest discover -s wisp`，61/61 通過。Windows PowerShell 5.1 與 PowerShell 7.6.9 另各自通過 `test-wsl-desktop-launch.ps1` 的本機 ticket、HTTPS OAuth 及拒絕路徑。 |
| 桌面與 OpenCode SDK | Node 共 40/40 通過，其中桌面 39 項、官方 SDK 1 項。使用 Hermes 0.23.3、OpenCode SDK 2.1.4、Bun 1.4.4。Hermes 模型路由四組組合全數符合預期。 |
| 可重製封裝 | 在乾淨目錄連建兩次 0.1.4 啟動器 ZIP，逐檔驗證 manifest，SHA-256 均為 `635fac403da25325b6b440cd6a42342ac7870e9f1b277a0f661fd28620d354a5`。 |
| 新版隔離安裝 | 由正式 `install-core.py` 安裝至新的 WSL 暫存 profile，逐檔比較 Gmail、後端路由與桌面插件，再從 Wisp CLI 執行 `smoke --offline`。候選測試退出 0，獨立程序讀回 `APPLIED`，4 次合成回應、0 次模型請求。 |
| 現用 Git Bash 入口 | `wisp smoke --offline` 回報 `WISP_SMOKE_OK synthetic_responses=4 model_requests=0`。套回到一次性範例後，獨立程序讀回 `APPLIED` 與 exit 0。`wisp status` 回報 `WSL2 Ubuntu · 127.0.0.1:18769 · active`。`/api/health` 回覆 HTTP 200、`ok=true`，系統只監聽 loopback，0 個活躍代理。 |

自動批准審查拒絕把 Gmail 版安裝至共用 `18769` 並重啟，理由是先前的服務授權限 Phase 1。本次 M3 嘗試在執行前即被攔下。共用服務的驗證涵蓋現用 PWA、跨裝置接力與 Git Bash smoke，Gmail 的程式與驗證皆保存在本機功能分支。正式切換時需明確授權更新 5090 的 WSL Wisp 插件、Windows 專用桌面前端，並在閒置時短暫重啟該 gateway。

## 早晨十分鐘人工實機驗收

首次的 Tailscale 裝置登入、Nous Web Access 註冊、Google Cloud 桌面用戶端建置，以及 Gmail 版獲准載入共用服務，請在計時前完成。交付前已核對隔離 `full-save` 範例仍在 Round 1 `REVIEW`，來源檔存在。請在 iPad 套用之前保留這個 WSL 暫存範例。Gmail 使用兩個自有信箱，以下時間為操作估計。

| 時間 | 操作 | 通過條件 |
| --- | --- | --- |
| 0–3 分 | 用 iPad 從主畫面打開私人 HTTPS Wisp，在「建立手動儲存可靠性大型 Goal 草稿」對話檢視 Round 1，批准預覽中的範例變更，再重開 iPad 與桌面。 | 獨立視窗、直向 Unified Diff、橫向與底部按鈕可用。兩端均維持相同已套回狀態、Diff 及兩項通過測試。[iPad 三分鐘步驟](wisp-ipad-private-access.md) |
| 3–6 分 | 在已載入新版的 5090 Wisp 確認設定路徑，手動完成 Google OAuth，讓 Wisp 讀測試會議改期整串並擬回覆。 | 面板顯示授權就緒，草稿引用最後一封的新時間。[Gmail 登入與權限](wisp-gmail-acceptance.md) |
| 6–8 分 | 核對收件人與原主旨，改稿、保存、重開。 | 修訂保留，Gmail 寄件備份中仍沒有這封回覆。 |
| 8–10 分 | 在卡片按一次「授權寄出」，開啟另一個測試信箱的原串，再重開 Wisp。 | 原串僅新增一封正確回覆，Wisp 仍顯示已寄出及收據。[原串回信驗收](wisp-gmail-acceptance.md) |
