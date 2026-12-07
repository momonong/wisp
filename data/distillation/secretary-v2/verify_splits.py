"""Check input separation, reference-free model inputs and lexical overlap across the frozen sets."""
import argparse
from collections import Counter
from difflib import SequenceMatcher
from hashlib import sha256
import json
from pathlib import Path
import sys

V2 = Path(__file__).resolve().parent
V1 = V2.parent / "secretary-v1"
sys.path.insert(0, str(V1))
from filter_dataset import compact
from schema import jsonl

def signature(row):
    return compact("\n".join(message["content"] for message in row["messages"] if message["role"] == "user"))

def main(output):
    paths = [V2/"train.jsonl", V1/"eval.jsonl", V2/"eval-confirmation.jsonl"]
    training, selection, confirmation = map(jsonl, paths)
    sets = [training,selection,confirmation]
    signatures = [[signature(row) for row in rows] for rows in sets]
    ids = [{r["id"].split("-",1)[1] for r in rows} for rows in sets]
    titles = [{r["title"] for r in rows} for rows in sets]
    checks=[]
    for first,second in ((0,1),(0,2),(1,2)):
        a,b=signatures[first],signatures[second]
        close=0
        for needle in b:
            matcher=SequenceMatcher(None,"",needle,autojunk=False)
            for other in a:
                matcher.set_seq1(other)
                if matcher.quick_ratio()>=.85 and matcher.ratio()>=.85:
                    close+=1
        checks.append({"first":paths[first].name,"second":paths[second].name,
                       "equal_ids":len(ids[first]&ids[second]),"equal_titles":len(titles[first]&titles[second]),
                       "equal_user_messages":len(set(a)&set(b)),"similar_pairs_at_0.85":close,"compared":len(a)*len(b)})
    passed=all(all(row[key]==0 for key in ("equal_ids","equal_titles","equal_user_messages","similar_pairs_at_0.85")) for row in checks)
    result={"counts":[len(rows) for rows in sets],"sha256":{path.name:sha256(path.read_bytes()).hexdigest() for path in paths},
            "confirmation_domains":dict(Counter(r["domain"] for r in confirmation)),"overlap":checks,"passed":passed,
            "method":"Case-insensitive compact user-only turns. SequenceMatcher with autojunk disabled. This compares wording; it does not rule out shared concepts."}
    output.write_text(json.dumps(result,indent=2)+"\n")
    return 0 if passed else 1

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output",type=Path,required=True)
    raise SystemExit(main(p.parse_args().output))
