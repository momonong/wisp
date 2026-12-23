"""Run with python3 -B wisp/tests/test_conversation_progress_goal.py."""

import json
from pathlib import Path
import sqlite3
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'extensions'))
from core.conversation_progress import LatestTasks, task_rows


class TeamProgressHintTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE tasks (id TEXT PRIMARY KEY, session TEXT, body TEXT)')

    def put(self, key, task, session=None):
        self.db.execute('INSERT INTO tasks VALUES (?,?,?)', (key, session or key, json.dumps(task)))

    def load(self, *sessions):
        latest = LatestTasks()
        rows = list(task_rows(self.db, sessions))
        for sid, path, *progress in rows:
            latest.add(sid, *progress)
        return latest, rows

    def test_team_quota_stopped_failed_hint(self):
        cases = {
            'top-error': ({'status': 'FAILED', 'error': 'TEAM_NO_QUOTA',
                           'team': {'state': 'stopped'}}, '訂閱額度不足，請查看原卡'),
            'team-error': ({'status': 'FAILED', 'error': 'TEAM_NO_QUOTA',
                            'team': {'state': 'stopped', 'error': 'OTHER'}},
                           '訂閱額度不足，請查看原卡'),
            'old-top-error': ({'status': 'FAILED', 'error_code': 'TEAM_NO_QUOTA',
                               'team': {'status': 'stopped'}}, '未完成'),
            'old-team-error': ({'status': 'FAILED',
                                'team': {'status': 'stopped', 'error_code': 'TEAM_NO_QUOTA'}}, '未完成'),
            'error-code-only': ({'status': 'FAILED', 'error_code': 'TEAM_NO_QUOTA',
                                 'team': {'state': 'stopped'}}, '未完成'),
            'team-status-only': ({'status': 'FAILED', 'error': 'TEAM_NO_QUOTA',
                                  'team': {'status': 'stopped'}}, '未完成'),
            'team-error-only': ({'status': 'FAILED',
                                 'team': {'state': 'stopped', 'error': 'TEAM_NO_QUOTA'}}, '未完成'),
            'not-stopped': ({'status': 'FAILED', 'error': 'TEAM_NO_QUOTA',
                             'team': {'state': 'running', 'error': 'TEAM_NO_QUOTA'}}, '未完成'),
            'no-code': ({'status': 'FAILED', 'team': {'state': 'stopped'}}, '未完成'),
            'other-code': ({'status': 'FAILED', 'error': 'OTHER',
                            'team': {'state': 'stopped', 'error': 'OTHER'}}, '未完成'),
            'no-team': ({'status': 'FAILED', 'error': 'TEAM_NO_QUOTA'}, '未完成'),
            'null-team': ({'status': 'FAILED', 'error': 'TEAM_NO_QUOTA', 'team': None}, '未完成'),
            'list-team': ({'status': 'FAILED', 'error': 'TEAM_NO_QUOTA', 'team': []}, '未完成'),
            'wrong-status': ({'status': 'RUNNING', 'error': 'TEAM_NO_QUOTA',
                              'team': {'state': 'stopped', 'error': 'TEAM_NO_QUOTA'}}, '正在執行'),
        }
        for key, (task, _) in cases.items():
            self.put(key, task)
        latest, _ = self.load(*cases)
        for key, (_, expected) in cases.items():
            with self.subTest(key=key):
                self.assertEqual(latest.hint([key], ''), expected)
                self.assertIsNone(latest.hint([key], f' {expected}。 '))
        self.assertEqual(latest.hint(['top-error'], '未完成。'), '訂閱額度不足，請查看原卡')

    def test_team_process_terminated_requires_boolean_true_interrupted(self):
        cases = {
            'interrupted-true': ({'status': 'PROCESS_TERMINATED', 'team': {'interrupted': True}},
                                 '分工已中斷，請查看原卡'),
            'interrupted-stopped': ({'status': 'PROCESS_TERMINATED',
                                     'team': {'status': 'stopped', 'interrupted': True}},
                                    '分工已中斷，請查看原卡'),
            'interrupted-false': ({'status': 'PROCESS_TERMINATED', 'team': {'interrupted': False}}, '已停止'),
            'interrupted-int': ({'status': 'PROCESS_TERMINATED', 'team': {'interrupted': 1}}, '已停止'),
            'interrupted-str': ({'status': 'PROCESS_TERMINATED', 'team': {'interrupted': 'true'}}, '已停止'),
            'interrupted-none': ({'status': 'PROCESS_TERMINATED', 'team': {'interrupted': None}}, '已停止'),
            'interrupted-missing': ({'status': 'PROCESS_TERMINATED', 'team': {}}, '已停止'),
            'no-team': ({'status': 'PROCESS_TERMINATED', 'interrupted': True}, '已停止'),
            'non-object-team': ({'status': 'PROCESS_TERMINATED', 'interrupted': True, 'team': True}, '已停止'),
            'running-interrupted': ({'status': 'RUNNING', 'team': {'interrupted': True}}, '正在執行'),
        }
        for key, (task, _) in cases.items():
            self.put(key, task)
        latest, _ = self.load(*cases)
        for key, (_, expected) in cases.items():
            with self.subTest(key=key):
                self.assertEqual(latest.hint([key], ''), expected)
                self.assertIsNone(latest.hint([key], f'{expected}。'))
        self.assertEqual(latest.hint(['interrupted-true'], '已停止。'), '分工已中斷，請查看原卡')

    def test_team_termination_unknown_priority_and_object_guard(self):
        cases = {
            'empty-obj': ({'status': 'TERMINATION_UNKNOWN', 'team': {}}, '執行結果待確認，勿重送'),
            'beats-other-flags': ({'status': 'TERMINATION_UNKNOWN', 'error_code': 'TEAM_NO_QUOTA',
                                   'team': {'status': 'stopped', 'error_code': 'TEAM_NO_QUOTA',
                                            'interrupted': True}}, '執行結果待確認，勿重送'),
            'no-team': ({'status': 'TERMINATION_UNKNOWN'}, '執行結果待確認'),
            'null-team': ({'status': 'TERMINATION_UNKNOWN', 'team': None}, '執行結果待確認'),
            'bool-team': ({'status': 'TERMINATION_UNKNOWN', 'team': True}, '執行結果待確認'),
            'list-team': ({'status': 'TERMINATION_UNKNOWN', 'team': []}, '執行結果待確認'),
            'str-team': ({'status': 'TERMINATION_UNKNOWN', 'team': 'team'}, '執行結果待確認'),
            'int-team': ({'status': 'TERMINATION_UNKNOWN', 'team': 1}, '執行結果待確認'),
        }
        for key, (task, _) in cases.items():
            self.put(key, task)
        latest, _ = self.load(*cases)
        for key, (_, expected) in cases.items():
            with self.subTest(key=key):
                self.assertEqual(latest.hint([key], ''), expected)
                self.assertIsNone(latest.hint([key], f'{expected}。'))
        self.assertEqual(latest.hint(['empty-obj'], '執行結果待確認。'), '執行結果待確認，勿重送')

    def test_preserves_receipt_and_review_priority_for_team_tasks(self):
        review = {'status': 'REVIEW', 'approval_version': 2, 'candidate_fingerprint': 'latest',
                  'allowed_commands': [{'id': 'test'}], 'checks': [], 'team': {'status': 'completed'}}
        cases = {
            'applied': ({'status': 'TERMINATION_UNKNOWN', 'team': {},
                         'integration': {'status': 'APPLIED'}}, '已套回本機'),
            'conflict': ({'status': 'TERMINATION_UNKNOWN', 'team': {},
                          'integration': {'status': 'RECOVERY_REQUIRED'}}, '待核對衝突'),
            'unknown-receipt': ({'status': 'TERMINATION_UNKNOWN', 'team': {},
                                 'integration': {'status': 'unknown-receipt'}}, None),
            'reverted': ({'status': 'FAILED', 'error_code': 'TEAM_NO_QUOTA',
                          'team': {'status': 'stopped', 'error_code': 'TEAM_NO_QUOTA'},
                          'integration': {'status': 'ROLLED_BACK'}}, '已撤回'),
            'applying': ({'status': 'PROCESS_TERMINATED', 'team': {'interrupted': True},
                          'integration': {'status': 'APPLYING'}}, '套回結果待確認'),
            'review-pending': (review, '最新修改待驗證'),
            'review-passed': (dict(review, checks=[{'id': 'test', 'version': 2,
                                                    'fingerprint': 'latest', 'exit_code': 0}]),
                              '等你確認修改'),
        }
        for key, (task, _) in cases.items():
            self.put(key, task)
        latest, _ = self.load(*cases)
        for key, (_, expected) in cases.items():
            with self.subTest(key=key):
                self.assertEqual(latest.hint([key], ''), expected)

    def test_batch_excludes_private_team_fields_and_superseded_rows(self):
        older = {
            'status': 'TERMINATION_UNKNOWN',
            'updated_at': 10,
            'diff': 'private-diff',
            'error': 'private-error',
            'team': {
                'status': 'stopped',
                'interrupted': True,
                'brief': 'private-brief',
                'prompt': 'private-prompt',
                'workers': [{'log': 'private-log'}],
            },
        }
        newer = {
            'status': 'PROCESS_TERMINATED',
            'updated_at': 10,
            'diff': 'private-diff',
            'team': {
                'interrupted': True,
                'brief': 'private-brief',
                'prompt': 'private-prompt',
                'workers': [{'log': 'private-log'}],
            },
        }
        quota = {
            'status': 'FAILED',
            'updated_at': 10,
            'error': 'TEAM_NO_QUOTA',
            'team': {
                'state': 'stopped',
                'error': 'private-error',
                'prompt': 'private-prompt',
            },
        }
        self.put('z', older, session='before')
        self.put('a', newer, session='before')
        self.put('quota', quota)
        self.put('unknown', older)
        latest, rows = self.load('before')
        self.assertEqual(len(rows), 2)
        self.assertEqual(len(rows[0]), 9)
        self.assertEqual(len(rows[1]), 9)
        self.assertIsNone(rows[0][-1])  # Original id order; the higher rowid wins the hint.
        self.assertNotIn('private-', repr(rows))
        self.assertEqual(latest.hint(['before', 'current'], ''), '分工已中斷，請查看原卡')
        extra_latest, extra_rows = self.load('quota', 'unknown')
        self.assertNotIn('private-', repr(extra_rows))
        self.assertEqual(extra_latest.hint(['quota'], ''), '訂閱額度不足，請查看原卡')
        self.assertEqual(extra_latest.hint(['unknown'], ''), '執行結果待確認，勿重送')
        self.put('current', dict(newer, integration={'status': 'APPLIED'}))
        latest, _ = self.load('before', 'current')
        self.assertEqual(latest.hint(['current', 'before'], ''), '已套回本機')
        latest.add('before', 11, 5, 'TERMINATION_UNKNOWN', None, None, False)
        self.assertEqual(latest.hint(['before', 'current'], ''), '執行結果待確認')


if __name__ == '__main__':
    unittest.main()
