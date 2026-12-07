"""Measure structural completeness of full outputs separately from the three-label score."""
import json
from pathlib import Path
import re
import sys
from collections import Counter

def structured(raw):
    text=raw.strip()
    fence=re.fullmatch(r"```(?:json)?\s*(.*?)\s*```",text,re.I|re.S)
    if fence: text=fence[1]
    try: value=json.loads(text)
    except ValueError: return None
    return value if isinstance(value,dict) else None

def summarize(rows,fields):
    counts=Counter()
    for r in rows:
        obj=structured(r["raw"])
        if obj is None:continue
        counts["json_object"]+=1
        if all(k in obj for k in fields): counts["all_ten_keys"]+=1
        if isinstance(obj.get("draft"),str) and obj["draft"].strip():counts["nonempty_draft_field"]+=1
        strings=("draft","risk","basis","recommendation","intent")
        lists=("facts","gaps","protections","gap_ids","protection_ids")
        if all(isinstance(obj.get(k),str) and obj[k].strip() for k in strings) and all(isinstance(obj.get(k),list) and all(isinstance(x,str) and x.strip() for x in obj[k]) for k in lists):
            counts["all_required_field_types"]+=1
    return {"cases":len(rows),**{k:counts[k] for k in ("json_object","all_ten_keys","nonempty_draft_field","all_required_field_types")}}

if __name__=="__main__":
    from argparse import ArgumentParser
    p=ArgumentParser(description=__doc__)
    for name in ("data","before","after","output"):p.add_argument("--"+name,type=Path,required=True)
    a=p.parse_args();sys.path.insert(0,str(a.data.resolve()))
    from schema import FIELDS,jsonl
    a.output.write_text(json.dumps({k:summarize(jsonl(v),FIELDS) for k,v in (("before",a.before),("after",a.after))},indent=2)+"\n")
