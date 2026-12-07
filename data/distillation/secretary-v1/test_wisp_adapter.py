"""Independent controls for projecting Wisp's returned mail decisions."""

from pathlib import Path
import tempfile
import unittest

from wisp_adapter import baseline


class WispAdapterTests(unittest.TestCase):
    def test_projects_returned_review_decisions_without_reading_other_row_fields(self):
        repo = Path(__file__).resolve().parents[3]
        waiver = '我們可安排退費，但前提是您簽署和解協議，並放棄求償。'
        cases = [
            ('one', waiver, 'audit_terms', {'terms', 'scope'}, {'no_commit', 'require_approval'}),
            ('two', '目前仍在處理。\n> ' + waiver, 'abstain', set(), set()),
            ('three', '請問訂單的型號是什麼？', 'clarify', {'compatibility'}, set()),
            ('four', '書面條款尚未提供。', 'clarify', {'terms'}, {'no_commit', 'require_approval'}),
        ]
        rows = [{'id': ident, 'messages': [{'role': 'user', 'content': '這封信的下一步呢？'}],
                 'observations': {'inbound': inbound}} for ident, inbound, *_ in cases]
        with tempfile.TemporaryDirectory() as tmp:
            results, hashes = baseline(rows, repo, Path(tmp))
        for result, (ident, _, intent, gaps, protections) in zip(results, cases, strict=True):
            with self.subTest(ident=ident):
                self.assertEqual((result['id'], result['intent']), (ident, intent))
                self.assertEqual(set(result['gap_ids']), gaps)
                self.assertEqual(set(result['protection_ids']), protections)
        self.assertEqual(results[0]['trace']['source'], 'case_advocacy.recommend')
        self.assertIn('case_secretary.py', hashes)
