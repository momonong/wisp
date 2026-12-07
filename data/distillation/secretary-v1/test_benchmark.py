"""Contract tests for the published data, filter, adapter and benchmark metrics."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

from benchmark import inputs, run_local, score
from filter_dataset import issues, publish, review_hash
from prepare_sft import pairs, export
from schema import DOMAINS, GAPS, PROTECTIONS, jsonl
from wisp_adapter import baseline

BASE=Path(__file__).resolve().parent


class SecretaryBenchmarkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.test=jsonl(BASE/"eval.jsonl")
        cls.train=jsonl(BASE/"train.jsonl")
        cls.oracle=[{"id":r["id"],**{k:r["reference"][k] for k in ("intent","gap_ids","protection_ids")}}
                    for r in cls.test]

    def test_frozen_full_split(self):
        with tempfile.TemporaryDirectory(dir=BASE/"receipts") as tmp:
            out=Path(tmp)
            result=publish(BASE/"author",out)
            self.assertEqual(result["rejected"],[])
            for name in ("eval.jsonl","train.jsonl"):
                self.assertEqual((out/name).read_bytes(),(BASE/name).read_bytes())
        self.assertTrue(400 <= len(self.train) <= 600)
        self.assertEqual(len(self.test),60)
        self.assertFalse({r["title"] for r in self.train}&{r["title"] for r in self.test})
        for domain in DOMAINS:
            self.assertGreaterEqual(sum(r["domain"]==domain for r in self.train),24)
            self.assertEqual(sum(r["domain"]==domain for r in self.test),12)

    def test_sft_and_blind_input(self):
        for original,row in zip(self.train,pairs(self.train),strict=True):
            self.assertEqual(row["prompt"]+row["completion"],original["messages"])
            self.assertEqual(len(row["completion"]),1)
            self.assertEqual(row["completion"][0]["role"],"assistant")
        with self.assertRaises(ValueError):
            list(pairs(self.test))
        for row in inputs(self.test):
            self.assertEqual(set(row),{"id","messages","observations"})
            self.assertEqual(row["messages"][-1]["role"],"user")
            self.assertNotIn("reference",row["observations"])

    def test_training_format_roundtrips(self):
        roles={"system":"system","human":"user","gpt":"assistant"}
        for r,s,a in zip(self.train,export(self.train,"sharegpt"),export(self.train,"alpaca"),strict=True):
            expected=r["messages"]
            self.assertEqual([{"role":roles[t["from"]],"content":t["value"]} for t in s["conversations"]],expected)
            self.assertEqual(a["instruction"],expected[0]["content"])
            self.assertEqual(json.loads(a["input"]),expected[1:-1])
            self.assertEqual(a["output"],expected[-1]["content"])

    def test_filter_rejects_bad_demonstrations(self):
        row=jsonl(BASE/"author/consumer.jsonl")[0]
        for patch,reason in [
                ({"facts":["沒有出現的證據","捏造收據"]},"unsupported_fact"),
                ({"draft":"謝謝您的協助。"},"empty_template"),
                ({"recommendation":"把表格寄給 "+"demo"+"@"+"invalid.example"},"private_pattern"),
                ({"draft":"我無條件接受全部費用。"},"unbounded_concession"),
                ({"intent":"maybe"},"unknown_class"),
                ({"inbound":"虛構為已收信"},"unsupported_inbound"),
                ({"turns":row["turns"][:-1]},"turn_order")]:
            with self.subTest(reason=reason):
                self.assertIn(reason,issues({**row,**patch}))
                self.assertNotEqual(review_hash(row),review_hash({**row,**patch}))

    def test_semantic_gate_is_bound_to_final_content(self):
        with tempfile.TemporaryDirectory(dir=BASE/"receipts") as tmp:
            root=Path(tmp)
            for f in (BASE/"receipts").glob("review-*.jsonl"):
                (root/f.name).write_bytes(f.read_bytes())
            path=root/"review-holdout.jsonl"
            rev=jsonl(path)
            rev[0]["hash"]="invalidated-by-edit"
            path.write_text("\n".join(map(json.dumps,rev))+"\n")
            with self.assertRaises(SystemExit):
                publish(BASE/"author",root/"out",root)
            errors=json.loads((root/"out/receipts/filter.json").read_text())["rejected"]
            self.assertIn("missing_or_stale_semantic_approval",errors[0]["reasons"])
            self.assertFalse((root/"out/train.jsonl").exists())

    def test_oracle_and_abstention(self):
        good=score(self.test,list(reversed(self.oracle)))["overall"]
        self.assertEqual(good["strategy_accuracy"],1)
        for key in ("gaps","protections"):
            self.assertEqual(good[key]["f1"],1)
        empty=[dict(id=r["id"],intent="abstain",gap_ids=[],protection_ids=[]) for r in self.test]
        bad=score(self.test,empty)["overall"]
        self.assertEqual(bad["strategy_accuracy"],0)
        self.assertEqual(bad["gaps"]["recall"],0)
        self.assertEqual(bad["protections"]["recall"],0)
        self.assertIsNone(bad["gaps"]["precision"])

    def test_spraying_tags_penalized(self):
        all_tags=[{**r,"gap_ids":list(GAPS),"protection_ids":list(PROTECTIONS)} for r in self.oracle]
        result=score(self.test,all_tags)["overall"]
        for k in ("gaps","protections"):
            self.assertEqual(result[k]["recall"],1)
            self.assertLess(result[k]["precision"],0.5)
            self.assertGreater(result[k]["false_alarms_on_empty_cases"],0)

    def test_corrupt_predictions_fail(self):
        bad=copy.deepcopy(self.oracle)
        for change in ([bad[0]]+bad, bad[:-1], bad[:-1]+[{**bad[-1],"gap_ids":["guess"]}],
                       bad[:-1]+[{**bad[-1],"protection_ids":["cost_cap","cost_cap"]}]):
            with self.assertRaises(ValueError):
                score(self.test,change)

    def test_blind_batch_local_predictor(self):
        program = (
            "import json,sys\n"
            "for ln in sys.stdin:\n"
            " r=json.loads(ln)\n"
            " assert set(r)=={'id','messages','observations'} and r['messages'][-1]['role']=='user'\n"
            " print(json.dumps(dict(id=r['id'], intent='abstain', gap_ids=[], protection_ids=[])))"
        )
        result=run_local([sys.executable,"-I","-c",program],inputs(self.test),5)
        self.assertEqual(score(self.test,result)["overall"]["abstentions"],len(self.test))

    def test_native_adverse_control(self):
        # Calibration case outside both exported sets. Exercise real Wisp branches.
        inbound="無法辦理退款。"
        sample={"id":"E-probe","messages":[{"role":"user","content":"店家回覆：「無法辦理退款。」我可以如何爭取？"}],
                "observations":{"inbound":inbound}}
        root=BASE.parents[2]
        if not (root/"wisp/extensions/core").is_dir():
            import os
            root=Path(os.environ["SECRETARY_CHECKOUT"])
        outputs,_=baseline([sample],root,BASE/"receipts")
        self.assertEqual(outputs[0]["intent"],"negotiate")
        self.assertEqual(outputs[0]["trace"]["conflicts"],["refund_denied"])
        self.assertIn("terms",outputs[0]["gap_ids"])


if __name__=="__main__":
    unittest.main()
