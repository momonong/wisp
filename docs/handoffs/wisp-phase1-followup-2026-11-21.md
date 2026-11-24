# Wisp Phase 1 補驗 · 5090

本次在 Ubuntu WSL2 的同一個 Wisp gateway（`127.0.0.1:18769`）從 Windows 瀏覽器開啟兩份獨立的儲存按鈕範例。下列識別碼是收據的 SHA-256 短指紋。正式規格與第一階段還原點已提交於 `3b678845cb5abc6906d8ca8a0203adf7f81beee4`。[目標](../goals/wisp-goal-v4.md) · [第一次驗收](wisp-phase1-5090-2026-11-21.md)

## 兩輪追修

Round 1 明確要求保留既有提示，只修正前一筆儲存未完成時再次點擊會重送的問題。Round 2 才提供新的錯誤文案「儲存未完成，請按儲存重試」，並要求替它新增測試。兩輪均使用 `gpt-6.2-sol`、`high`。卡片 `7773b2fd265da5d7`、聊天 `86aff3392db03cb4`、OpenCode session `1b6af0d1f2d5ea0d` 一致。

| 實測 | Round 1 | Round 2 |
| --- | --- | --- |
| 改動檔案 | `save-button.mjs` | `save-button.mjs`、`save-button.test.mjs` |
| 候選指紋前 16 碼 | `3b0c719553a26581` | `854279defddc44f5` |
| 累計 Unified Diff 指紋 | `20e5d1507e62fbfc` | `b7e21d6e6613ce07` |
| 卡片測試 `node --test save-button.test.mjs` | 2 通過、0 失敗 | 3 通過、0 失敗 |
| OpenCode 累計請求 | 5 | 11，兩輪共用上限 18 |

直接在兩個版本的候選上測試，第一輪失敗時仍回報「儲存失敗」。第二輪失敗時顯示新文案，再按一次可成功，並保留原先「已儲存」與防重送行為。Round 2 驗收時，原始專案四個檔案的 SHA-256 都與開始時相同。該候選保留給 Phase 2 在另一台模擬裝置接手批准。

## 大型 Goal 與層級切換

在另一份範例的自然對話建立小型 Goal，從卡片點「切換協作層級」→「大型 Goal」，在同一張卡補齊目標對象、成品樣貌、技術架構、介面契約、分階段驗收、停止條件。三個草稿版本均無 OpenCode 請求、worker 與候選。定稿後，卡片 `d614024920dbe659` 的鎖定規格指紋為 `d94951c663f74b7a`。

首次批准遇到一個真實問題。OpenCode 同時讀到已鎖定規格與原提案中的「只更新同卡的大型 Goal 草稿」，結算一次請求後回覆等待定稿。當時卡片的兩個驗收項目均無執行證據。同卡以「繼續調整」確認依已定稿的同一份規格執行後，worker 只改了候選的 `save-button.mjs`。兩項鎖定測試各自顯示通過、退出碼 0，總計用了 6 次 OpenCode 請求。兩輪規格指紋與原生 session `2656d2ef346df7a7` 一致。[單按的實際輸出](assets/wisp-night-2026-11-21/full-single-save.png) · [連按的實際輸出](assets/wisp-night-2026-11-21/full-double-click.png)

修正位於 Wisp 的 OpenCode worker。正式 Goal 現在以批准交易凍結的規格、允許的檔案、命令、回饋與剩餘預算作為執行輸入。Quick Fix 仍傳送該卡的目標。官方 SDK 的回歸測試先重現初版把草稿句子送進執行請求的問題，修正後同一測試通過。5090 已在空閒時載入新 worker，逐檔校驗成功。核心 115 項、桌面 25 項、官方 SDK 1 項、實際 Git Bash `wisp smoke --offline` 全部通過。

## 模型切換

以獨立的 `HERMES_HOME/config.yaml` 分別設定 `model.provider: openai-api`、`model.default: gpt-6.2-sol` 或 `gpt-6.2-astra` 與 `agent.reasoning_effort: high`。已安裝的 Wisp resolver 兩次都選到對應模型。再用 5090 現有 Wisp transport 向 Astra 發出一筆合成工具呼叫，收到 HTTP 200、SSE `response.completed`，服務回報模型名 `gpt-6.2-astra`，工具 `wisp_check` 的參數為 `{"value":"ok"}`。本機既有模型設定保留 Sol。重現工具預設只查選型，加入 `--probe-astra` 才發出單次連線。[重現程式](../../wisp/tests/check_profile_models.py)
