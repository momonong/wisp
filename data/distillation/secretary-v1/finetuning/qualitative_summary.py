from pathlib import Path
import json
from collections import Counter
import sys
from shutil import copyfile

q=Path(sys.argv[1]);out=Path(sys.argv[2]);out.mkdir(parents=True,exist_ok=True)
load=lambda p:[json.loads(s) for s in p.read_text().splitlines()]
mapping=json.loads((q/"mapping.json").read_text())
ids=[r["id"] for r in load(q/"packet.jsonl")]
assert len(set(ids))==len(ids)==10 and set(ids)==set(mapping)
reviewer_stats=[]
choices=[]
for i in (1,2):
    p=q/f"review-{i}.jsonl"
    review=load(p)
    assert [r["id"] for r in review]==ids and all(r["note"].strip() for r in review)
    count=Counter()
    votes=[]
    err=Counter()
    for row in review:
        slot=mapping[row["id"]]
        other="A" if slot=="B" else "B"
        assert row["preference"] in ("A","B","tie")
        winner="tie" if row["preference"]=="tie" else "after" if row["preference"]==slot else "before"
        for model,letter in (("before",other),("after",slot)):
            flag=row[letter+"_material_error"]
            assert type(flag) is bool
            err[model]+=flag
        count[winner]+=1
        votes.append(winner)
    reviewer_stats.append({"reviewer":i,"preferences":{k:count[k] for k in ("before","after","tie")},"material_errors":dict(err)})
    choices.append(votes)
    copyfile(p,out/p.name)
for name in ("mapping.json","packet.jsonl"):
    copyfile(q/name,out/name)
report={"size":10,"selection":"one original and one extended case per domain by fixed case ID hash; paired A/B order balanced by fixed seed",
    "rubric":"case grounding, constraints, authorization, meaningful omission or invented action, cost, time or guarantee",
    "reviewers":"two independent Codex readings; no labels, model mapping, scores or other reviewer supplied",
    "reviewer_stats":reviewer_stats,"preference_agreement":sum(a==b for a,b in zip(*choices))}
(out/"summary.json").write_text(json.dumps(report,indent=2)+"\n")
print(json.dumps(report["reviewer_stats"]),report["preference_agreement"])
