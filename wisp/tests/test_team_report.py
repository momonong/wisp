"""Operator-owned acceptance for Wisp's joint-development receipt."""
import sys
import types
import unittest
from pathlib import Path

package = types.ModuleType('_wisp_receipt')
package.__path__ = [str(Path(__file__).resolve().parents[1]/'extensions'/'core')]
sys.modules[package.__name__] = package
from _wisp_receipt.team_evidence import verified
from _wisp_receipt.team_summary import brief


def ready():
    digest = 'a'*64
    task = dict(status='REVIEW', approval_version=1, candidate_fingerprint=digest,
                allowed_paths=['one.py', 'two.py'], allowed_commands=[dict(id='unit', argv=['python3','tests.py'])],
                team=dict(state='verified', version=1, fingerprint=digest, parts=[
                    dict(state='received', paths=['one.py'], service='codex'),
                    dict(state='received', paths=['two.py'], service='gemini',
                         results=[dict(id='unit', exit_code=0, fingerprint=digest)])]),
                checks=[dict(id='unit', version=1, exit_code=0, fingerprint=digest)])
    return task


class EvidenceTests(unittest.TestCase):

    def test_repair_history_must_lead_to_verified_version(self):
        # 協作摘要要說明修正次數。驗收要確認修正前後指紋連續並接到最後重驗。
        t = ready()
        first = dict(state='received', before='b'*64, after='c'*64)
        last = dict(state='received', before='c'*64, after='a'*64)
        t['team']['repairs'] = [first, last]
        self.assertTrue(verified(t))
        self.assertIn('修正 2 次', brief(t))
        for rows in [[dict(first, state='running'), last], [dict(first, before=[]), last],
                     [dict(first, before='bad'), last], [dict(first, after='e'*64), last],
                     [dict(first, before=first['after']), last], [dict(first, before='a'*64), last],
                     [first, dict(last, after='f'*64)], [None], {}, None]:
            with self.subTest(rows=rows):
                t['team']['repairs'] = rows
                self.assertFalse(verified(t))
                self.assertNotIn('通過', brief(t))

    def test_running_repair_is_not_a_pass(self):
        t = ready()
        t.update(status='RUNNING')
        t['team'].update(state='running', repairs=[dict(state='running', before='b'*64)])
        self.assertIn('第 1 次修正', brief(t))
        self.assertNotIn('通過', brief(t))

    def test_complete(self):
        t = ready()
        self.assertTrue(verified(t))
        line = brief(t)
        self.assertIn('Codex', line)
        self.assertIn('Gemini', line)
        self.assertIn('2 個檔案', line)
        self.assertIn('1 項', line)
        self.assertIn('檢閱', line)
        self.assertNotIn('已套回', line)
        self.assertNotIn('one.py', line)
        self.assertLessEqual(len(line), 100)
        t.update(status='ACCEPTED')
        self.assertTrue(verified(t))

    def test_use_the_integration_receipt_not_a_status_string(self):
        t = ready()
        t['status'] = 'APPLIED'
        self.assertNotIn('已套回', brief(t))
        t['status'] = 'ACCEPTED'
        for state, expected in [('APPLIED', '已套回'), ('ROLLED_BACK', '已撤回'),
                                ('RECOVERY_REQUIRED', '需核對')]:
            t['integration'] = {'status':state}
            self.assertIn(expected, brief(t))

    def test_stops_explain_the_reason_without_echoing_errors(self):
        t = ready()
        t.update(status='FAILED')
        t['team'].update(state='stopped')
        for code, label in [('TEAM_NO_QUOTA', '額度'), ('TEAM_TEST_FAILED', '測試'),
                            ('TEAM_INVALID_TOOLS', '修改'), ('TEAM_CANDIDATE_CHANGED', '版本'),
                            ('TEAM_PRIVATE_CONTENT', '敏感'), ('TEAM_CONTEXT_LIMIT', '範圍')]:
            line = brief(dict(t, error=code))
            self.assertIn(label, line)
            self.assertIn('停止', line)
            self.assertNotIn(code, line)
            self.assertNotIn('通過', line)
            self.assertLessEqual(len(line), 100)
        for error in ['PRIVATE', {}, [], None]:
            self.assertNotIn('PRIVATE', brief(dict(t, error=error)))
        t['team'].update(state='unknown')
        self.assertIn('勿重送', brief(dict(t, error='TEAM_TEST_FAILED')))

    def test_running_counts_only_received_and_bad_receipts_never_claim_apply(self):
        t = ready()
        t.update(status='ACCEPTED')
        for value in [[], {}, 'other']:
            self.assertNotIn('已套回', brief(dict(t, integration={'status':value})))
        t.update(status='RUNNING')
        t['team'].update(state='running')
        t['team']['parts'][1]['state']='running'
        self.assertIn('已收回 1/2', brief(t))
        for parts in [[], {}, [None], None]:
            t['team'].update(parts=parts)
            self.assertIn('進行中', brief(t))

    def test_no_false_pass(self):
        for change in [
            lambda t: t.update(approval_version=2),
            lambda t: t.update(candidate_fingerprint='b'*64),
            lambda t: t.update(allowed_paths=['one.py']),
            lambda t: t['team']['parts'][1].update(paths=['one.py']),
            lambda t: t['team']['parts'][0].update(state='running'),
            lambda t: t['team']['parts'][0].update(service='other'),
            lambda t: t.update(allowed_commands=[]),
            lambda t: t['checks'].append(dict(t['checks'][0])),
            lambda t: t['checks'][0].update(exit_code=False),
            lambda t: t['checks'][0].update(version=3),
            lambda t: t['checks'][0].update(fingerprint='0'*64),
            lambda t: t['team']['parts'][-1].update(results=[]),
            lambda t: t['team']['parts'][-1]['results'][0].update(exit_code=1),
            lambda t: t['team']['parts'][-1]['results'][0].update(fingerprint='c'*64),
        ]:
            t = ready()
            change(t)
            self.assertFalse(verified(t))
            self.assertNotIn('通過', brief(t))

    def test_status_and_privacy(self):
        t = ready()
        t['team']['parts'][1]['service']='codex'
        self.assertNotIn('Gemini', brief(t))
        t['team'].update(state='unknown')
        t.update(status='TERMINATION_UNKNOWN', objective='PRIVATE', summary='PRIVATE', error='PRIVATE')
        self.assertFalse(verified(t))
        self.assertIn('勿重送', brief(t))
        self.assertNotIn('PRIVATE', brief(t))
        t.update(status='FAILED')
        t['team'].update(state='stopped')
        self.assertIn('停止', brief(t))
        t.update(status='RUNNING')
        t['team'].update(state='running')
        self.assertIn('進行中', brief(t))
        self.assertFalse(verified({}))
        self.assertEqual(brief({}), '')


if __name__ == '__main__':
    unittest.main()
