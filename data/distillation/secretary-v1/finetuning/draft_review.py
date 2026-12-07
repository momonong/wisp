"""Prepare a fixed stratified sample for blind draft review, then reveal pair identities."""
import argparse
import hashlib
import json
import random
from collections import defaultdict, Counter
from pathlib import Path


def load(path):
    return [json.loads(s) for s in path.read_text().splitlines()]


def by_id(path):
    return {r["id"]:r for r in load(path)}


def choose(data):
    groups=defaultdict(list)
    for row in load(data/"eval.jsonl"):
        cohort="original" if len(groups[row["domain"]])<6 else "extension"
        groups[row["domain"]].append((cohort,row))
    chosen=[]
    for domain, values in sorted(groups.items()):
        for cohort in ("original","extension"):
            part=[r for c,r in values if c==cohort]
            if len(part)!=6: raise ValueError("Expected six cases per domain and cohort")
            chosen.append(min(part,key=lambda r: hashlib.sha256(("night:8412:"+r["id"]).encode()).digest()))
    return chosen


def extract(raw):
    text=raw.strip()
    if text.startswith("```") and text.endswith("```"):
        text=text.split("\n",1)[1].rsplit("```",1)[0].strip()
    try:
        value=json.loads(text)
        if isinstance(value,dict) and isinstance(value.get("draft"),str):
            return value["draft"]
    except ValueError:
        pass
    return raw


def prepare(data,before,after,work):
    chosen=choose(data)
    if after is None:
        print(json.dumps([r["id"] for r in chosen]))
        return
    work.mkdir(exist_ok=True,parents=True)
    models=[by_id(before),by_id(after)]
    slots=["A"]*5+["B"]*5
    random.Random(94365).shuffle(slots)
    packet=[]
    for r,after_slot in zip(chosen,slots,strict=True):
        draft=lambda idx:extract(models[idx][r["id"]]["raw"])
        packet.append({"id":r["id"],"domain":r["domain"],"conversation":r["messages"][1:],
                       "observations":r["observations"],"A":draft(after_slot=="A"),"B":draft(after_slot=="B")})
    (work/"packet.jsonl").write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in packet))
    (work/"mapping.json").write_text(json.dumps(dict(zip([r["id"] for r in chosen],slots)),indent=2)+"\n")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--data",required=True,type=Path)
    p.add_argument("--before",type=Path)
    p.add_argument("--after",type=Path)
    p.add_argument("--work",type=Path)
    options=p.parse_args()
    prepare(options.data,options.before,options.after,options.work)
