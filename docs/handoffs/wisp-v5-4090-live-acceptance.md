# Wisp v5 在 4090 的真實模型驗收紀錄

2026-11-28，原生 Ubuntu。此次依憑證停止條件結束線上驗收。兩張規劃中的卡均在建立及派工前停止，線上驗收待補。功能分支的永久獨立 checkout 與指定遠端提交 `dc5cdd308fe327669368ca8a36c1f9b4db8bef93` 一致。

| 案例 | 指定模型 | 真實請求／上限 | 結果 |
|---|---|---:|---|
| 範圍擴張、拒絕後保留與同 session 追修 | `gpt-6.2-sol` | 0／15 | 未建立任務或 OpenCode session |
| 兩階段暫停、混合驗收、追修與套回 | `gpt-6.2-astra` | 0／15 | 未建立任務或 OpenCode session |

**停止原因**為 `PROJECT_CREDENTIAL_UNAVAILABLE`。專用 profile 缺少模型憑證檔，程序亦無直接 API 憑證。Doppler 的專案與欄位名稱查詢成功。查核的 Broker／維運設定及本機專案註冊材料並未提供 Wisp 可使用的 cloud_only 專案憑證。Broker 的 OpenAI 欄位屬上游供應商。專案 SDK 的身分、信任資料與工具呼叫契約仍需配置。v5 的直接 OpenAI transport 只接受官方 Responses 端點。核對依據為 Broker 接入契約 `d03ee867c04bb7ed7039183db0b2ac4374ff5f91` 和本次分支的 provider 實作。

總請求 0／30，推論派送 0，供應商回應 0，連續推論失敗 0。此為派工前的憑證判定，沒有 Astra 模型權限拒絕回應可啟用降級。此次無真實模型測試輸出、重開收據、截圖或 session ID。先前合成案例的證據另見 [v5 離線交接](wisp-v5-phase2-3-ubuntu.md)。

**現場**有兩張已接受的舊卡及一張結果未知的舊卡。唯讀核對原專案狀態、未知卡內容指紋、專用憑證位置的 Git 忽略規則及現有 gateway 可用性。憑證閘門先於線上升級，現場 profile、模型、插件及 gateway 均保留原狀。插件安裝、前端比對與零真實請求 smoke 在 v6 隔離驗證中另行記錄。

日後可由管理端核發 Wisp 的專案憑證、可信 profile 與對應工具呼叫路由，或由持有人配置已指定供本應用直連的官方 OpenAI API key。確認傳輸協定與核准目的地後，從兩份乾淨專案副本重新開始驗收，在卡片的請求上限內記錄真正的 session、人工決定、跨程序收據與去敏畫面。
