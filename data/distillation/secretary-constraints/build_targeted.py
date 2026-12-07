"""Pair historical full-draft predictions with independently adjudicated constraints."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

from build_confirmation import KINDS, STATUSES, ROOT, normalize, write_jsonl
from score import by_id, read_jsonl

V1 = ROOT.parent / "secretary-v1"
V2 = ROOT.parent / "secretary-v2"
RUNS = V2 / "evaluation/results"


def existing():
    for gold, prior, post in (
        (V1 / "eval.jsonl", "qwen-v1", "v2"),
        (V2 / "eval-confirmation.jsonl", "confirmation-before", "confirmation-v2"),
    ):
        old = by_id(read_jsonl(RUNS / prior / "predictions.jsonl"))
        new = by_id(read_jsonl(RUNS / post / "predictions.jsonl"))
        for row in read_jsonl(gold):
            key = row["id"]
            yield key, (row, old[key], new[key])


def draft_text(output):
    raw = output["raw"].strip()
    fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", raw, re.S | re.I)
    obj = json.loads(fence[1] if fence else raw)
    return obj["draft"]


def build(output):
    output.mkdir(exist_ok=True, parents=True)
    source = ROOT / "source/targeted.tsv"
    cases = dict(existing())
    inputs = []
    gold = []
    strategies = []
    for line in source.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        key, labels = line.split("\t")
        reference, old, new = cases[key]
        messages = [msg for msg in reference["messages"] if msg["role"] != "system"]
        constraints = []
        for candidate in [] if labels == "-" else labels.split(" // "):
            kind, was, now, snippet, anchors = candidate.split(";")
            anchors = anchors.split("+")
            assert kind in KINDS and was in STATUSES and now in STATUSES
            assert any(snippet in msg["content"] for msg in messages if msg["role"] == "user")
            assert all(normalize(a) in normalize(snippet) for a in anchors)
            constraints.append((kind, was, now, snippet, anchors))
        strategies.append({
            "id": key, "title": reference["title"], "gold_strategy": reference["reference"]["intent"],
            "v1_strategy": old["intent"], "v2_strategy": new["intent"],
        })
        for model, result, status_index in (("v1", old, 1), ("v2", new, 2)):
            model_key = f"{key}-{model}"
            inputs.append({"id": model_key, "messages": messages, "draft": draft_text(result)})
            items = [
                {"id": f"{model_key}-{i}", "kind": constraint[0], "draft_status": constraint[status_index],
                 "source": constraint[3], "anchors": constraint[4]}
                for i, constraint in enumerate(constraints, 1)
            ]
            gold.append({"id": model_key, "title": reference["title"], "constraints": items,
                         "warning": any(item["draft_status"] != "preserved" for item in items)})
    write_jsonl(output / "inputs.jsonl", inputs)
    write_jsonl(output / "gold.jsonl", gold)
    write_jsonl(output / "original-strategies.jsonl", strategies)
    receipts = {
        "prior_cases": len(strategies), "previously_scored_audit_terms": sum(r["gold_strategy"] == "audit_terms" for r in strategies),
        "v1_and_v2_draft_pairs": len(inputs),
        "scope": "Known historical model outputs with new independent draft-constraint adjudications. Keep separate from the novel holdout.",
        **{f"{name}_sha256": sha256((output / f"{name}.jsonl").read_bytes()).hexdigest() for name in ("inputs", "gold")},
    }
    (output / "receipt.json").write_text(json.dumps(receipts, indent=2) + "\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, default=ROOT / "targeted")
    build(cli.parse_args().output)
