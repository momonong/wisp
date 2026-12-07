"""Offline integrity checks for the frozen split, matched decoders and adapter-only export."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import re

def sha(path):
    return hashlib.file_digest(path.open("rb"),"sha256").hexdigest()

def rows(path):
    return [json.loads(s) for s in path.read_text().splitlines()]

def inspect(train, blind, evidence, adapter):
    weights=adapter/"adapter_model.safetensors"
    cfg=json.loads((adapter/"adapter_config.json").read_text())
    assert cfg["base_model_name_or_path"]=="Qwen/Qwen3.5-4B" and cfg["r"]==16 and cfg["lora_alpha"]==32
    with weights.open("rb") as f:
        size=struct.unpack("<Q",f.read(8))[0]
        assert 0<size<1000000
        header=json.loads(f.read(size))
    tensors={k:v for k,v in header.items() if k!="__metadata__"}
    assert all(re.search(r"\.(?:q_proj|v_proj|in_proj_qkv)\.lora_[AB]\.weight$",name) for name in tensors)
    assert all(t["dtype"]=="F32" and len(t["shape"])==2 and 16 in t["shape"] for t in tensors.values())
    elements=sum(t["shape"][0]*t["shape"][1] for t in tensors.values())
    assert elements==5963776 and weights.stat().st_size==elements*4+8+size
    tagged=evidence/"base-labels/run.json"
    ids=[r["id"] for r in rows(blind)]
    assert len(ids)==len(set(ids))==60 and not set(ids)&{r["id"] for r in rows(train)}
    source=Path(__file__).parent
    facts={}
    for mode in ("labels","full"):
        base,adapted=[evidence/(p+"-"+mode) for p in ("base","after")]
        configs=[json.loads((r/"run.json").read_text()) for r in (base,adapted)]
        assert configs[0]["adapter"] is None and configs[1]["adapter"]==sha(weights)
        assert {k:v for k,v in configs[0].items() if k!="adapter"}=={k:v for k,v in configs[1].items() if k!="adapter"}
        for cfg_run,directory in zip(configs,(base,adapted),strict=True):
            assert cfg_run["blind_sha256"]==sha(blind) and cfg_run["decoder_sha256"]==sha(source/"predict.py")
            assert cfg_run["prompt_module_sha256"]==sha(source/"lora_data.py")
            assert [r["id"] for r in rows(directory/"predictions.jsonl")]==ids
        facts[mode]={"rows":len(ids),"same_prompts_decoding_and_base":True,"before_predictions_sha256":sha(base/"predictions.jsonl"),
                     "after_predictions_sha256":sha(adapted/"predictions.jsonl")}
    return {"weights":{"sha256":sha(weights),"bytes":weights.stat().st_size,"tensor_count":len(tensors),
                       "trainable_elements":elements,"dtype":"F32","only_LoRA_A_B":True},"paired":facts,
            "blind_sha256":sha(blind),"train_sha256":sha(train)}

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("train","blind","evidence","adapter","output"):
        p.add_argument("--"+name,required=True,type=Path)
    a=p.parse_args()
    report=inspect(a.train,a.blind,a.evidence,a.adapter)
    a.output.write_text(json.dumps(report,indent=2)+"\n")
