# 儲存按鈕範例

`index.html` 會載入 `save-button.mjs`。勾選「模擬儲存失敗」可以檢查錯誤處理。所有資料留在這個瀏覽器工作階段。

在隔離副本執行 `node --test save-button.test.mjs`。起始版本的單次儲存測試通過，連按測試會觀察到兩次送出。調整行為時，在 `save-button.test.mjs` 保留既有測試並加入新的回歸案例。
