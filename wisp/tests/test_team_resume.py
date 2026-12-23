"""A checkpoint never turns a cancellation or an unknown dispatch into permission."""
import copy
from pathlib import Path
import sys
from types import ModuleType
import unittest

pkg = ModuleType('_resume_guard_tests')
pkg.__path__ = [str(Path(__file__).resolve().parents[1] / 'extensions' / 'core')]
sys.modules[pkg.__name__] = pkg
from _resume_guard_tests import team_resume


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.row = dict(approval_version=1, status='PROCESS_TERMINATED',
                        process_status='PROCESS_TERMINATED', seconds_used=64, requests_used=2,
                        limits=dict(max_seconds=1200, max_requests=5), project_plan={'indexed': 8},
                        team=dict(version=1, state='running', interrupted=True),
                        requests=[dict(status='completed'), dict(status='completed')],
                        _team_auth=dict(scope='a'*64, progress={'received': 1}))

    def test_only_a_known_interruption_or_quota_pause(self):
        self.assertTrue(team_resume.eligible(self.row))
        self.row['team'].pop('interrupted')
        self.assertFalse(team_resume.eligible(self.row))
        self.row.update(status='FAILED', error='TEAM_NO_QUOTA')
        self.row['team']['state'] = 'stopped'
        self.assertTrue(team_resume.eligible(self.row))
        self.row.update(error='TEAM_TEST_FAILED')
        self.assertFalse(team_resume.eligible(self.row))

    def test_no_permission_from_unknown_result_or_unused_budget_alone(self):
        before = copy.deepcopy(self.row)
        for status in ('RUNNING', 'TERMINATION_UNKNOWN', 'CANCEL_REQUESTED',
                       'ACCEPTED', 'REVIEW', 'WAITING_APPROVAL'):
            self.assertFalse(team_resume.eligible(dict(self.row, status=status)))
        for state in ('reserved', 'inflight', 'unknown', 'failed', 'cancelled'):
            row = copy.deepcopy(self.row)
            row['requests'][0]['status'] = state
            self.assertFalse(team_resume.eligible(row))
        self.assertEqual(self.row, before)

    def test_exhaustion_missing_evidence_and_stale_versions(self):
        for delta in (dict(approval_version=2), dict(_team_auth={}), dict(project_plan=None),
                      dict(seconds_used=1200), dict(requests_used=5), dict(requests=[]),
                      dict(process_status='TERMINATION_UNKNOWN')):
            self.assertFalse(team_resume.eligible({**self.row, **delta}))
        self.assertFalse(team_resume.eligible({}))


if __name__ == '__main__':
    unittest.main()
