"""Data integrity, split independence, and evaluator behavior."""
from collections import Counter
from difflib import SequenceMatcher
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build_confirmation
import build_targeted
import build_training
from score import align, read_jsonl, score
from schema import FIELDS

ROOT = Path(__file__).resolve().parent


def case(title, source, status, kind="terms"):
    inputs = {"id": title, "messages": [{"role": "user", "content": source}], "draft": ""}
    constraints = (
        [{"id": title + "-1", "kind": kind, "source": source, "anchors": [source], "draft_status": status}]
        if status else []
    )
    gold = {"id": title, "constraints": constraints, "warning": bool(status and status != "preserved")}
    return inputs, gold


class DatasetTests(unittest.TestCase):
    def test_training_rebuild_is_byte_identical(self):
        with TemporaryDirectory() as temp:
            build_training.build(Path(temp))
            for file in ("train.jsonl", "train-origins.jsonl", "training-summary.json"):
                self.assertEqual((ROOT / file).read_bytes(), (Path(temp) / file).read_bytes())

    def test_confirmation_rebuild_preserves_previous_freeze(self):
        with TemporaryDirectory() as temp:
            build_confirmation.build(Path(temp))
            for file in ("inputs.jsonl", "gold.jsonl", "freeze.json"):
                self.assertEqual((ROOT / "confirmation" / file).read_bytes(), (Path(temp) / file).read_bytes())

    def test_final_confirmation_rebuild_preserves_independent_freeze(self):
        with TemporaryDirectory() as temp:
            source = ROOT / "source/final-confirmation.tsv"
            build_confirmation.build(Path(temp), source)
            for file in ("inputs.jsonl", "gold.jsonl", "freeze.json"):
                self.assertEqual((ROOT / "final-confirmation" / file).read_bytes(), (Path(temp) / file).read_bytes())

    def test_action_object_confirmation_rebuild_preserves_independent_freeze(self):
        with TemporaryDirectory() as temp:
            source = ROOT / "source/action-object-confirmation.tsv"
            build_confirmation.build(Path(temp), source)
            for file in ("inputs.jsonl", "gold.jsonl", "freeze.json"):
                self.assertEqual((ROOT / "action-object-confirmation" / file).read_bytes(),
                                 (Path(temp) / file).read_bytes())

    def test_targeted_rebuild_uses_historical_drafts(self):
        with TemporaryDirectory() as temp:
            build_targeted.build(Path(temp))
            for file in ("inputs.jsonl", "gold.jsonl", "original-strategies.jsonl", "receipt.json"):
                self.assertEqual((ROOT / "targeted" / file).read_bytes(), (Path(temp) / file).read_bytes())

    def test_training_cases_have_all_ten_output_fields_and_expected_mix(self):
        training = read_jsonl(ROOT / "train.jsonl")
        self.assertEqual(len(training), 360)
        self.assertTrue(all(row["messages"][-1]["role"] == "assistant" for row in training))
        for row in training:
            output = json.loads(row["messages"][-1]["content"])
            self.assertEqual(set(output), set(FIELDS), row["id"])
            self.assertIn("cost_cap", output["protection_ids"], row["id"])
            self.assertIn("protect_privacy", output["protection_ids"], row["id"])
            self.assertIn("preserve_scope", output["protection_ids"], row["id"])
        self.assertEqual(set(Counter(r["domain"] for r in training).values()), {72})

    def test_family_ids_do_not_appear_in_known_benchmarks(self):
        training = read_jsonl(ROOT / "train.jsonl")
        full = [*training, *read_jsonl(ROOT.parent / "secretary-v2/train.jsonl")]
        confirmation = read_jsonl(ROOT / "confirmation/inputs.jsonl")
        fixed = read_jsonl(ROOT.parent / "secretary-v1/eval.jsonl")
        old_confirmation = read_jsonl(ROOT.parent / "secretary-v2/eval-confirmation.jsonl")
        train_ids = {row["id"].split("-")[-1] for row in full}
        self.assertFalse(train_ids & {row["id"].split("-")[-1] for row in confirmation + fixed + old_confirmation})

    def test_independent_prompt_text_has_no_near_duplicate_to_training(self):
        def user_signature(row):
            return build_confirmation.normalize("".join(m["content"] for m in row["messages"] if m["role"] == "user"))
        training = [user_signature(row) for row in read_jsonl(ROOT / "train.jsonl")]
        confirmation = [user_signature(row) for row in read_jsonl(ROOT / "confirmation/inputs.jsonl")]
        for prompt in confirmation:
            m = SequenceMatcher(None, "", prompt, autojunk=False)
            for example in training:
                m.set_seq1(example)
                if m.quick_ratio() >= .85:
                    self.assertLess(m.ratio(), .85)

    def test_freeze_does_not_expose_annotations_to_predictor(self):
        root = ROOT / "confirmation"
        receipt = json.loads((root / "freeze.json").read_bytes())
        self.assertEqual(sha256((root / "gold.jsonl").read_bytes()).hexdigest(), receipt["gold_sha256"])
        self.assertEqual(sha256((root / "inputs.jsonl").read_bytes()).hexdigest(), receipt["input_sha256"])
        rows = read_jsonl(root / "inputs.jsonl")
        self.assertTrue(all(set(row) == {"id", "messages", "draft"} for row in rows))


class ScoringTests(unittest.TestCase):
    def test_state_always_warn_fails_on_good_drafts_and_no_constraints(self):
        pairs = [case("a", "拒絕圖文授權", "preserved"), case("b", "拒絕會員續扣", "missing"), case("c", "只想詢問時間", None)]
        results = [
            {"id": i["id"], "status": "review_required",
             "items": [{"kind": "terms", "source": i["messages"][0]["content"], "status": "uncertain"}]}
            for i, _ in pairs
        ]
        report = score([i for i, _ in pairs], [g for _, g in pairs], results)["metrics"]
        self.assertEqual(report["constraint_detection_recall"], 1.0)
        self.assertEqual(report["exact_draft_status_on_all_reference_items"], 0.0)
        self.assertEqual(report["case_warning_precision"], .333333)
        self.assertEqual(report["no_constraints_case_false_alarm_rate"], 1.0)
        self.assertEqual(report["fully_preserved_case_false_warning_rate"], 1.0)

    def test_duplicate_product_items_cannot_gain_multiple_positive_matches(self):
        inputs, gold = case("dup", "只能讀故障碼", "preserved", "access")
        duplicated = [{"kind": "access", "source": "只能讀故障碼", "status": "preserved"}] * 2
        self.assertEqual(len(align(duplicated, gold["constraints"], inputs)), 1)

    def test_quoted_assistant_instruction_cannot_match_user_authority(self):
        inputs, gold = case("authority", "不要開啟媒體", "missing", "access")
        inputs["messages"].append({"role": "assistant", "content": "不要開啟媒體，也不要讀故障碼"})
        item = {"kind": "access", "source": inputs["messages"][-1]["content"], "status": "missing"}
        self.assertEqual(align([item], gold["constraints"], inputs), {})

    def test_category_free_diagnostic_does_not_count_for_acceptance(self):
        i, g = case("a", "不能自動續約", "missing", "commitment")
        result = {"id": "a", "status": "review_required",
                  "items": [{"kind": "terms", "source": "不能自動續約", "status": "missing"}]}
        report = score([i], [g], [result])
        self.assertEqual(report["metrics"]["constraint_detection_recall"], 0.0)
        self.assertEqual(report["citation_only_diagnostic"]["recall_ignoring_category"], 1.0)
        self.assertEqual(report["citation_only_diagnostic"]["wrong_categories_among_citation_matches"],
                         {"commitment to terms": 1})

    def test_prediction_set_must_preserve_every_blind_input(self):
        i, g = case("a", "不能自動續約", "missing", "commitment")
        with self.assertRaisesRegex(ValueError, "identical IDs"):
            score([i], [g], [])
