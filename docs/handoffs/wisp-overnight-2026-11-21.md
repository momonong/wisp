# Wisp 夜間交接 · 5090 · 2026-11-21

本次工作在 `feat/wisp-phase1-collaboration`，後端是 5090 的 Ubuntu WSL2 Wisp profile，監聽 `127.0.0.1:18769`。驗收使用專用儲存按鈕範例。既有 Windows profile 使用另一個埠。[本輪規格](../goals/wisp-goal-v4.md)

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

私連腳本在開啟 Serve 前逐一核對 loopback 綁定、Hermes 登入閘門、精確的 HTTPS origin、匿名 API 拒絕結果，以及這台裝置的 tailnet 路由。5090 本機模式的拒絕路徑已實測。Windows 安裝了 Tailscale CLI，本次其 daemon 未提供可用狀態；WSL 的 Nous Web Access 帳號也尚未登入。實體 iPad 的主畫面、兩端帳號登入及私網 HTTPS 需在裝置上確認。[iPad 三分鐘步驟與首次設定](wisp-ipad-private-access.md)
