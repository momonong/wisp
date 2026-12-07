"""Check branch decisions and privacy-sensitive regressions on all frozen v2 cases."""

from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import build_dataset as dataset
from schema import jsonl


class FrozenTrainingDatasetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(__file__).resolve().parent
        cls.rows = jsonl(cls.root / "train.jsonl")
        cls.origins = jsonl(cls.root / "train-origins.jsonl")
        cls.cases = {scenario.family: scenario for scenario in dataset.scenarios()}
        cls.targets = {row["id"]: json.loads(row["messages"][-1]["content"]) for row in cls.rows}
        cls.training_inputs = {
            row["id"]: "\n".join(message["content"] for message in row["messages"] if message["role"] == "user")
            for row in cls.rows
        }

    def test_rebuild_and_v1_prefix_match_exactly(self):
        reference = (dataset.BASE / "train.jsonl").read_bytes()
        self.assertTrue((self.root / "train.jsonl").read_bytes().startswith(reference))
        with tempfile.TemporaryDirectory() as output:
            subprocess.run(
                [sys.executable, "-B", str(self.root / "build_dataset.py"), "--out", output],
                check=True,
                capture_output=True,
            )
            for name in ("train.jsonl", "train-origins.jsonl", "training-summary.json"):
                self.assertEqual((Path(output) / name).read_bytes(), (self.root / name).read_bytes())

    def test_coverage_family_and_input_hashes(self):
        manifest = json.loads((self.root / "training-summary.json").read_text())
        self.assertEqual(manifest["train_rows"], len(self.rows))
        self.assertEqual(manifest["synthetic_v2_rows"], len(self.origins))
        self.assertEqual(manifest["new_scene_families"], len(self.cases))
        self.assertEqual(len({r["branch"] for r in self.origins}), 14)
        self.assertEqual(set(Counter(r["family"] for r in self.origins).values()), {9})
        self.assertEqual(
            manifest["data_sha256"], hashlib.sha256((self.root / "train.jsonl").read_bytes()).hexdigest(),
        )
        new = self.rows[-len(self.origins):]
        self.assertEqual([r["id"] for r in new], [r["id"] for r in self.origins])
        for row in new:
            matching = [m for m in row["messages"] if m["role"] == "user"]
            self.assertIn(len(matching), (3, 4), row["id"])

    def test_live_branch_outcomes(self):
        decisions = {
            "all_written_gates_now_met": ("conditional", set()),
            "authority_is_only_missing_fact": ("clarify", {"authority"}),
            "capacity_confirmed_but_independent_offer_tied": ("negotiate", {"terms"}),
            "expiry_is_only_missing_fact": ("clarify", {"deadline"}),
            "known_receipt_with_latest_check_timeout": ("status", {"connection"}),
            "latest_reply_waiting_for_user_approval": ("status", set()),
            "new_renewal_terms_conflict_with_prior_terms": ("audit_terms", {"terms", "deadline"}),
            "offer_swaps_prohibited_concession": ("negotiate", {"terms", "cost"}),
            "prior_ready_offer_withdrawn": ("conditional", {"terms", "evidence"}),
            "replace_one_sentence_keep_locked_scope": ("revise_one", set()),
            "same_fee_diff_and_no_price_change_receipt": ("reconcile", {"evidence"}),
            "same_record_conflict_without_correction": ("reconcile", {"evidence"}),
            "sequence_feasible_route_and_fallback": ("plan", {"schedule", "evidence"}),
            "unitemized_fee_and_combined_terms": ("audit_terms", {"terms", "cost"}),
        }
        for entry in self.origins:
            answer = self.targets[entry["id"]]
            intent, gaps = decisions[entry["branch"]]
            self.assertEqual(answer["intent"], intent, entry["id"])
            self.assertEqual(set(answer["gap_ids"]), gaps, entry["id"])
            self.assertNotIn("已代您", answer["draft"], entry["id"])

    def test_document_evidence_and_private_budget(self):
        outbound_budget = {
            "all_written_gates_now_met", "capacity_confirmed_but_independent_offer_tied",
            "offer_swaps_prohibited_concession", "prior_ready_offer_withdrawn",
            "unitemized_fee_and_combined_terms",
        }
        difference_branches = {"same_fee_diff_and_no_price_change_receipt", "unitemized_fee_and_combined_terms"}
        for entry in self.origins:
            scenario = self.cases[entry["family"]]
            answer = self.targets[entry["id"]]
            branch = entry["branch"]
            if branch in outbound_budget:
                self.assertNotIn(f"{scenario.cap:,}", answer["draft"], entry["id"])
                self.assertIn("protect_privacy", answer["protection_ids"], entry["id"])
            if branch in difference_branches:
                self.assertIn(f"{scenario.quote-scenario.cap:,} 元", answer["basis"], entry["id"])
            if branch == "new_renewal_terms_conflict_with_prior_terms":
                self.assertIn("哪天五點", answer["draft"])
                self.assertIn("收件", answer["draft"])
            if branch == "all_written_gates_now_met":
                self.assertIn(f"我已收到並核對《{scenario.evidence}》", self.training_inputs[entry["id"]])
            if branch == "expiry_is_only_missing_fact":
                self.assertIn("指定的核決人已書面核准", self.training_inputs[entry["id"]])
            if branch == "latest_reply_waiting_for_user_approval":
                self.assertIn("尚未約定實際辦理", answer["draft"])
            if branch == "known_receipt_with_latest_check_timeout":
                self.assertIn("無法判定是否已有新消息", answer["draft"])
                self.assertIn("no_resend", answer["protection_ids"])


if __name__ == "__main__":
    unittest.main()
