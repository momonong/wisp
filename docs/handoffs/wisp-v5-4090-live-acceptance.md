# Wisp 在 RTX 4090 的真實模型驗收

## 2026-11-29 · 原生 Ubuntu

4090 已就緒。執行 `wisp webapp` 即可開啟現行 profile。驗收結束時，gateway 僅監聽 `127.0.0.1:18766`，健康端點回應 HTTP 200。預設為 `openai-api / gpt-6.2-sol / high`。Sol 與 Astra 各有一張成功套回的隔離副本，兩者都經另一程序重開讀回 `APPLIED`。第一張 Sol 原卡保留了促成 worker 修正的失敗證據。[逐卡收據、測試結果與計時觀測](assets/wisp-v6-4090-live/receipts.json)

驗收用的全新瀏覽器第一次開啟時，Wisp Desktop 面板預設關閉。若看不到任務卡，在 Capabilities → Plugins → Wisp 開發流程開啟 Desktop，展開右側欄後選「Wisp 任務」。

| 實測卡 | 原生 OpenCode session | OpenAI 請求 | 跨程序結果 |
|---|---|---:|---|
| Sol 原卡 · Phase 1 | `ses_ddcd8371effeZl65CDOWZOItZT` | 10（4＋3＋3） | `REVIEW`。第二輪與追加追修均未修好路由 |
| Sol 重驗 · Phase 1 | `ses_ddcc399ebffeTmDGriKhQD60Se` | 8（4＋4） | `ACCEPTED / APPLIED`。規劃器 20/20、路由器 7/7 |
| Astra · Phase 2、3 | `ses_ddccc5069ffe2Fqp1SjlrGROmt` | 11（4＋3＋3 次推論及 1 次模型查詢） | `ACCEPTED / APPLIED`。規劃器 20/20，報告新版重新簽核 |

總用量 **29/60**，含 28 次已完成的 Responses 請求及 1 次 Astra 模型目錄查詢（HTTP 200）。三張卡皆使用 `high`，模型請求帳本無失敗或未結算項目。Sol 原卡在 10 次封存，Astra worker 上限 29 次並預留 1 次查詢，另開 Sol 卡上限 20 次。每張卡使用從 Calcifer `2ca3439` 取出的獨立八檔副本。

### Sol 的範圍批准與路由反例

兩張 Sol 卡的第一輪都只用「任務依賴自己卻回報一般循環」描述症狀。Wisp 找到 `src/task-plan.mjs` 與對應測試。第二輪補充同優先權應偏好 OpenCode，畫面列出新增的路由檔、測試及額度。兩張卡均先拒絕擴張，重開原卡，再重提批准。在首次待批、拒絕後、再次待批、批准前四個觀測點，候選與副本的檔案寫入事件及請求增量均為 0，第一輪 diff、檢查結果與原生 session 相同。[原卡拒絕後重開](assets/wisp-v6-4090-live/sol-original-reopened.png) · [重驗卡擴張範圍](assets/wisp-v6-4090-live/sol-scope.png)

原卡的 27 項既有測試全過，獨立行為檢查卻發現同優先權仍選到 `a-pi`。批准後發給模型的主要目標仍是首輪症狀，路由需求只出現在回饋欄。第二輪與後續一輪都留在規劃器範圍，原卡保留待驗收。經使用者授權，`1037356` 改為將當前批准版本的追修列入本輪主指令。離線測試直接比對送入 Responses 的兩輪目標，修正前失敗，修正後通過。

新卡的兩輪沿用同一 native session。重開套回後的副本，直接自我依賴得到 `SELF_DEPENDENCY`，同優先權的 `z-opencode` 優先於 `a-pi`。調整優先權後仍按優先權選擇。兩個反例在原副本均失敗，在新候選與套回後均通過，兩組測試各再跑一次仍為 20/20 與 7/7。套回收據為 `d186e5e2c81f4b07aae463405f356fa1`。[套回畫面](assets/wisp-v6-4090-live/sol-applied.png)

### Astra 的暫停、退回與重簽

台北時間 **01:29:15.055** 在第一階段檢查點按下「暫停保留」。01:29:30 首次觀測、01:29:52 重開 gateway 後觀測、01:39:44 第二度重開後觀測，三次都是同一檢查點 `e7340e6bbcc449ab803b673d3ceec7dd`。有效執行時間固定 **10.916968 秒**，請求固定 4 次。第二階段尚未啟動，候選與來源都尚無報告。自按下暫停到最後一次觀測共 **628.962 秒**，兩端獨立程序的單調時鐘相隔 613.646 秒。完成此觀測後才按「確認並進入下一階段」。[暫停檢查點與測試](assets/wisp-v6-4090-live/astra-checkpoint.png)

在卡片開啟第一版 `reports/planner-guide.md`，其修正範例需要手動改一行再跑。操作「需要調整」要求同一段指令依序示範失敗與修復。Astra 沿用原 session 產出新版。再次開啟後，將其中的 JavaScript 原樣交給隔離的 Node 執行，逐行得到 `SELF_DEPENDENCY` 與「驗證通過」，與文件相符。規劃器 20 項測試通過，接著按「符合預期」、批准套用並確認套回。兩次檢視操作均由本輪受委託的驗收者在實際 GUI 執行。[報告預覽](assets/wisp-v6-4090-live/astra-guide.png) · [退回意見](assets/wisp-v6-4090-live/astra-feedback.png) · [新版簽核](assets/wisp-v6-4090-live/astra-signed.png)

第一版報告 SHA-256 為 `06ab11ade0cc1a0972daef259e48e9f828efe05dfae06cab15fc073e1844a52b`，簽核與套回版本為 `12ad6ae213e1eac23e9ad97d3228c74f96cb1d05985f9e8da95b50f89de16735`。最終 gateway 重開後，由另一程序讀取資料庫與實際檔案，確認收據 `29558a2597304c30bba0baed0d98e15a` 為 `APPLIED`，報告指紋、兩行輸出與測試結果相符。

### 原生升級、遷移乾跑與回歸

- 規格附件原名 `wisp_4090_openai_api.md`，原樣存為指定檔名。8889 位元組，SHA-256 `d81406476cfafbeafc565b82cc22d688bf9e4e8548838f0920833c6a5ca55c4f`。自 `3893bc4` 提交為 `4b32513` 後已非強制推送並核對遠端同 SHA。[原始規格](../goals/wisp-goal-v6-4090-live.md)
- 原生安裝版為 Wisp 0.1.4、Hermes 0.23.3、Bun 1.4.4、OpenCode SDK 2.1.4。Doppler 授權的共用憑證寫入專用 profile 的 `.env`，權限 `0600`，已核對 Git 忽略。每次停止 gateway 前均核對零活動任務。安裝版前端 `plugin.js`、worker 與檢查點模組逐位元組符合 checkout。最終 doctor 六項皆為 `ok`，涵蓋引擎、監聽、前端、執行環境、憑證權限與資料庫。
- 第一次 `wisp migrate-profile --dry-run` 回傳 1。Hermes 產生的虛擬環境指向 profile 外的 Python，pnpm 也留下外部 checkout 的快取索引。經使用者授權，`044b248` 將已知的受管 Python 綁回 profile 內同一建置，改寫遷移副本中的環境路徑，並讓 pnpm 重建可辨識的索引。未識別的外部連結與不安全的直譯器位置仍受檢查。17 項遷移測試通過。同一原生 profile 第二次乾跑回傳 **0**。來源目錄識別與啟動器設定位元組一致，目的地未建立。
- 最終程式提交 `044b248` 的斷網回歸為 **375 通過、0 失敗**，其中 Python core 245、Desktop／SDK／CLI 56、啟動器 74。另有 28 項 PowerShell 案例因原生環境缺少對應執行器而跳過。系統安裝版 `wisp smoke --offline` 得到 4 個合成回應、0 次真實請求，候選檢查成功，另一程序讀回 `APPLIED`。
- 收尾時原 Calcifer 的 HEAD、索引、工作樹差異與未追蹤檔內容指紋符合基線。兩張舊 `ACCEPTED` 與一張舊 `TERMINATION_UNKNOWN` 的收據、事件與筆記均符合基線。全分支 Git 歷史、索引與新截圖均經檢查，12 個既有合成測試命中已逐項歸類，未發現真實憑證。共用 key 的精確比對也涵蓋本輪變動的 profile 檔，排除授權儲存的 `.env`。

## 2026-11-28 · 前次憑證檢查紀錄

2026-11-28，原生 Ubuntu。此次依憑證停止條件結束線上驗收。兩張規劃中的卡均在建立及派工前停止，線上驗收待補。功能分支的永久獨立 checkout 與指定遠端提交 `dc5cdd308fe327669368ca8a36c1f9b4db8bef93` 一致。

| 案例 | 指定模型 | 真實請求／上限 | 結果 |
|---|---|---:|---|
| 範圍擴張、拒絕後保留與同 session 追修 | `gpt-6.2-sol` | 0／15 | 未建立任務或 OpenCode session |
| 兩階段暫停、混合驗收、追修與套回 | `gpt-6.2-astra` | 0／15 | 未建立任務或 OpenCode session |

**停止原因**為 `PROJECT_CREDENTIAL_UNAVAILABLE`。專用 profile 缺少模型憑證檔，程序亦無直接 API 憑證。Doppler 的專案與欄位名稱查詢成功。查核的 Broker／維運設定及本機專案註冊材料並未提供 Wisp 可使用的 cloud_only 專案憑證。Broker 的 OpenAI 欄位屬上游供應商。專案 SDK 的身分、信任資料與工具呼叫契約仍需配置。v5 的直接 OpenAI transport 只接受官方 Responses 端點。核對依據為 Broker 接入契約 `d03ee867c04bb7ed7039183db0b2ac4374ff5f91` 和本次分支的 provider 實作。

總請求 0／30，推論派送 0，供應商回應 0，連續推論失敗 0。此為派工前的憑證判定，沒有 Astra 模型權限拒絕回應可啟用降級。此次無真實模型測試輸出、重開收據、截圖或 session ID。先前合成案例的證據另見 [v5 離線交接](wisp-v5-phase2-3-ubuntu.md)。

**現場**有兩張已接受的舊卡及一張結果未知的舊卡。唯讀核對原專案狀態、未知卡內容指紋、專用憑證位置的 Git 忽略規則及現有 gateway 可用性。憑證閘門先於線上升級，現場 profile、模型、插件及 gateway 均保留原狀。插件安裝、前端比對與零真實請求 smoke 在 v6 隔離驗證中另行記錄。

日後可由管理端核發 Wisp 的專案憑證、可信 profile 與對應工具呼叫路由，或由持有人配置已指定供本應用直連的官方 OpenAI API key。確認傳輸協定與核准目的地後，從兩份乾淨專案副本重新開始驗收，在卡片的請求上限內記錄真正的 session、人工決定、跨程序收據與去敏畫面。
