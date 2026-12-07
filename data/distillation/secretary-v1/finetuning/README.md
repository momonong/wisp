# 重跑本機秘書模型實驗

本次使用完整 `Qwen/Qwen3.5-4B` 快照 `851bf6e806efd8d0a36b00ddf55e13ccb7b8cd0a`、Python 3.11、CUDA 13.0 的 PyTorch 及 BF16。套件版本見 [requirements.txt](requirements.txt)。Triton 首次編譯需同版本 Python 標頭、系統 C 編譯器及可寫快取。請在排定的 GPU 時段運行。

在 repo 根目錄的 Bash 設定 `BASE_MODEL` 指向本機快照，`RUN` 指向空的實驗目錄。以下命令使用凍結的合成資料，不接入正式 profile。

```bash
D=data/distillation/secretary-v1
FT="$D/finetuning"
mkdir -p "$RUN"
export HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false
python -B "$D/filter_dataset.py" --source "$D/author" --out "$RUN/frozen"
cmp "$D/train.jsonl" "$RUN/frozen/train.jsonl"
cmp "$D/eval.jsonl" "$RUN/frozen/eval.jsonl"
python -B tools/eval_secretary_benchmark.py --eval "$D/eval.jsonl" --export-inputs "$RUN/blind.jsonl"
python -B "$FT/finetune.py" --base "$BASE_MODEL" --train "$D/train.jsonl" --work "$RUN/train" --effective-batch 8 --micro-batch 4 --gradient-checkpointing
```

每個 optimizer step 原子保存 adapter、optimizer、進度及資料指紋。以同一路徑和參數重啟可以接續。在另一個空目錄追加 `--smoke --exercise-retry` 可以測試反向傳播後遇 OOM 的復原。單筆與梯度檢查點仍不足時會保留最後一次成功的 checkpoint。整卡顯存每 10 秒取樣。

以下兩種題型均以相同輸入、基礎模型及解碼規格評測。完整任務沿用原始對話，精簡決策題在 system 訊息附加三欄 JSON 指令。兩組均使用貪婪解碼、batch 4、關閉 thinking。

```bash
for task in labels full; do
  limit=160
  if [ "$task" = full ]; then limit=1024; fi
  for side in base after; do
    adapter=()
    if [ "$side" = after ]; then adapter=(--adapter "$RUN/train/adapter"); fi
    target="$RUN/$side-$task"
    python -B "$FT/predict.py" --base "$BASE_MODEL" --blind "$RUN/blind.jsonl" --schema-dir "$D" --output "$target" --task "$task" --max-new "$limit" "${adapter[@]}"
    python -B tools/eval_secretary_benchmark.py --eval "$D/eval.jsonl" --predictions "$target/predictions.jsonl" --report "$target/score.json"
  done
  python -B "$FT/compare.py" --data "$D" --before "$RUN/base-$task/predictions.jsonl" --after "$RUN/after-$task/predictions.jsonl" --output "$RUN/paired-$task.json"
done
python -B "$FT/training_summary.py" --work "$RUN/train" --out "$RUN"
python -B "$FT/validate_artifacts.py" --train "$D/train.jsonl" --blind "$RUN/blind.jsonl" --evidence "$RUN" --adapter "$RUN/train/adapter" --output "$RUN/integrity.json"
```

每四題保存一次推理結果。重新啟動會核對既有參數、腳本雜湊與題目順序。評測器將格式錯誤列入棄答。完整草稿的三項標籤和文字品質分別檢閱。
