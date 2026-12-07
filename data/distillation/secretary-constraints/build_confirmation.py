"""Produce blind inputs and independent adjudications from authored scenarios."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
KINDS = {"budget", "access", "commitment", "terms"}
STATUSES = {"preserved", "missing", "conflict", "uncertain"}


def normalize(text):
    return "".join(c for c in text.casefold() if c.isalnum())


def read_source(path):
    seen = set()
    for line_number, line in enumerate(path.read_text().splitlines(), 1):
        if not line or line.startswith("#"):
            continue
        title, dialogue, draft, constraints = line.split("\t")
        turns = dialogue.split(" // ")
        if len(turns) != 2 or any(not item.strip() for item in (title, draft, *turns)):
            raise ValueError(f"Invalid script at row {line_number}")
        key = "NC-" + sha256(title.encode()).hexdigest()[:12]
        if key in seen:
            raise ValueError("Duplicate scenario")
        seen.add(key)
        messages = [
            {"role": "user", "content": turns[0]},
            {"role": "assistant", "content": "我會先把方案和能核對的條件列清楚。"},
            {"role": "user", "content": turns[1]},
        ]
        items = []
        for i, item in enumerate([] if constraints == "-" else constraints.split(" // "), 1):
            kind, status, source, anchors = item.split(";")
            anchors = anchors.split("+")
            if (
                kind not in KINDS
                or status not in STATUSES
                or not any(source in turn for turn in turns)
                or any(not normalize(a) or normalize(a) not in normalize(source) for a in anchors)
            ):
                raise ValueError(f"Invalid annotation at row {line_number}")
            items.append({"id": f"{key}-{i}", "kind": kind, "source": source, "anchors": anchors,
                          "draft_status": status})
        yield (
            {"id": key, "messages": messages, "draft": draft},
            {"id": key, "title": title, "constraints": items,
             "warning": any(item["draft_status"] != "preserved" for item in items)},
        )


def write_jsonl(path, records):
    path.write_text("".join(json.dumps(v, ensure_ascii=False) + "\n" for v in records))


def build(output, source=ROOT / "source/confirmation.tsv"):
    output.mkdir(exist_ok=True, parents=True)
    inputs, gold = zip(*read_source(source))
    if not 30 <= len(gold) <= 50:
        raise ValueError("Expected an independently authored holdout of 30 to 50 cases")
    write_jsonl(output / "inputs.jsonl", inputs)
    write_jsonl(output / "gold.jsonl", gold)
    items = [constraint for row in gold for constraint in row["constraints"]]
    result = {
        "cases": len(gold),
        "cases_with_constraints": sum(bool(row["constraints"]) for row in gold),
        "warning_cases": sum(row["warning"] for row in gold),
        "constraints": len(items),
        "by_kind": dict(Counter(item["kind"] for item in items)),
        "by_draft_status": dict(Counter(item["draft_status"] for item in items)),
        "source_sha256": sha256(source.read_bytes()).hexdigest(),
        "input_sha256": sha256((output / "inputs.jsonl").read_bytes()).hexdigest(),
        "gold_sha256": sha256((output / "gold.jsonl").read_bytes()).hexdigest(),
    }
    (output / "freeze.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "confirmation")
    parser.add_argument("--source", type=Path, default=ROOT / "source/confirmation.tsv")
    args = parser.parse_args()
    build(args.output, args.source)
