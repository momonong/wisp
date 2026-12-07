"""Decode blind secretary decisions on the same base, optionally with a local PEFT adapter."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import time

import torch
from peft import PeftModel
from transformers import AutoTokenizer
from lora_data import blind_messages,prefix_ids
from finetune import get_model,write_json

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def interpret(text, schema):
    s=text.strip()
    if s.startswith("```"):
        match=re.fullmatch(r"```(?:json)?\s*(.*?)\s*```",s,re.S|re.I)
        if match:s=match[1]
    try:
        obj=json.loads(s)
        required={"intent","gap_ids","protection_ids"}
        if not isinstance(obj,dict) or not required.issubset(obj):
            raise ValueError("missing_fields")
        if obj["intent"] not in schema.INTENTS:
            raise ValueError("unknown_intent")
        for field,known in (("gap_ids",schema.GAPS),("protection_ids",schema.PROTECTIONS)):
            tags=obj[field]
            if not isinstance(tags,list) or any(not isinstance(t,str) or t not in known for t in tags) or len(tags)!=len(set(tags)):
                raise ValueError("invalid_labels")
        return {k:obj[k] for k in ("intent","gap_ids","protection_ids")},None
    except (ValueError,TypeError) as err:
        return {"intent":"abstain","gap_ids":[],"protection_ids":[]},type(err).__name__


@torch.inference_mode()
def run(args):
    sys.path.insert(0,str(args.schema_dir.resolve()))
    import schema
    rows=[json.loads(s) for s in args.blind.read_text().splitlines()]
    if any(set(row)!={"id","messages","observations"} or row["messages"][-1]["role"]!="user" for row in rows):
        raise ValueError("Expected blind inputs without gold labels")
    meta={"model":args.base.name,"adapter":sha(args.adapter/"adapter_model.safetensors") if args.adapter else None,
          "blind_sha256":sha(args.blind),"temperature":"greedy","max_new_tokens":args.max_new,
          "batch_size":args.batch_size,"task":args.task,"thinking":False,"dtype":"bfloat16","prompt_module_sha256":sha(Path(__file__).with_name("lora_data.py")),
          "decoder_sha256":sha(Path(__file__))}
    args.output.mkdir(parents=True,exist_ok=True)
    desc=args.output/"run.json"
    if desc.exists() and json.loads(desc.read_text())!=meta:
        raise RuntimeError("Refusing to mix two evaluations")
    write_json(desc,meta)
    journal=args.output/"batches"
    journal.mkdir(exist_ok=True)
    previous=[]
    for f in sorted(journal.glob("*.json")):
        previous.extend(json.loads(f.read_text()))
    if [p["id"] for p in previous]!=[r["id"] for r in rows[:len(previous)]]:
        raise ValueError("Incomplete journal prefix")
    if torch.cuda.mem_get_info()[0]<10*1024**3:
        raise RuntimeError("Shared GPU unavailable")
    torch.manual_seed(73041)
    model=get_model(args.base,False)
    if args.adapter:
        model=PeftModel.from_pretrained(model,args.adapter,is_trainable=False,local_files_only=True)
    model.eval()
    tok=AutoTokenizer.from_pretrained(args.base,local_files_only=True,padding_side="left")
    for start in range(len(previous),len(rows),args.batch_size):
        group=rows[start:start+args.batch_size]
        seq=[prefix_ids(tok,blind_messages(r) if args.task=="labels" else r["messages"]) for r in group]
        inputs=tok.pad({"input_ids":seq},padding=True,return_tensors="pt").to("cuda")
        tick=time.monotonic()
        outputs=model.generate(**inputs,max_new_tokens=args.max_new,do_sample=False,use_cache=True,
                               pad_token_id=tok.pad_token_id)
        answers=outputs[:,inputs.input_ids.shape[1]:]
        entries=[]
        for row,answer in zip(group,answers,strict=True):
            raw=tok.decode(answer,skip_special_tokens=True)
            parsed,error=interpret(raw,schema)
            entries.append(dict(id=row["id"],**parsed,format_error=error,raw=raw))
        write_json(journal/f"{start:04d}.json",entries)
        previous.extend(entries)
        print("Decoded",len(previous),"/",len(rows),"elapsed_batch_s",round(time.monotonic()-tick,1),flush=True)
    out=args.output/"predictions.jsonl"
    out.write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in previous))
    print("Valid decisions",sum(r["format_error"] is None for r in previous),"/",len(previous),flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    for name in ("base","blind","schema-dir","output"):
        p.add_argument("--"+name,type=Path,required=True)
    p.add_argument("--adapter",type=Path)
    p.add_argument("--task",choices=["labels","full"],default="labels")
    p.add_argument("--batch-size",type=int,default=4)
    p.add_argument("--max-new",type=int,default=160)
    run(p.parse_args())
