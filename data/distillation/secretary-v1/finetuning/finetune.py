"""Local BF16 LoRA SFT with restartable optimizer boundaries and OOM recovery."""
import argparse
import gc
import hashlib
import json
import math
import os
import random
import subprocess
import threading
import time
from pathlib import Path

import torch
from torch.nn import functional as F
from torch.utils.checkpoint import checkpoint
from peft import PeftModel, LoraConfig, get_peft_model, get_peft_model_state_dict, set_peft_model_state_dict
from transformers import AutoTokenizer, Gemma4ForCausalLM, Qwen3_5ForCausalLM
from lora_data import training_example, pad, prefix_ids, blind_messages, DECISION_FIELDS

SEED = 73041
TARGETS = ["q_proj","v_proj","in_proj_qkv"]


def compact_example(tok, row):
    payload = json.loads(row["messages"][-1]["content"])
    prompt = prefix_ids(tok, blind_messages({"messages":row["messages"][:-1]}))
    answer = tok.encode(json.dumps({k:payload[k] for k in DECISION_FIELDS}, ensure_ascii=False,
                                   separators=(",",":")), add_special_tokens=False) + [tok.eos_token_id]
    return prompt+answer, [-100]*len(prompt)+answer


def write_json(path, info):
    temp=path.with_suffix(".pending")
    temp.write_text(json.dumps(info,indent=2,ensure_ascii=False)+"\n")
    temp.replace(path)


def gpu_monitor(file, done):
    with file.open("a",buffering=1) as out:
        while True:
            command=["nvidia-smi","--query-gpu=memory.used,memory.free,utilization.gpu,temperature.gpu","--format=csv,noheader,nounits"]
            proc=subprocess.run(command,capture_output=True,text=True,timeout=10)
            if proc.returncode==0:
                used,free,util,temp=map(int,proc.stdout.strip().split(","))
                out.write(json.dumps(dict(time=time.time(),used_mib=used,free_mib=free,utilization=util,temp_c=temp))+"\n")
            if done.wait(10):
                return


def get_model(base, training, *, gemma=False, initial=None):
    klass = Gemma4ForCausalLM if gemma else Qwen3_5ForCausalLM
    # The local Gemma checkpoint includes vision and audio towers. Map only the language weights.
    mapping = {r"^model\.language_model\.": "model."} if gemma else None
    model,info=klass.from_pretrained(base,local_files_only=True,dtype=torch.bfloat16,
                 attn_implementation="sdpa",output_loading_info=True,key_mapping=mapping)
    if info["missing_keys"] or info.get("mismatched_keys"):
        raise ValueError("Incomplete pretrained language weights")
    model=model.to("cuda")
    if initial is not None:
        cfg = json.loads((initial/"adapter_config.json").read_text())
        if cfg["revision"] != base.name or cfg["r"] != 16 or cfg["lora_alpha"] != 32:
            raise ValueError("Adapter and training base or LoRA configuration differ")
        model = PeftModel.from_pretrained(model,initial,local_files_only=True,is_trainable=training)
    elif training:
        targets = ["q_proj","v_proj"] if gemma else TARGETS
        model = get_peft_model(model,LoraConfig(r=16,lora_alpha=32,lora_dropout=0,
                         bias="none",target_modules=targets,task_type="CAUSAL_LM"))
    return model


def enable_checkpoint(model):
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant":False})
    model.enable_input_require_grads()


def micro_loss(model,batch,tok):
    ids,labels,mask=pad(batch,tok,"cuda")
    base=model.get_base_model()
    h=base.model(input_ids=ids,attention_mask=mask,use_cache=False).last_hidden_state
    active=labels[:,1:]!=-100
    x=h[:,:-1][active]
    y=labels[:,1:][active]
    def fragment(hidden,target):
        logits=base.lm_head(hidden)
        cap=getattr(base.config,"final_logit_softcapping",None)
        if cap is not None:
            logits=torch.tanh(logits/cap)*cap
        return F.cross_entropy(logits.float(),target,reduction="sum")
    total=sum(checkpoint(fragment,a,b,use_reentrant=False) for a,b in zip(x.split(64),y.split(64)))
    return total,len(y)


def run(args):
    out,base,train=args.work.resolve(),args.base.resolve(),args.train.resolve()
    out.mkdir(parents=True,exist_ok=True)
    if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported():
        raise RuntimeError("CUDA BF16 required")
    free,total=torch.cuda.mem_get_info()
    if free < 10*1024**3:
        raise RuntimeError(f"Shared GPU unavailable: {free//1048576} MiB free")
    torch.cuda.set_per_process_memory_fraction(min(0.86,(free-1024**3)/total))
    torch.manual_seed(SEED)
    tok=AutoTokenizer.from_pretrained(base,local_files_only=True)
    rows=[json.loads(x) for x in train.read_text().splitlines()]
    if len(set(r["id"] for r in rows))!=len(rows) or any(not r["id"].startswith("T-") for r in rows):
        raise ValueError("Expected unique, training-only examples")
    if args.smoke:
        rows=rows[:args.effective_batch]
    elif args.v2:
        if len(rows)<1000:
            raise ValueError("Expected at least 1000 unique examples for v2")
    elif not 400<=len(rows)<=600:
        raise ValueError("Expected 400–600 training examples")
    modes = ["full"] if args.smoke else (["full"]*4 if args.v2 else ["full","full","labels","full","full"])
    ds = {"full":[training_example(tok,r) for r in rows]}
    if "labels" in modes:
        ds["labels"]=[compact_example(tok,r) for r in rows]
    gemma = args.architecture == "gemma4"
    targets = ["q_proj","v_proj"] if gemma else TARGETS
    spec={"base_revision":base.name,"train_sha256":hashlib.sha256(train.read_bytes()).hexdigest(),
          "examples":len(rows),"modes":modes,"r":16,"alpha":32,"targets":targets,"seed":SEED,
          "learning_rate":args.lr,"effective_batch":args.effective_batch,"smoke":args.smoke,
          "max_tokens":max(len(x[0]) for d in ds.values() for x in d),"dtype":"bfloat16",
          "model_class":"Gemma4ForCausalLM" if gemma else "Qwen3_5ForCausalLM","mask":"final assistant only","truncation":False}
    if args.v2:
        spec["initial_adapter_sha256"] = hashlib.sha256((args.initial_adapter/"adapter_model.safetensors").read_bytes()).hexdigest() if args.initial_adapter else None
        spec["base_model_id"] = "google/gemma-4-E4B-it" if gemma else "Qwen/Qwen3.5-4B"
    if spec["max_tokens"]>4096:
        raise ValueError("Example exceeds configured context; no silent truncation")
    order=[]
    for epoch,mode in enumerate(modes):
        ids=list(range(len(rows)))
        random.Random(SEED+epoch).shuffle(ids)
        order.extend((epoch,mode,ids[i:i+args.effective_batch]) for i in range(0,len(ids),args.effective_batch))
    model=get_model(base,True,gemma=gemma,initial=args.initial_adapter)
    model.train()
    optimizer=torch.optim.AdamW([p for p in model.parameters() if p.requires_grad],lr=args.lr,weight_decay=0.01)
    state=out/"checkpoint.pt"
    def restore():
        info=torch.load(state,map_location="cpu",weights_only=True)
        if spec!=info["spec"]:
            raise ValueError("Checkpoint dataset, model, or hyperparameters differ")
        set_peft_model_state_dict(model,info["adapter"])
        optimizer.load_state_dict(info["optimizer"])
        return info["history"],info["micro"],info["gc"]
    history,micro,use_gc=(restore() if state.exists() else ([],args.micro_batch,args.gradient_checkpointing))
    if use_gc:
        enable_checkpoint(model)
    def save():
        temp=out/"checkpoint.pending"
        torch.save(dict(spec=spec,history=history,micro=micro,gc=use_gc,
                   adapter=get_peft_model_state_dict(model),optimizer=optimizer.state_dict()),temp)
        os.replace(temp,state)
    if not state.exists():
        save()
    write_json(out/"run.json",dict(**spec,trainable=sum(p.numel() for p in model.parameters() if p.requires_grad),
                                   gpu=torch.cuda.get_device_name(0)))
    injected_once=False
    while len(history)<len(order):
        step=len(history)
        epoch,mode,indices=order[step]
        group=[ds[mode][i] for i in indices]
        tokens=sum(sum(y!=-100 for y in labels) for _,labels in group)
        clipped=0
        optimizer.zero_grad(set_to_none=True)
        warmup=min(8,max(1,len(order)//10))
        fraction=(step+1)/warmup if step<warmup else 0.15+0.85*(1+math.cos(math.pi*(step-warmup)/max(1,len(order)-warmup)))/2
        for g in optimizer.param_groups:
            g["lr"]=args.lr*fraction
        failed=False
        tick=time.monotonic()
        try:
            losses=0.
            for i in range(0,len(group),micro):
                loss,_=micro_loss(model,group[i:i+micro],tok)
                (loss/tokens).backward()
                losses+=float(loss.detach())
                del loss
            if args.exercise_retry and not injected_once:
                injected_once=True
                raise torch.OutOfMemoryError("Synthetic recovery probe")
            clipped=float(torch.nn.utils.clip_grad_norm_(model.parameters(),1.,error_if_nonfinite=True))
            optimizer.step()
            torch.cuda.synchronize()
        except torch.OutOfMemoryError:
            failed=True
        if failed:
            if "loss" in locals():
                del loss
            optimizer.zero_grad(set_to_none=True)
            gc.collect()
            torch.cuda.empty_cache()
            history,_,_=restore()
            if micro==1 and use_gc:
                raise RuntimeError("OOM with microbatch one and gradient checkpointing; committed checkpoint preserved")
            micro=max(1,micro//2)
            if not use_gc:
                enable_checkpoint(model)
                use_gc=True
            save()
            with (out/"recovery.jsonl").open("a") as f:
                f.write(json.dumps(dict(retry_step=step,micro=micro,gradient_checkpointing=use_gc,synthetic=args.exercise_retry))+"\n")
            continue
        history.append(dict(step=step+1,epoch=epoch+1,mode=mode,examples=len(group),answer_tokens=tokens,
                       loss=losses/tokens,grad_norm=clipped,lr=optimizer.param_groups[0]["lr"],
                       peak_mib=torch.cuda.max_memory_allocated()//1048576,seconds=round(time.monotonic()-tick,2)))
        save()
        if step%5==0 or len(history)==len(order):
            print(json.dumps(history[-1]),flush=True)
    write_json(out/"loss.json",history)
    adapter=out/"adapter"
    model.save_pretrained(adapter,safe_serialization=True,save_embedding_layers=False)
    # Keep the adapter portable across hosts with different base-model directories.
    cfg=json.loads((adapter/"adapter_config.json").read_text())
    cfg.update(base_model_name_or_path="google/gemma-4-E4B-it" if gemma else "Qwen/Qwen3.5-4B",revision=base.name)
    write_json(adapter/"adapter_config.json",cfg)
    print("Completed",len(history),"steps,",sum(h["examples"] for h in history),"example visits.",flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    for key in ("base","train","work"):
        p.add_argument("--"+key,type=Path,required=True)
    p.add_argument("--effective-batch",type=int,default=8)
    p.add_argument("--micro-batch",type=int,default=2)
    p.add_argument("--lr",type=float,default=1.5e-4)
    p.add_argument("--v2",action="store_true",help="Train four epochs on full structured answers")
    p.add_argument("--architecture",choices=["qwen3_5","gemma4"],default="qwen3_5")
    p.add_argument("--initial-adapter",type=Path,help="Continue training the selected local adapter")
    p.add_argument("--gradient-checkpointing",action="store_true")
    p.add_argument("--smoke",action="store_true")
    p.add_argument("--exercise-retry",action="store_true",help="Simulate one OOM in an isolated smoke run")
    args=p.parse_args()
    if not args.v2 and (args.initial_adapter or args.architecture!="qwen3_5"):
        p.error("Non-default initialization requires --v2")
    if args.exercise_retry and not args.smoke:
        p.error("Synthetic OOM allowed only in smoke mode")
    if not 1<=args.micro_batch<=args.effective_batch:
        p.error("Invalid batch sizes")
    args.work.mkdir(parents=True,exist_ok=True)
    done=threading.Event()
    monitor=threading.Thread(target=gpu_monitor,args=(args.work/"gpu.jsonl",done),daemon=True)
    monitor.start()
    try:
        run(args)
    finally:
        done.set()
        monitor.join(12)
