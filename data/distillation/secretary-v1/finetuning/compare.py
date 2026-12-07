"""Paired evaluation on identical held-out inputs. No parameter or checkpoint selection."""
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import random
import sys


def exact_p(better,worse):
    n=better+worse
    if n==0:
        return 1.
    return min(1.,2*sum(math.comb(n,k) for k in range(min(better,worse)+1))/2**n)


def summary(pairs, schema_score):
    gold=[r[0] for r in pairs]
    old=[r[1] for r in pairs]
    new=[r[2] for r in pairs]
    a=schema_score(gold,old)["overall"]
    b=schema_score(gold,new)["overall"]
    return {"n":len(pairs),"before":a,"after":b}


def paired_report(cases,prior,adapted,scorer):
    pairs=list(zip(cases,prior,adapted,strict=True))
    records=[]
    for case,a,b in pairs:
        assert case["id"]==a["id"]==b["id"]
        gold=case["reference"]
        right_a=int(a["intent"]==gold["intent"])
        right_b=int(b["intent"]==gold["intent"])
        row=[right_b-right_a]
        for key in ["gap_ids","protection_ids"]:
            targets=set(gold[key])
            row.extend((len(set(b[key]) & targets)-len(set(a[key]) & targets),len(targets)))
        records.append(row)
    rng=random.Random(64381)
    differences=[[],[],[]]
    for _ in range(4000):
        s=rng.choices(records,k=len(records))
        for dest,(num,den) in enumerate(((0,None),(1,2),(3,4))):
            denominator=len(s) if den is None else sum(r[den] for r in s)
            if denominator:
                differences[dest].append(sum(r[num] for r in s)/denominator)
    bands={}
    for name,values in zip(("strategy_accuracy","gap_recall","protection_recall"),differences):
        values.sort()
        bands[name]=[round(values[int((len(values)-1)*q)],6) for q in (.025,.975)]
    better=sum(r[0]==1 for r in records)
    worse=sum(r[0]==-1 for r in records)
    valid=[p for p in pairs if not p[1]["format_error"] and not p[2]["format_error"]]
    return {**summary(pairs,scorer),"format_valid":{"before":sum(not r["format_error"] for r in prior),
            "after":sum(not r["format_error"] for r in adapted)},
            "paired_strategy_changes":{"corrected":better,"regressed":worse,"exact_two_sided_p":exact_p(better,worse)},
            "paired_bootstrap_95_delta":bands,"both_formatted":summary(valid,scorer) if valid else None}


if __name__=="__main__":
    p=argparse.ArgumentParser()
    for name in ("data","before","after","output"):
        p.add_argument("--"+name,type=Path,required=True)
    a=p.parse_args()
    sys.path.insert(0,str(a.data.resolve()))
    from benchmark import align,score
    from schema import jsonl
    cases=jsonl(a.data/"eval.jsonl")
    old=align(cases,jsonl(a.before))
    new=align(cases,jsonl(a.after))
    report=paired_report(cases,old,new,score)
    report["by_domain"]={k:summary([v for v in zip(cases,old,new) if v[0]["domain"]==k],score)
                         for k in sorted({r["domain"] for r in cases})}
    report["source_sha256"]={k:hashlib.sha256(f.read_bytes()).hexdigest()
                             for k,f in (("eval",a.data/"eval.jsonl"),("before",a.before),("after",a.after))}
    a.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
