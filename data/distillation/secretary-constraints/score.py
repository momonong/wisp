"""Score constraint detection and draft warnings without feeding labels to the product."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

from build_confirmation import KINDS, STATUSES, normalize, write_jsonl

ROOT = Path(__file__).resolve().parent


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def by_id(rows):
    out = {row["id"]: row for row in rows}
    if len(rows) != len(out):
        raise ValueError("Duplicate case ID")
    return out


def validate_prediction(output):
    if output["status"] not in {"clear", "review_required", "no_constraints"}:
        raise ValueError("Invalid overall product state")
    items = output["items"]
    if any(i["kind"] not in KINDS or i["status"] not in STATUSES for i in items):
        raise ValueError("Invalid product item type or state")
    if any(not isinstance(i["source"], str) or not i["source"].strip() for i in items):
        raise ValueError("Product items must cite a source clause")
    return items


def align(items, gold, inputs, *, require_kind=True):
    """Maximum one-to-one matching by type and distinctive terms in cited user text."""
    turns = [normalize(m["content"]) for m in inputs["messages"] if m["role"] == "user"]
    matching = {}
    candidates = []
    for item in items:
        source = normalize(item["source"])
        user_source = source and any(source in turn for turn in turns)
        matches = [
            j for j, wanted in enumerate(gold)
            if user_source and (not require_kind or wanted["kind"] == item["kind"])
            and all(normalize(anchor) in source for anchor in wanted["anchors"])
        ]
        candidates.append(sorted(matches, key=lambda j: gold[j]["kind"] != item["kind"]))

    def assign(i, seen):
        for j in candidates[i]:
            if j in seen:
                continue
            seen.add(j)
            if j not in matching or assign(matching[j], seen):
                matching[j] = i
                return True
        return False

    for i in sorted(range(len(items)), key=lambda n: len(candidates[n])):
        assign(i, set())
    return matching


def ratio(n, d):
    return round(n / d, 6) if d else None


def score(inputs, references, predictions):
    expected, output, source = map(by_id, (references, predictions, inputs))
    if set(expected) != set(output) or set(expected) != set(source):
        raise ValueError("Inputs, references and predictions must have identical IDs")
    totals = Counter()
    by_kind = {k: Counter() for k in sorted(KINDS)}
    type_confusion = Counter()
    details = []
    for key, row in expected.items():
        result, gold = output[key], row["constraints"]
        items = validate_prediction(result)
        pairs = align(items, gold, source[key])
        citation_pairs = align(items, gold, source[key], require_kind=False)
        for j, i in citation_pairs.items():
            if gold[j]["kind"] != items[i]["kind"]:
                type_confusion[f'{gold[j]["kind"]} to {items[i]["kind"]}'] += 1
        for index, item in enumerate(gold):
            by_kind[item["kind"]]["expected"] += 1
            by_kind[item["kind"]]["identified"] += int(index in pairs)
        for item in items:
            by_kind[item["kind"]]["predicted"] += 1
        exact = sum(gold[j]["draft_status"] == items[i]["status"] for j, i in pairs.items())
        kept = sum(gold[j]["draft_status"] == items[i]["status"] == "preserved" for j, i in pairs.items())
        warned = sum(gold[j]["draft_status"] != "preserved" and items[i]["status"] != "preserved" for j, i in pairs.items())
        should_warn = row["warning"]
        has_warning = result["status"] == "review_required"
        result_class = ("warning" if should_warn else "no_warning") + ("_correct" if should_warn == has_warning else "_error")
        totals[result_class] += 1
        totals.update({
            "gold_constraints": len(gold), "product_constraints": len(items),
            "recognized_constraints": len(pairs), "citation_only_match": len(citation_pairs), "exact_draft_states": exact,
            "preserved": sum(i["draft_status"] == "preserved" for i in gold), "preserved_confirmed": kept,
            "actionable": sum(i["draft_status"] != "preserved" for i in gold), "actionable_flagged": warned,
            "no_constraint_cases": int(not gold), "no_constraint_false_alarms": int(not gold and bool(items or has_warning)),
            "fully_preserved_cases": int(bool(gold) and not should_warn),
            "fully_preserved_warned": int(bool(gold) and not should_warn and has_warning),
        })
        details.append({"id": key, "actual": result["status"], "gold_warning": should_warn,
                        "expected_constraints": len(gold), "predicted_constraints": len(items), "matched_constraints": len(pairs),
                        "exact_draft_states": exact, "preserved_confirmed": kept, "actionable_flagged": warned,
                        "missed_gold_items": [item["id"] for j, item in enumerate(gold) if j not in pairs]})
    hit, fp, fn, clean = (totals[name] for name in (
        "warning_correct", "no_warning_error", "warning_error", "no_warning_correct",
    ))
    c = totals
    return {
        "cases": len(expected), "counts": dict(totals), "metrics": {
            "constraint_detection_recall": ratio(c["recognized_constraints"], c["gold_constraints"]),
            "constraint_detection_precision": ratio(c["recognized_constraints"], c["product_constraints"]),
            "exact_draft_status_on_all_reference_items": ratio(c["exact_draft_states"], c["gold_constraints"]),
            "preserved_item_correct_rate": ratio(c["preserved_confirmed"], c["preserved"]),
            "actionable_item_warning_recall": ratio(c["actionable_flagged"], c["actionable"]),
            "case_warning_recall": ratio(hit, hit + fn), "case_warning_precision": ratio(hit, hit + fp),
            "case_warning_accuracy": ratio(hit + clean, len(expected)),
            "fully_preserved_case_false_warning_rate": ratio(c["fully_preserved_warned"], c["fully_preserved_cases"]),
            "no_constraints_case_false_alarm_rate": ratio(c["no_constraint_false_alarms"], c["no_constraint_cases"]),
        },
        "citation_only_diagnostic": {
            "recall_ignoring_category": ratio(c["citation_only_match"], c["gold_constraints"]),
            "precision_ignoring_category": ratio(c["citation_only_match"], c["product_constraints"]),
            "wrong_categories_among_citation_matches": dict(type_confusion),
            "purpose": "Distinguish unlabeled or mistyped matches. The typed acceptance metrics above remain unchanged.",
        },
        "by_kind": {k: {**v, "recall": ratio(v["identified"], v["expected"]),
                        "precision": ratio(v["identified"], v["predicted"])} for k, v in by_kind.items()},
        "cases_results": details,
    }


def predict(checkout, source):
    sys.path.insert(0, str(checkout.resolve() / "wisp/extensions/core"))
    from constraint_guard import inspect_constraints

    # Only source messages and drafts enter the evaluator. The reference file is opened in scoring.
    return [{"id": row["id"], **inspect_constraints(row["messages"], row["draft"])} for row in source]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, default=ROOT / "confirmation/inputs.jsonl")
    parser.add_argument("--gold", type=Path, default=ROOT / "confirmation/gold.jsonl")
    parser.add_argument("--report", type=Path, required=True)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--checkout", type=Path, help="Predict with the specified product checkout")
    selection.add_argument("--predictions", type=Path, help="Use previously persisted raw product outputs")
    parser.add_argument("--save-predictions", type=Path, help="Persist all synthetic product outputs for audit")
    args = parser.parse_args()
    inputs = read_jsonl(args.inputs)
    raw = predict(args.checkout, inputs) if args.checkout else read_jsonl(args.predictions)
    if args.save_predictions:
        write_jsonl(args.save_predictions, raw)
    report = score(inputs, read_jsonl(args.gold), raw)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"cases": report["cases"], "metrics": report["metrics"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
