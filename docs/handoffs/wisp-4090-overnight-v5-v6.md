# Wisp 4090 原生 Ubuntu 夜間交接

2026-11-28，台北時間。v6 已在 4090 的隔離副本驗證從安裝、profile 遷移到原生 Webapp 的流程。v5 的兩張真實模型卡延期，Sol 與 Astra 均為 0/15 次，合計 0/30 次。正式 gateway、既有任務與 HP 路由仍維持原狀。

## 本機版本

| 里程碑 | 本機提交 |
|---|---|
| v5 離線驗收與已備份的程式基準 | `dc5cdd308fe327669368ca8a36c1f9b4db8bef93` |
| v5 真實驗收的憑證判定 | `81bb11e80230d399914c0bb7c773a4fe10a4a739` |
| v6 遷移、備份與中斷恢復 | `1afadfe64d93d82b125da38b9d40020feed8bf19` |
| v6 安裝版 CLI、插件同步與 doctor | `34d80e956d223e61f48e6f349484d5c041a6a63d` |
| v6 原生前景服務、反代與存取驗證 | `cb0d5ba23d08189a7136a50e8e05b2853984f59c` |
| 回歸測試等待 worker 觀察執行緒結束，從真實 SQLite 讀回已審查狀態 | `6c62554a051ab8d43431f59ddb7b1e18d8632304` |
| v6 舊卡收據遷移相容與最終受測程式 | `a5f43601abc2e56e4bd5395065c66666ee7d5fc9` |

本輪交付分支為 `feat/wisp-v6-4090-host`。永久 checkout 位於 4090 的 `~/projects/wisp-v5-core-durability`。此交接提交只含文件與去敏證據。

## v5 真實模型

本機 Doppler 登入可見 5 個專案、24 份設定。逐份查詢欄位名稱均成功。永久 checkout、原專案、v5 工作樹與專用 profile 的可見專案集合相同。依專案說明、設定名稱與欄位名稱，未找到歸屬 Wisp、Calcifer 或 Hermes 的直接 OpenAI key。Broker 的上游供應商欄位有獨立用途。原 profile 的專用 `.env` 尚未建立。若該 key 使用別名，可依 Doppler 的專案、config 與欄位名稱定位。[v5 憑證與停止紀錄](wisp-v5-4090-live-acceptance.md)

兩張卡均在建立前停止，沒有線上 session、請求重試或實測截圖。待憑證就緒，在兩份可丟棄的專案副本分別執行 Sol 的拒絕／批准追修，以及 Astra 的兩階段等待、交付物調整與簽核。每卡至多 15 次，保留同 session、請求帳本及跨程序收據。[v5 離線驗收基準](wisp-v5-phase2-3-ubuntu.md)

## v6 隔離驗收

| 項目 | 實際觀察 |
|---|---|
| 遷移 | `--dry-run` 後來源與設定一致。遷移後原 profile 與原設定在時間戳 `0700` 備份內，新 `.env` 為 `0600`。已提交且尚在 WAL 的列能由新程序讀回。活躍寫入者使遷移停止。切換前後程序退出、設定取代失敗、併發重跑與唯讀插件目錄都有回歸驗證。預設目的地為 `~/.local/share/wisp/profile`。 |
| 舊卡的套回收據 | 一張沿用絕對備份路徑的舊格式測試卡，在兩次遷移後由另一程序從 `APPLIED` 撤回。搬遷前後，原收據、備份 manifest 與 SQLite 資料庫各自逐位元組一致。撤回只讀目前 profile 下經任務 ID、路徑對應與摘要核對的備份。原路徑的誘餌檔保持完整，竄改備份與符號連結均被拒絕。 |
| 安裝與 doctor | 由此 checkout 安裝到私有 HOME，從 checkout 以外的位置執行已安裝的 `wisp`。後端、Webapp 的 `plugin.js` 逐位元相等，並核對 Hermes marker。doctor 核對 gateway 實際擁有的監聽 socket、Hermes 版本、Bun 1.4.4、OpenCode SDK 2.1.4、檔案所有者與權限及 SQLite 完整性。檢查有 WAL 的副本時，來源不會新增 `-shm`。 |
| 原生 Webapp | PID 與網路命名空間均獨立，網路只有 loopback。Hermes 0.23.3 載入已安裝的 Webapp。健康端點回 200，匿名任務 API 回 401，錯 Host 回 400。合成帳號登入後讀回遷移前的任務，API 回 200。gateway 運行時 doctor 6/6，停止後正確回報未監聽。 |
| systemd 與反代 | `systemd-analyze --user verify` 成功。前景程序接管後仍持有 profile 鎖。真實 Caddy 以隔離的測試上游驗證轉送。匿名存取網頁、資源、API、回呼與 WebSocket 均須驗證身分。合法 HTTP 回 200、WebSocket 回 101 並收到 frame。錯誤來源回 403。外來代理與身分標頭在上游前清除，另一個 hostname 的公開首頁仍回 200。 |
| 安裝版離線 smoke | 4 次合成回應，0 次真實模型請求。候選與套回後命令均以 0 結束，另一個程序從 SQLite 讀回 `APPLIED`。 |

| Ubuntu 測試組 | v5 基準通過 | 最終 v6 通過 | 失敗 | 平台跳過 |
|---|---:|---:|---:|---:|
| 核心 Python | 230 | 245 | 0 | 0 |
| Desktop、官方 SDK、CLI | 56 | 56 | 0 | 0 |
| 啟動器、遷移、doctor、systemd／Caddy | 33 | 72 | 0 | 28 |
| 合計 | **319** | **373** | **0** | **28** |

28 項依賴 Windows 或可攜 PowerShell。測試用的 HOME、profile、SQLite、插件、listener 與憑證檔均在隔離副本。基準測試曾有一個 worker 計時觀察執行緒因測試替身缺少資料庫讀取方法而報錯。本輪改用 SQLite 並等待它結束，最終核心測試輸出的背景執行緒例外與 traceback 都是 0。[回歸與已安裝 CLI 收據](assets/wisp-4090-overnight-v6/regression.json) · [原生 Webapp 與 doctor 收據](assets/wisp-4090-overnight-v6/native-stack.json)

兩張截圖取自同一場隔離驗收。登入頁直接取自原生 Hermes Webapp，帳密欄位留白。doctor 圖為瀏覽器呈現的去敏收據。正式現場比對與 Caddy 測試逐項結果另附 JSON。[Webapp 登入頁](assets/wisp-4090-overnight-v6/webapp-login.png) · [doctor 六項檢查](assets/wisp-4090-overnight-v6/native-doctor.png) · [現場保護與反代測試](assets/wisp-4090-overnight-v6/verification.json)

## 重跑離線驗證

從隔離的 checkout 執行前三行，使用私有 HOME、只啟用 loopback 的網路與 PID 命名空間，以及已備妥的 Hermes venv、固定版本的 Node 依賴、Bun 與 OpenCode SDK。`HERMES_VENV` 指向該 venv。最後一行從 checkout 外執行，PATH 指向安裝到該隔離環境的 Wisp，以驗證日常使用的命令。

```bash
WISP_OFFLINE_INTEGRATION=1 "$HERMES_VENV/bin/python" -B -m unittest discover -s wisp/tests -p 'test_*.py' -v
node --experimental-vm-modules --test --experimental-test-isolation=none --test-concurrency=1 wisp/tests/desktop.test.mjs wisp/tests/opencode.test.mjs test/live-cli.test.mjs
python3 -B -m unittest discover -s wisp -v
wisp smoke --offline
```

## 正式現場與上線步驟

1. 正式 checkout 的 Git 狀態與差異指紋，以及舊 `TERMINATION_UNKNOWN` 任務本文的指紋，均與開工前相同。現行 gateway 維持既有 PID 並只監聽 `127.0.0.1:18766`。既有兩張已接受卡與一張結果未知卡仍在。先前一項負例曾短暫在主機隨機通配埠建立測試 socket，未提供應用內容，程序已結束。後續 socket 測試使用獨立網路命名空間。
2. 獲准進入維護時段後，核對活動工作，保留結果未知的任務與請求收據。使用永久 checkout 執行 `python3 -B wisp/install.py --from-checkout` 更新本機受管命令，正常關閉要搬遷的 gateway，再依序執行 `wisp migrate-profile --dry-run` 與 `wisp migrate-profile`。記錄備份位置。
3. 以新設定指向的 profile 執行 `python3 -B wisp/install-core.py --hermes-home "$HERMES_HOME"`。先核對變數為新 profile 的絕對路徑。確認 `wisp smoke --offline`，準備僅監聽 loopback 的 Webapp、精確 origin 與 Hermes 自身登入，再用 `wisp webapp` 及 `wisp doctor --json` 核對。手動檢查後正常關閉該 gateway，再讓 systemd 管理同一個埠。
4. 獨立子網域 `wisp.momonong.me` 是反代範例。前次授權的 HP 唯讀 route-status 通過，主檔及共用 include 的摘要與所查 Git 版本不同。正式切換需用當時現場備份逐項比對，只加入 Wisp 路由，核對加密轉送、Caddy Basic Auth 與 Hermes 登入。依清單驗證外部 HTTPS、匿名拒絕、已授權 WebSocket 及首頁，再決定保留或回復。[部署模板、上線與回復清單](../../wisp/deploy/README.md)

本輪未啟用主機上的 systemd 單元，也未進行正式 profile 遷移、HP 服務修改、DNS／Tunnel 切換或遠端 Git 更新。正式 OAuth 與外部瀏覽器仍待上線驗收。

## 去敏檢查

掃描從 v5 基準 dc5cdd3 起的各版本、提交訊息、最終完整版本樹與 Git 索引，涵蓋憑證格式、認證雜湊、私密連線、敏感檔案與 PNG 內嵌資料。兩張新增截圖另經目視核對。本輪新增內容未發現敏感資訊。基準中的合成測試資料與舊截圖已與新增內容分開計數。
