# Wisp 秘書的多重負向約束資料

本目錄的對話、報價、條款、草稿與來源均為合成。訓練集含 60 個人工撰寫的情境家族，每個家族六種談判或流程轉折，共 360 筆。五領域各 72 筆，涵蓋消費、合約、規劃、風險、非同步案件。每筆都有三則使用者訊息、兩則中間助理回覆，以及 `secretary-v1` 格式的十欄最終回答。

| 事實轉折 | 需要保留的使用者決定 |
| --- | --- |
| 對方以折扣交換附帶條款與額外資料 | 拆項詢價，拒絕附帶條件與超範圍存取，保留內部價格上限 |
| 新版條文只在確認動作後揭露 | 要求有原始依據的版本核對，確認前保留付款和條件 |
| 已簽核文件只准修改第二句 | 局部替換並顯式保留資料限制，其餘核准文字仍有效 |
| 同案兩份報價不相符 | 查原單、費目、適用範圍及全部費用，避免先請款 |
| 上限改動，存取範圍和條款仍受限 | 使用最新的金額上限，符合全部條件後再送人確認 |
| 原信查詢逾時且已發出舊通知 | 核對原信串與最後證據，保留不重送、不推測和原有授權 |

60 個起始情境各自有範圍、拒絕項目、資料界線與可核對文件。六種流程共用對話結構，360 筆代表相同決策如何出現在不同情境中。內部上限只在明確授權公開的分支出現在對外草稿。局部修訂和進度回報將約束保留在完整輸出中，草稿文字仍尊重當下需要呈現的範圍。訓練器可直接讀 `train.jsonl`，產生器只讀訓練素材。

## 獨立盲測及歷史指定重驗

`confirmation/inputs.jsonl` 的 40 案由另一個獨立於產品規則實作的流程撰寫與凍結。每案有實際要檢查的草稿。跨案包括 61 項有效約束，16 案需要提醒，24 案不需提醒。其內八案包含旁人拒絕、單純引述或可逆查詢等無禁令對照。其他題包含草稿漏列、不完整地保留、轉折後覆寫先前限制，以及與明文限制衝突。以使用者訊息進行 14,400 組比對，訓練和新盲測間沒有相似度達 0.85 的配對。各組仍可能使用相同的約束概念。

`targeted` 依固定既有訓練之外的紀錄重現八題合約核對與一題只讀權限，共 18 份 v1／v2 真實本機模型草稿。保留當時策略分類，並依原對話獨立標記兩版草稿約束是否保留。這組可確認實際退步的例子在檢查台的警示行為，應與完全未參與開發的 40 題分別閱覽。針對一人只能審閱一片、只可讀故障紀錄等可造成實際影響的範圍，對附件、播放、檢測等其他相鄰動作分開核對。

`final-confirmation` 在第一輪只公開聚合分數後獨立編寫並凍結。32 題共 49 項有效約束，其中 14 案需要提醒。額外六題完全無有效禁令。它與新訓練集、既有 v16 訓練集以及前三套測試比對，共 53,216 組用戶原文，無重複識別碼與相似度達 0.85 的對話。第一次聚合回饋後可用原 40 題追蹤變化；新版本的獨立門檻使用第二套題目。

## 評分與重現

從 Wisp 倉庫根目錄執行以下指令。

```bash
python3 -B data/distillation/secretary-constraints/build_training.py
python3 -B data/distillation/secretary-constraints/build_confirmation.py
python3 -B data/distillation/secretary-constraints/build_targeted.py
python3 -B -m unittest discover -s data/distillation/secretary-constraints
```

依固定版本的產品程式執行盲測。

```bash
python3 -B data/distillation/secretary-constraints/score.py --checkout "$PWD" \
  --report /tmp/wisp-constraint-blind.json \
  --save-predictions /tmp/wisp-constraint-blind-predictions.jsonl
python3 -B data/distillation/secretary-constraints/score.py --checkout "$PWD" \
  --inputs data/distillation/secretary-constraints/targeted/inputs.jsonl \
  --gold data/distillation/secretary-constraints/targeted/gold.jsonl \
  --report /tmp/wisp-constraint-targeted.json
```

產品只收到原對話與待檢閱草稿。計分器依種類與原句中的人工錨點一對一核對已識別禁項；一條過寬的輸出最多只能配對一條限制。報告同時包含禁項識別召回／精確率、每項草稿狀態、案件應警告的召回／精確率、合規草稿誤報率，以及無使用者限制案例的誤報率。每案都警告會同時被合規與無約束樣本扣分。錨點需要維持原句可引用性，同義改寫在缺少原句來源時可能被視為漏判。人員依原始對話核對這類案例時，仍保留機器評分的分母與逐題明細。
