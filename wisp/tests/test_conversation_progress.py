"""Run with python3 -B wisp/tests/test_conversation_progress.py."""

import json
from pathlib import Path
import sqlite3
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'extensions'))
from core.conversation_progress import LatestTasks, task_rows
from core.progress_text import check_progress


class ConversationProgressTests(unittest.TestCase):
    def setUp(self):
        self.tasks = LatestTasks()

    def add(self, status, integration=None, *, session='chat', at=1, seq=1, kind=None, document=False):
        self.tasks.add(session, at, seq, status, integration, kind, document)

    def test_lineage_and_unrelated_conversations(self):
        self.add('REVIEW', session='before', at=42)
        self.add('ACCEPTED', 'APPLIED', session='current', at=30, seq=2)
        self.add('RUNNING', session='other', at=55, seq=3)
        self.assertEqual(self.tasks.hint(['before', 'current'], '整理報表。'), '等你確認修改')
        self.assertEqual(self.tasks.hint(['other'], ''), '正在執行')
        self.assertIsNone(self.tasks.hint(['empty'], '正在討論下一步。'))

    def test_new_decision_supersedes_old_receipts(self):
        self.add('ACCEPTED', 'APPLIED', session='before', at=20)
        self.add('PROPOSED', session='current', at=25, seq=2)
        self.add('ACCEPTED', 'ROLLED_BACK', session='current', at=12, seq=3)
        self.assertEqual(self.tasks.hint(['before', 'current'], ''), '等你批准任務')

    def test_equal_times_are_independent_of_query_and_lineage_order(self):
        for reverse in (False, True):
            tasks = LatestTasks()
            rows = [('a', 10, 1, 'ACCEPTED', 'APPLIED', None, False),
                    ('b', 10, 2, 'RUNNING', None, None, False),
                    ('a', 10, 3, 'REVIEW', None, None, False)]
            for row in reversed(rows) if reverse else rows:
                tasks.add(*row)
            self.assertEqual(tasks.hint(['b', 'a'] if reverse else ['a', 'b'], ''), '等你確認修改')
            self.assertEqual(tasks.receipts['a'], (10, 3, None, None, False))

    def test_decisions_and_work_in_progress(self):
        for status, expected in [('PROPOSED', '等你批准任務'),
                                 ('WAITING_APPROVAL', '等你批准驗收命令'),
                                 ('WAITING_SCOPE_APPROVAL', '等你批准範圍'),
                                 ('WAITING_CHECKPOINT', '等你確認階段成果'),
                                 ('VERIFYING', '正在驗證'),
                                 ('TERMINATION_UNKNOWN', '執行結果待確認'),
                                 ('ACCEPTED', '已接受，尚未套回本機')]:
            with self.subTest(status=status):
                self.add(status, session=status)
                self.assertEqual(self.tasks.hint([status], ''), expected)

    def test_receipts_override_task_state_without_claiming_deployment(self):
        self.add('ACCEPTED', 'APPLIED')
        self.assertEqual(self.tasks.hint(['chat'], '改善清單。'), '已套回本機')
        self.add('ACCEPTED', 'ROLLING_BACK', at=2)
        self.assertEqual(self.tasks.hint(['chat'], ''), '撤回結果待確認')
        self.add('ACCEPTED', 'ROLLED_BACK', at=3)
        self.assertEqual(self.tasks.hint(['chat'], ''), '已撤回')
        self.add('ACCEPTED', 'APPLYING', at=4)
        self.assertEqual(self.tasks.hint(['chat'], ''), '套回結果待確認')
        self.add('ACCEPTED', 'RECOVERY_REQUIRED', at=5)
        self.assertIn('衝突', self.tasks.hint(['chat'], ''))

    def test_document_acceptance_and_both_saved_receipts(self):
        self.add('ACCEPTED', document=True)
        self.assertEqual(self.tasks.hint(['chat'], ''), '文件已驗收')
        self.add('ACCEPTED', 'APPLIED', document=True, at=2)
        self.assertEqual(self.tasks.hint(['chat'], ''), '文件已保存')
        self.add('ACCEPTED', 'APPLIED', kind='profile_delivery', at=3)
        self.assertEqual(self.tasks.hint(['chat'], ''), '文件已保存')

    def test_unknown_latest_task_never_falls_back_to_old_success(self):
        self.add('ACCEPTED', 'APPLIED')
        self.add('/private/unknown-id', at=2)
        self.assertIsNone(self.tasks.hint(['chat'], ''))
        self.add(None, at=3)
        self.assertIsNone(self.tasks.hint(['chat'], ''))
        self.add('ACCEPTED', 'unknown-receipt', at=4)
        self.assertIsNone(self.tasks.hint(['chat'], ''))

    def test_unknown_receipt_blocks_document_acceptance_fallback(self):
        self.add('ACCEPTED', 'unknown-receipt', document=True)
        self.assertIsNone(self.tasks.hint(['chat'], ''))
        self.add('ACCEPTED', 'unknown-receipt', kind='profile_delivery', at=2)
        self.assertIsNone(self.tasks.hint(['chat'], ''))

    def test_generic_pending_brief_does_not_hide_conflict(self):
        self.add('ACCEPTED', 'RECOVERY_REQUIRED')
        self.assertEqual(self.tasks.hint(['chat'], '這次變更的結果還沒確認。'), '待核對衝突')
        self.assertIsNone(self.tasks.hint(['chat'], '待核對衝突。'))

    def test_mentions_quotes_and_negations_are_not_progress_statements(self):
        self.add('ACCEPTED', 'APPLIED')
        for summary in ('釐清『已套回本機』的含義', '「修改已套回本機專案。」',
                        '不代表修改已套回本機專案。', '修改已套回本機專案嗎？'):
            with self.subTest(summary=summary):
                self.assertEqual(self.tasks.hint(['chat'], summary), '已套回本機')
        self.add('REVIEW', at=2)
        self.assertEqual(self.tasks.hint(['chat'], '哪些功能在等你確認修改'), '等你確認修改')
        self.assertIsNone(self.tasks.hint(['chat'], ' 等你確認修改。 '))
        self.add('RUNNING', at=3)
        self.assertEqual(self.tasks.hint(['chat'], '不是正在執行測試。'), '正在執行')

    def test_no_duplicate_of_existing_brief(self):
        self.add('ACCEPTED', 'APPLIED')
        self.assertIsNone(self.tasks.hint(['chat'], '修改已套回本機專案。'))
        self.add('ACCEPTED', 'APPLIED', at=2, document=True)
        self.assertIsNone(self.tasks.hint(['chat'], '文件已保存。'))
        self.add('ACCEPTED', 'ROLLING_BACK', at=3)
        self.assertIsNone(self.tasks.hint(['chat'], '這次變更的結果還沒確認。'))
        self.add('RUNNING', at=4)
        self.assertIsNone(self.tasks.hint(['chat'], '正在執行測試。'))
        self.assertEqual(self.tasks.hint(['chat'], '文件已保存。'), '正在執行')


class ReviewHintTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE tasks (id TEXT PRIMARY KEY, session TEXT, body TEXT)')
        self.review = {'status': 'REVIEW', 'approval_version': 2, 'candidate_fingerprint': 'latest',
                       'allowed_commands': [{'id': 'test', 'argv': ['private-command']}, {'id': 'lint'}]}
        self.test_ok = {'id': 'test', 'version': 2, 'fingerprint': 'latest', 'exit_code': 0}
        self.lint_ok = dict(self.test_ok, id='lint')

    def put(self, key, task, session=None):
        self.db.execute('INSERT INTO tasks VALUES (?,?,?)', (key, session or key, json.dumps(task)))

    def load(self, *sessions):
        latest = LatestTasks()
        rows = list(task_rows(self.db, sessions))
        for sid, path, *progress in rows:
            latest.add(sid, *progress)
        return latest, rows

    def test_only_current_approved_results_count(self):
        failed = dict(self.lint_ok, exit_code=1)
        cases = {
            'empty': ([], '最新修改待驗證'),
            'partial': ([self.test_ok], '最新修改待驗證'),
            'old-version': ([self.test_ok, dict(self.lint_ok, version=1)], '最新修改待驗證'),
            'old-files': ([self.test_ok, dict(failed, fingerprint='old')], '最新修改待驗證'),
            'other-id': ([self.test_ok, dict(failed, id='other')], '最新修改待驗證'),
            'failed': ([failed], '檢查未通過'),
            'later-failure': ([self.test_ok, self.lint_ok, failed], '檢查未通過'),
            'passed': ([failed, self.test_ok, self.lint_ok, dict(failed, version=1)], '等你確認修改'),
        }
        for key, (checks, _) in cases.items():
            self.put(key, dict(self.review, checks=checks))
        latest, _ = self.load(*cases)
        for key, (_, expected) in cases.items():
            with self.subTest(key=key):
                self.assertEqual(latest.hint([key], ''), expected)
                self.assertIsNone(latest.hint([key], f' {expected}。 '))
        self.assertEqual(latest.hint(['partial'], '等你確認修改。'), '最新修改待驗證')

    def test_unknown_beats_failure_and_preserves_card_notice(self):
        for index, code in enumerate((None, False, True, '0', 0.0)):
            with self.subTest(code=code):
                key = str(index)
                task = dict(self.review, checks=[dict(self.test_ok, exit_code=code),
                                                 dict(self.lint_ok, exit_code=3)])
                self.put(key, task)
                latest, _ = self.load(key)
                self.assertEqual(latest.hint([key], ''), '檢查結果待核對')
                self.assertEqual(check_progress(task), ({'passed': 0, 'required': 2},
                    '最新版本：0/2 項檢查通過，1 項缺少有效結果，1 項失敗。請先核對執行紀錄，結果確認前不要重送。'))

    def test_only_final_development_reviews_project_checks(self):
        plan = {'stages': [{}, {}]}
        cases = {
            'legacy': {'status': 'REVIEW'},
            'none': dict(self.review, allowed_commands=[]),
            'general': dict(self.review, workspace_mode='general'),
            'document': dict(self.review, completion={'source_apply_required': False}),
            'manual': dict(self.review, locked_spec={'acceptance': [{'type': 'manual_review'}]}),
            'intermediate': dict(self.review, locked_spec=plan, stage_index=0),
            'running': dict(self.review, status='RUNNING'),
            'receipt': dict(self.review, integration={'status': 'APPLIED'}),
        }
        for key, task in cases.items():
            self.put(key, task)
        latest, rows = self.load(*cases)
        for row in rows:
            with self.subTest(key=row[0]):
                self.assertIsNone(row[-1])
                expected = {'running': '正在執行', 'receipt': '已套回本機'}.get(row[0], '等你確認修改')
                self.assertEqual(latest.hint([row[0]], ''), expected)
        self.put('final', dict(self.review, locked_spec=plan, stage_index=1))
        self.put('known', {'status': 'REVIEW', 'allowed_commands': [{'id': 'test'}]})
        latest, _ = self.load('final', 'known')
        for key in ('final', 'known'):
            self.assertEqual(latest.hint([key], ''), '最新修改待驗證')

    def test_batch_excludes_private_fields_and_superseded_checks(self):
        review = dict(self.review, updated_at=10, diff='private-diff',
                      checks=[dict(self.test_ok, exit_code=1, stdout='private-out', stderr='private-err')])
        self.put('z', review, session='before')
        self.put('a', review, session='before')
        self.put('other', review)
        latest, rows = self.load('before')
        self.assertEqual(len(rows), 2)
        self.assertIsNone(rows[0][-1])  # Original id order; the higher rowid wins the hint.
        self.assertNotIn('private-', repr(rows))
        self.assertEqual(latest.hint(['before', 'current'], ''), '檢查未通過')
        self.put('current', dict(review, integration={'status': 'APPLIED'}))
        latest, _ = self.load('before', 'current')
        self.assertEqual(latest.hint(['current', 'before'], ''), '已套回本機')
        latest.add('before', 11, 5, 'REVIEW', None, None, False)
        self.assertEqual(latest.hint(['before', 'current'], ''), '等你確認修改')


if __name__ == '__main__':
    unittest.main()
