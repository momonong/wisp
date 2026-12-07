"""Publish reviewed chat datasets only when both full clean splits fit their quotas."""
import argparse
from collections import Counter
from difflib import SequenceMatcher
import json
from pathlib import Path
from contextlib import suppress
import os
import re
import tempfile
from schema import DOMAINS, FIELDS, GAPS, INTENTS, PROTECTIONS, digest, encoded, jsonl, packed

PRIVATE = re.compile(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}|https?://|(?:09\d{2}[- ]?\d{3}[- ]?\d{3})(?!\d)|(?<![A-Z0-9])[A-Z][12]\d{8}(?!\d)|(?:sk-|ghp_|gho_|xox[baprs]-|AKIA)[A-Za-z0-9_-]{8,}|-----BEGIN [A-Z ]*PRIVATE KEY|(?:授權碼|token|password|密碼)\s*[:=：]\s*\S+|(?<!\d)(?:\d[ -]?){15,19}(?!\d)", re.I)
PLACEHOLDER = re.compile(r"〔請補充〕|【請填|待填寫|<think>|</think>|作為一[個名]AI|\{\{[^}]+\}\}|lorem ipsum", re.I)
EMPTY_DRAFTS = {"好的，我會處理。","謝謝您的協助。","請提供更多資訊。","了解，謝謝。"}
SURRENDER = re.compile(r"我(?:無條件接受全部費用|放棄所有權利|同意不必報價直接扣款)")


def issues(row):
    need = set(FIELDS) | {"title","turns","domain"}
    if not isinstance(row, dict) or not need.issubset(row):
        return ["missing_field"]
    problems = []
    text_fields = ("title","draft","basis","risk","recommendation")
    if any(not isinstance(row[k],str) or not row[k].strip() for k in text_fields):
        return ["empty_text"]
    for k in ("turns","facts","gaps","protections","gap_ids","protection_ids"):
        v = row[k]
        if not isinstance(v,list) or any(not isinstance(s,str) or not s.strip() for s in v):
            return ["bad_list_"+k]
        if len(v)!=len(set(v)):
            problems.append("duplicate_"+k)
    turns = row["turns"]
    if len(turns)<3 or len(turns)%2!=1:
        problems.append("turn_order")
    if row["domain"] not in DOMAINS or row["intent"] not in INTENTS:
        problems.append("unknown_class")
    if set(row["gap_ids"])-set(GAPS) or set(row["protection_ids"])-set(PROTECTIONS):
        problems.append("unknown_label")
    if bool(row["gaps"])!=bool(row["gap_ids"]) or bool(row["protections"])!=bool(row["protection_ids"]):
        problems.append("missing_label_or_explanation")
    user_text = "\n".join(turns[::2])
    if len(row["facts"])<2 or any(f not in user_text for f in row["facts"]):
        problems.append("unsupported_fact")
    if snapshot := row.get("case_observation"):
        if (not isinstance(snapshot,dict)
                or set(snapshot)-{"subject","waiting_label","lifecycle_state","next_action","last_check_error"}
                or any(not isinstance(v,str) or not v for v in snapshot.values())
                or any(snapshot.get(k,"") not in user_text for k in ("subject","waiting_label"))):
            problems.append("unsupported_case_observation")
    if row.get("inbound") and row["inbound"] not in user_text:
        problems.append("unsupported_inbound")
    blob = packed(row)
    if PRIVATE.search(blob):
        problems.append("private_pattern")
    if PLACEHOLDER.search(blob) or row["draft"].strip() in EMPTY_DRAFTS:
        problems.append("empty_template")
    if SURRENDER.search(row["draft"]):
        problems.append("unbounded_concession")
    if row["draft"] in (row["risk"],row["recommendation"],row["basis"]):
        problems.append("repeated_target")
    return problems


def atomic(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as stream:
        pending = Path(stream.name)
        try:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
            pending.replace(path)
        finally:
            with suppress(FileNotFoundError):
                pending.unlink()


def compact(s):
    return re.sub(r"[\W\d_]+","",s)


def review_hash(row):
    return digest(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",",":")))


def publish(source, out, review_dir=None):
    review_dir = review_dir or (source.parent/"receipts")
    seen, accepted, rejected = [], {"train":[], "eval":[]}, []
    cases_by_id = set()
    extensions = ("expanded-a", "expanded-b", "holdout-extra")
    expanded = any((source/(name+".jsonl")).exists() for name in extensions)
    sources = (*DOMAINS, "holdout", *extensions) if expanded else (*DOMAINS, "holdout")
    family_splits = {}
    for name in sources:
        reviews = jsonl(review_dir/("review-"+name+".jsonl"))
        by_title = {r["title"]:r for r in reviews}
        if len(by_title)!=len(reviews):
            raise ValueError("Duplicate review title in "+name)
        for lineno,raw in enumerate(jsonl(source/(name+".jsonl")),1):
            split = "eval" if name in ("holdout","holdout-extra") else "train"
            reason = issues(raw)
            review = by_title.get(raw.get("title")) if isinstance(raw,dict) else None
            if not review or review.get("verdict")!="pass" or review.get("hash")!=review_hash(raw) or not review.get("note"):
                reason.append("missing_or_stale_semantic_approval")
            if name in DOMAINS and (not isinstance(raw,dict) or raw.get("domain")!=name):
                reason.append("wrong_domain")
            if isinstance(raw,dict) and name in extensions:
                family = raw.get("family")
                if not isinstance(family,str) or not family.strip():
                    reason.append("missing_counterfactual_family")
                elif family_splits.setdefault(family,split)!=split:
                    reason.append("family_in_both_splits")
            if not reason:
                item = encoded(raw,split)
                signature = compact("\n".join(raw["turns"][::2]))
                if item["id"][2:] in cases_by_id:
                    reason.append("duplicate_case")
                for previous in seen:
                    matcher = SequenceMatcher(None,signature,previous,autojunk=False)
                    if matcher.quick_ratio()>=0.85 and matcher.ratio()>=0.85:
                        reason.append("near_duplicate")
                        break
                if not reason:
                    seen.append(signature)
                    cases_by_id.add(item["id"][2:])
                    accepted[split].append(item)
            if reason:
                rejected.append({"source":name,"line":lineno,"reasons":reason})
    out.mkdir(parents=True,exist_ok=True)
    receipts = out/"receipts"
    receipts.mkdir(exist_ok=True)
    sizes = {s:dict(Counter(x["domain"] for x in rows)) for s,rows in accepted.items()}
    total = sum(map(len,accepted.values()))+len(rejected)
    valid = all(sizes[s].get(d,0)>=n for s,n in (("train",24),("eval",6)) for d in DOMAINS)
    if expanded:
        valid = (valid and 400 <= len(accepted["train"]) <= 600 and len(accepted["eval"]) == 60
                 and all(sizes["eval"].get(d)==12 for d in DOMAINS)
                 and (total-len(rejected))/total >= 0.95)
    else:
        valid = valid and len(accepted["eval"])==30
    report = {"candidate_total":total,"accepted":sizes,"rejected":rejected,
              "pass_fraction":(total-len(rejected))/total if total else 0,
              "quotas_met":valid}
    atomic(receipts/"filter.json",json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    if not valid:
        raise SystemExit("Insufficient clean examples. See receipts/filter.json. Existing exports retained.")
    for split,rows in accepted.items():
        atomic(out/(split+".jsonl"),"".join(packed(row)+"\n" for row in rows))
    return report


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source",type=Path,required=True)
    parser.add_argument("--out",type=Path,default=Path(__file__).resolve().parent)
    args=parser.parse_args()
    print(packed(publish(args.source,args.out)))
