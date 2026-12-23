"""Private progress must agree with the original task and paid requests."""
import copy
from pathlib import Path
import sys
from types import ModuleType
import unittest

pkg = ModuleType('_progress_tests')
pkg.__path__ = [str(Path(__file__).resolve().parents[1] / 'extensions' / 'core')]
sys.modules[pkg.__name__] = pkg
from _progress_tests import team_progress as progress, workspace as ws


class Progress(unittest.TestCase):
    def setUp(self):
        self.files = {'a.py': 'x=1\n', 'b.py': 'y=0\n', 'test_sum.py': 'assert True\n'}
        self.t = {
            'objective_id': '9'*32, 'session_id': 'chat', 'approval_version': 1,
            '_team_auth': {'scope': '7'*64},
            'allowed_paths': ['a.py', 'b.py'],
            'baseline': dict(self.files, **{'a.py': 'x=0\n'}),
            'requests_used': 2, 'limits': {'max_requests': 6, 'max_seconds': 1200},
            'requests': [
                dict(id='1'*32, version=1, phase='plan', part=None, service='codex', status='completed'),
                dict(id='2'*32, version=1, phase='work', part=0, service='gemini', status='completed')],
            'project_plan': {'dependencies': {'a.py': [], 'b.py': ['a.py']}, 'regression': None},
            'team': {'version': 1, 'state': 'running',
                     'planner': dict(job='1'*32, service='codex', state='received'),
                     'parts': [dict(work='implementation', paths=['a.py'], goal='change x',
                                    job='2'*32, service='gemini', state='received',
                                    patch=ws.fingerprint({'a.py': self.files['a.py']})),
                               dict(work='implementation', paths=['b.py'], goal='change y')]}
        }

    def saved(self):
        progress.save_part(self.t, 0, self.files)
        self.assertIn('progress', self.t['_team_auth'])
        self.assertNotIn('x=1', str(self.t['team']))
        self.assertEqual(self.t['baseline']['a.py'], 'x=0\n')
        return copy.deepcopy(self.t)

    def test_restore_only_verified_prefix_and_preserve_complete_snapshot(self):
        t = self.saved()
        restored, n = progress.restore(t)
        self.assertEqual(n, 1)
        self.assertEqual(restored, self.files)
        restored['a.py'] = 'not shared'
        self.assertEqual(progress.restore(t), (self.files, 1))
        t['requests'].append(dict(id='3'*32, version=1, phase='work', part=1, service='codex', status='completed'))
        t['requests_used'] += 1
        after = dict(self.files, **{'b.py': 'y=2\n'})
        t['team']['parts'][1].update(job='3'*32, service='codex', state='received',
                                     patch=ws.fingerprint({'b.py': 'y=2\n'}))
        progress.save_part(t, 1, after)
        self.assertEqual(progress.restore(t), (after, 2))

    def test_refuse_drift_or_incomplete_receipts(self):
        good = self.saved()
        for change in (
            lambda t: t.update(approval_version=2),
            lambda t: t.update(objective_id='a'*32),
            lambda t: t['_team_auth'].update(scope='a'*64),
            lambda t: t['_team_auth'].pop('progress'),
            lambda t: t['team']['parts'][0].update(patch='0'*64),
            lambda t: t['team']['parts'][1].update(paths=['test_sum.py']),
            lambda t: t['requests'][1].update(id='8'*32),
            lambda t: t['requests'][1].update(part=1),
            lambda t: t['requests'][1].update(service='codex'),
            lambda t: t['requests'][0].update(status='unknown'),
            lambda t: t['baseline'].update({'test_sum.py': 'changed'}),
        ):
            t = copy.deepcopy(good)
            change(t)
            with self.assertRaises(ValueError):
                progress.restore(t)

    def test_never_resume_an_uncertain_or_unrecorded_delivery(self):
        good = self.saved()
        for status in ('reserved', 'inflight', 'unknown', 'completed', 'failed'):
            t = copy.deepcopy(good)
            t['requests'].append(dict(id='4'*32, version=1, phase='work', part=1,
                                      service='codex', status=status))
            t['requests_used'] += 1
            with self.assertRaises(ValueError):
                progress.restore(t)

    def test_no_extra_edits_or_false_checkpoint(self):
        for changes in ({'a.py': 'different'}, {'b.py': 'y=1'}, {'other.py': 'x=1'},
                        {'test_sum.py': 'pass'}):
            with self.assertRaises(ValueError):
                progress.save_part(copy.deepcopy(self.t), 0, {**self.files, **changes})


if __name__ == '__main__':
    unittest.main()
