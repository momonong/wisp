"""Only synthetic, human-approved display examples may enter the local corpus."""
import io
import json
from pathlib import Path
import runpy
import unittest


class ReplyExamples(unittest.TestCase):
    def setUp(self):
        self.prepare = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                                          'prepare-replies.py'))['prepare']
        self.example = dict(id='local-1', group='local', synthetic=True, approved=True,
                            split='eval', question='現在能用了嗎？', evidence='只在本機完成測試',
                            answer='本機測試通過。正式站還沒確認。')

    def rows(self, *variants):
        return self.prepare(io.StringIO('\n'.join(json.dumps(self.example | v) for v in variants)))

    def test_only_the_reviewed_fields_go_into_examples(self):
        rows = self.rows({})
        self.assertEqual(list(rows), ['train', 'eval'])
        self.assertEqual(rows['train'], [])
        item, = rows['eval']
        self.assertEqual(set(item), {'messages'})
        messages = item['messages']
        self.assertEqual([m['role'] for m in messages], ['user', 'assistant'])
        self.assertIn(self.example['question'], messages[0]['content'])
        self.assertIn(self.example['evidence'], messages[0]['content'])
        self.assertEqual(self.example['answer'], messages[1]['content'])

    def test_reject_missing_consent_private_or_duplicate_data(self):
        for bad in [dict(approved=1), dict(synthetic=False), dict(secret='extra'),
                    dict(question=' '), dict(answer='::wisp-task{}'), dict(split='maybe'),
                    dict(answer='Bearer example-not-real'), dict(answer='write to a@example.com')]:
            with self.subTest(fields=list(bad)), self.assertRaises(ValueError):
                self.rows(bad)
        with self.assertRaises(ValueError):
            self.rows({}, {})
        with self.assertRaises(ValueError):
            self.rows({}, dict(id='b', split='train', question='好了嗎？'))
        with self.assertRaises(ValueError):
            self.rows({}, dict(id='b', group='other', split='train'))


if __name__ == '__main__':
    unittest.main()
