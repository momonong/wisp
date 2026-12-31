# Wisp 原生 Gateway 與 HP 反代

這份候選配置讓 Ubuntu 的使用者層 systemd 監管前景 Hermes gateway，並由 HP Caddy 在每個 Wisp 請求轉送前驗證身分。拓樸沿用瀏覽器 HTTPS → Cloudflare Tunnel → HP Caddy。HP 到 Ubuntu 另外使用受限制的加密轉送，兩端的 HTTP 都留在各自的 loopback。`wisp.momonong.me` 是建議子網域，以下配置先以隔離環境驗證。

Wisp Webapp 的首頁、靜態資源、API、OAuth 回呼、unknown path 與 `/api/ws` 升級共用同一個 Caddy Basic Auth 閘門。Caddy 只接受來自 loopback 的 HTTPS Tunnel 流量，核對 Host，拒絕其他 Origin，並要求 WebSocket 帶精確 Origin。Caddy 移除 Basic Authorization 與外來代理／身分標頭，重建 `Host`、`X-Forwarded-Host`、`X-Forwarded-Proto: https` 與 `X-Forwarded-Port: 443`，保留原始路徑、查詢、Cookie 與升級協定。Hermes 層仍驗證自己的瀏覽器 session。Caddy 帳密限此站使用。

## 上線前在 Ubuntu 核對

1. 核對固定版 Hermes、已準備的 Webapp，以及 Wisp 安裝器的 `config.json` 指向專用 profile。核對既有 gateway、任務與監聽埠。若同一 profile 已有程序，等執行中的工作安全結束後，再依允許的切換程序處理。模板不使用 `--replace`。
2. 在該 profile 的 `config.yaml` 讓 `webapp.enabled` 為 `true`、`webapp.host` 為 `127.0.0.1`，並選擇核准的專用 `webapp.port`。在 Hermes 的 Web Access 用自訂 URL 登記精確的 HTTPS origin 及其 `/auth/callback`。可沿用 Wisp 的 `private_access.py configure` 登記回呼，命令需要同一個 Wisp 安裝的 `WISP_CONFIG` 和 Hermes Python。確認沒有為該 profile 啟用額外的 Webhook、API server 或其他對外監聽的 connector。
3. 把 `native-gateway.env.example` 的值改成實際絕對路徑、專用埠與確定的 HTTPS origin，放在 `%E/wisp/native-gateway.env`，一般是 `~/.config/wisp/native-gateway.env`。這份環境檔只放位置、origin 與埠。`WISP_GATEWAY_ENTRYPOINT` 指向受控 checkout 或安裝位置，需保留旁邊的 `launcher.py` 與 `private_access.py`。模板用相同的 Hermes runtime 檢查實際 Webapp 設定，錯誤則以 78 停止，避免持續重啟。
4. 先以 `systemd-analyze --user verify <unit-path>` 核對模板。獲准啟用後才把它裝進原生使用者設定目錄的 `systemd/user/`，執行 `systemctl --user daemon-reload`、`systemctl --user enable --now wisp-gateway.service`。若需登出或重開機後仍服務，先核對該帳號的 user manager 與 linger 狀態，再按實際政策處理。
5. 先查 `systemctl --user is-active wisp-gateway.service` 與 `ss -ltn`，確認專用埠只有 `127.0.0.1` 監聽，本機 Webapp `/api/health` 報告 `auth_required`，匿名 Wisp API 回 `401` 或 `403`。若有同一服務的額外 listener、匿名存取成功，或原本使用中的程序受影響，先停止切流。

## 上線前在 HP 核對

1. 唯讀比對目前 Cloudflare Tunnel、Caddy listener、host routing 與轉送相關設定，先核准 Wisp 的獨立 hostname 和權限。確認此 hostname 所有流量都經 HTTPS 到既有 cloudflared，Tunnel 保留 Wisp Host 並設定外部的 HTTPS 協定標頭。明文 edge 請求須在要求輸入帳密前升級或拒絕。為 Wisp host 整站停用 Cloudflare 快取，避免公開快取已登入的資源。
2. 建立或核對專用的私有轉送端點。可沿用受限 SSH reverse forward，把 HP 的 `127.0.0.1:<relay-port>` 連至 Ubuntu `127.0.0.1:<wisp-webapp-port>`。分別核對兩端無對外 listener、SSH host key 與作用域，以及中斷時轉送會失效。使用正式核准的帳號、連線政策及唯一的 relay 埠。
3. 在服務管理的私有設定中指定 `WISP_PUBLIC_HOST`（例如 `wisp.momonong.me`）、`WISP_CADDY_LISTEN_PORT`（現有 HP cloudflared 所用的 Caddy loopback HTTP 埠）、`WISP_RELAY_PORT`（上一步的 HP 端 loopback 埠）與 `WISP_CADDY_AUTH_FILE`（僅管理者可寫、Caddy 可讀的絕對檔案路徑）。帳號檔每行為「使用者名稱、空格、Caddy bcrypt 雜湊」，用 `caddy hash-password --algorithm bcrypt` 從本機私密輸入取得。密碼、帳號檔及完整解析後的設定不得寫入版本庫或輸出到日誌。
4. HP 唯讀狀態回報的主檔與共用 include 摘要，均和 `selfhost-servers` 的 `45d9657` 不同。以上線當時的 HP 現場備份為基線，只在 Caddyfile 最外層匯入此 Wisp site，保留其他路由和 include。用 **HP 實際運行版本**與正式服務相同的變數執行 `caddy validate`。現行受限路由操作只涵蓋已管理的路由，查閱正式差異和新增此站均需各自取得適用授權。確認 Caddy 的管理與 reload 流程後再載入，驗證成功才切換此 hostname 的 Tunnel route。
5. 以外部 HTTPS 驗證首頁、JS/CSS、manifest、service worker、Wisp API、OAuth callback 與 WebSocket 的匿名 `401`／`403`，確認偽造身分標頭無效。再用授權瀏覽器完成 Basic Auth 與 Hermes 登入，核對正確的登入回呼、資源、API、同一對話的 WebSocket 更新與重載。另查公開首頁和相鄰服務。若出現匿名 `2xx`、錯來源被轉送、公開首頁回歸或頁面功能失效，停用新增的 Wisp hostname 路由，並用備份還原 Caddy 設定。

前景 gateway 持有該 profile 的共用鎖。若有未完成的遷移，先用 `wisp migrate-profile` 恢復該交易，再啟動服務。設定了公開 origin 的 Hermes Webapp 也需要它自己可用的登入方式，上線前須實際完成第二層登入。

## 本機驗證

在 repo 根目錄執行 `python -B -m unittest discover -s wisp -p test_native_gateway.py -v`。測試系統需有 `systemd-analyze`、Caddy，並能建立隔離 loopback socket。它會離線驗證使用者層 unit，以臨時 profile 模擬前景引擎的啟動／拒絕，並實際跑 Caddy、共用首頁、合成帳號及測試上游，檢查 HTTP 和 WebSocket 傳輸。真實 HP 設定載入、跨主機轉送、Cloudflare HTTPS、Nous 登入與實體瀏覽器操作屬上線驗收。

## Wisp 網頁單次登入（2026-12-31）

在 [Wisp 首頁](https://wisp.momonong.me/) 通過網站驗證後，HP 只為這個子網域的單一網站帳號 `morris` 建立同名 Hermes 工作階段。持有這組入口帳密就能進入工作區。請勿將這組帳密分享給其他人。兩組密碼仍獨立，使用者在首頁改入口密碼不用更新工作區憑證。

- HP 的 `/etc/caddy/wisp.caddy` 來自 selfhost-servers 的 `config/wisp.caddy`。在原有的手機與 Basic 分流驗證之後、去除前綴之前，載入本目錄的 `wisp-entry.caddy`。子網域規則須先保存原始 Origin 到 `subdomain_origin`。手機驗證不產生 Basic 使用者識別。不要把早期的 `wisp-path.caddy` 或 `hp_phone_route.py` 套回正式站。
- 安裝 `browser_entry.py`、`entry.html`、`entry.js` 於 HP 的 `/opt/wisp-entry/`，兩個 `wisp-entry` systemd 單元放到 `/etc/systemd/system/`。只啟用 socket，由 systemd 在需要時啟動服務。它沒有 TCP 監聽埠。工作區密碼由可信來源經加密管理通道與 stdin 交給 HP 的 `systemd-creds encrypt --with-key=host --name=workspace`，密文放在 `/etc/credstore.encrypted/wisp-entry`，僅 root 可讀。工作區密碼輪替時須同步更新這份密文並重新載入登入服務。禁止把值放在參數、環境變數、前端或日誌。
- 登入頁使用同來源 POST，交換服務確認既有 SSH 連線的接收者是 `wisp-forward` 後才呼叫原生密碼登入，僅回傳完整且屬於同一工作區的四個安全 Cookie。服務異常不自動重送。原生授權、明確選擇手動登入、手機配對及桌面直連保留原流程。
- 工作區登出會撤銷原生登入並留下暫停自動登入的瀏覽器標記。重新進入須按「進入工作區」。HTTP Basic 可能仍由瀏覽器保存，這個按鈕只表示使用者要接續，不能用來驗證是同一個人。若要離開共用裝置，請關閉所有私密分頁。

使用 Hermes Python 執行 `python -IB -m unittest discover -s wisp/tests -p test_browser_entry.py`。部署前用隔離的網站帳號、相同 Caddy 規則及實際 SSH 轉送，檢查匿名拒絕、同源 POST、工作區身分、WebSocket 101、登出與撤銷。先備份正式 Wisp 路由，驗證完整 Caddy 設定再 reload。回復時先比對基線，還原該路由、驗證與 reload，再停用新 socket 與服務。

## 4090 與 HP 的既有內部掛載

內部掛載使用 `https://momonong.me/wisp/`。Hermes 的 `webapp.public_url` 和服務的 `WISP_PUBLIC_ORIGIN` 都使用 `https://momonong.me/wisp`。HP 核對子網域來源後才轉換成相容的 `https://momonong.me` Origin。Caddy 的站點帳密與 Hermes 的登入帳密分開，兩道驗證都通過後，Webapp 才能取得一次性 WebSocket 票券。

HP 的既有 Cloudflare Tunnel 連到 loopback 上的 Caddy。早期站點匯入 `wisp-path.caddy` 後，Caddy 會先驗證 Origin 與站點帳密，再移除 `/wisp` 路徑前綴與外層授權標頭，把請求送往 HP 的 `127.0.0.1:18767`。4090 上的 `wisp-hp-forward.service` 用專用金鑰把此埠轉送至 4090 的 `127.0.0.1:18766`。HP 的專用帳號使用 `nologin`，設定 `MaxSessions 0`、`AllowTcpForwarding remote`、`PermitListen 127.0.0.1:18767` 與 `GatewayPorts no`。金鑰、登入資料與 Caddy 密碼檔均在版本庫外維護。

更新 Caddy 前，先保存原設定的帶時間戳 `.bak`，再對完整候選設定執行 `caddy validate`。reload 後核對首頁、Notes 及 Wisp 的匿名拒絕、Origin 拒絕與授權 WebSocket 升級。驗證失敗時恢復該次備份、重新驗證並 reload。變更 SSH 限制前後以 `sshd -t` 和 `sshd -T -C` 檢查專用帳號的生效值。

## 案件輪詢

安裝同目錄的 `wisp-case-poll.service` 與 `wisp-case-poll.timer` 作為使用者單元，再啟用 timer。它在台北時間 10:00、16:00 喚起一次；主機錯過時段後，systemd 會補跑已到期案件。按卡上的「立即檢查」可隨時讀取同一信串。

已連接 Wisp Gmail OAuth 的 profile 直接使用 Gmail。Linux 使用者也可在私有的 `native-gateway.env` 設定 `WISP_CASE_CODEX_BIN` 為已登入且連接 Gmail 的 Codex 執行檔絕對路徑，讓缺少本機 OAuth 的 profile 使用該帳號查信。Wisp 利用 Codex app-server 的暫存連線核對帳號、指定信串及原寄件收據。讀取器只呼叫 `gmail.get_profile` 與 `gmail.read_email_thread`。授權失效或收據不符時，案件會記錄查信失敗並保留原草稿。送信仍使用原本的逐版確認流程。

## 案件裝置通知

沿用同一份 HTTPS Webapp 與 Wisp plugin。用 `wisp/build-pwa.py` 產生新目錄並核對候選 renderer，同時更新該 profile 的 Wisp 核心插件。PWA 請從 `https://wisp.momonong.me/` 開啟。iPadOS 16.4 以上請將 Wisp 加入主畫面，再用該圖示開啟。在標題列選擇「案件通知」或「案件待辦」，再點「開啟此裝置通知」。每台裝置各自設定，可在同一處關閉。

標準 in-process gateway 啟動後會執行通知投遞。使用 Hermes 內附的 `cryptography`，沿用 `WISP_PUBLIC_ORIGIN` 作為 VAPID 聯絡 URL，並允許 gateway 以 HTTPS 連至 Apple、Chrome 與 Firefox 的 Web Push 服務。若設定了 Hermes `plugins.isolation: host`，該模式的 dashboard 不執行插件 lifespan。採用本節流程前請核對候選 gateway 的插件執行模式。

裝置訂閱、VAPID 金鑰與投遞紀錄位於 profile 的 `plugin-data/wisp-core/case-push.sqlite3`，Unix 權限為 `0600`。升級時保留此檔，金鑰改變後各裝置須重新訂閱。推播只顯示「有案件等待你確認」，點通知開啟同一 Wisp，再由案件待辦進入原對話。網路錯誤或服務端限流不影響案件保存。尚未送達推播服務的待辦若已超過一天、被更新或已處理，Wisp 就會停止重試；推播服務回報訂閱失效會移除該裝置。

### 隔離瀏覽器驗收

在 repo 根目錄以已安裝的 Node.js、Python、Playwright、esbuild、React 和 React DOM 執行。若依賴已能直接解析，即可執行 `node wisp/tests/case-push-browser.mjs`。也可選用各套件所在的專案目錄及支援 PWA CDP 指令的 Chrome 執行檔。

測試案件使用 Wisp 核心的 Python 環境，需能匯入 FastAPI、httpx 和 cryptography。可透過 `WISP_TEST_CORE_PYTHON` 指向該環境的 Python。

```sh
WISP_PLAYWRIGHT_ROOT="$playwright_project" \
WISP_TEST_REACT_ROOT="$react_project" \
WISP_TEST_ESBUILD_ROOT="$esbuild_project" \
WISP_CHROME="$chrome_binary" \
node wisp/tests/case-push-browser.mjs
```

有 WebKitGTK 6.0、GTK 4 Broadway 與 PyGObject 時，可再以 Linux WebKit 檢查 manifest 和功能偵測。`WISP_TEST_WEBKIT_PYTHON` 可指定能匯入 PyGObject 的 Python。PWA 通用建置所用的 Python 可用 `WISP_TEST_PYTHON` 指定。

```sh
WISP_TEST_REACT_ROOT="$react_project" \
WISP_TEST_ESBUILD_ROOT="$esbuild_project" \
WISP_TEST_WEBKIT_PYTHON="$webkit_python" \
node wisp/tests/case-push-browser.mjs --webkit-manifest
```

腳本在暫存 profile 安裝 Chrome PWA。點擊啟用會經由正式訂閱 API 寫入隔離資料庫。測試案件進入 `ACTION_REQUIRED_USER` 後，Wisp 產生加密通知，模擬推播服務接收，獨立的 Node 接收端解密，再用 Chrome DevTools Protocol 把內容交給已安裝的 Service Worker。驗收也核對相同事件只顯示一則通知、跨程序重開後的投遞紀錄、裝置停用，以及 `/wisp/` 以外的頁面。Linux WebKit 核對 manifest、能力偵測和啟用前的介面。Apple 服務投遞與 iPad 主畫面安裝需在實體裝置驗收。[瀏覽器驗收紀錄](../tests/evidence/case-push-browser.ndjson)

## Android 裝置配對

正式 Android App 的預設位置使用 4090 核准的裝置金鑰登入 morris。一般瀏覽器使用上方網頁單次登入。手機的私鑰留在 Android Keystore。4090 只保存公鑰、裝置狀態及有期限的憑證摘要。

- 用 Wisp 的 Hermes Python 安裝本版 Wisp Core。以 4090 的 Wisp 使用者在私人目錄執行 `phone_pairing.py --database <絕對路徑> init`，讓 gateway 的 `WISP_PHONE_DATABASE` 及 `wisp-phone.service` 指向同一個資料庫。
- 在使用者的 `wisp/phone.env` 指定 `WISP_PHONE_DATABASE`、`WISP_PHONE_PYTHON` 與 `WISP_PHONE_ENTRYPOINT` 的絕對路徑。重新載入 gateway 並啟動本機驗證服務。以 `approve-ui` 開啟本機配對視窗，輸入自己手機上的代碼。可用 `list` 列出已核准的裝置，並以 `revoke <裝置識別碼>` 撤回該裝置後續存取。
- 經 HP 管理員授權後，`hp_phone_route.py apply` 從同資料夾讀取已固定摘要的 `wisp-path.caddy`，核對正式基線、備份、驗證並新增受限的本機連接埠 19874。接著在 4090 啟用 `wisp-phone-forward.service`。手機核准及撤銷只在 4090 提供。
- 驗收應包含外網匿名瀏覽器的 Basic challenge、手機第一次配對、再次指紋登入後的工作區及手機設定。需回復時先停用手機轉送，再由 HP 管理員從原部署目錄執行 `hp_phone_route.py rollback`。程式比對已部署檔案並以備份還原，重新驗證、載入 Caddy 和 sshd。
