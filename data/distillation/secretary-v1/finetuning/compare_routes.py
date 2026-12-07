"""Case counts and recall per reference strategy, with direct before/after routes."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys


def routes(cases,before,after):
    rows=[]
    for case,a,b in zip(cases,before,after,strict=True):
        if not case["id"]==a["id"]==b["id"]:
            raise ValueError("Expected aligned case IDs")
        rows.append((case["id"],case["reference"]["intent"],a["intent"],b["intent"]))
    result={}
    for gold in sorted({r[1] for r in rows}):
        part=[r for r in rows if r[1]==gold]
        result[gold]={"n":len(part),"before_correct":sum(a==g for _,g,a,b in part),
                      "after_correct":sum(b==g for _,g,a,b in part),
                      "before_routes":dict(Counter(r[2] for r in part)),"after_routes":dict(Counter(r[3] for r in part))}
    return result


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("data","before","after","output"):
        p.add_argument("--"+name,required=True,type=Path)
    opts=p.parse_args()
    sys.path.insert(0,str(opts.data.resolve()))
    from schema import jsonl
    from benchmark import align
    cases=jsonl(opts.data/"eval.jsonl")
    report=routes(cases,align(cases,jsonl(opts.before)),align(cases,jsonl(opts.after)))
    opts.output.write_text(json.dumps(report,indent=2)+"\n")
