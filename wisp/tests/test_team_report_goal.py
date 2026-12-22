"""Goal acceptance tests for planning status in team summary."""

import sys
import types
import unittest
from pathlib import Path

if '_wisp_receipt' not in sys.modules:
    package = types.ModuleType('_wisp_receipt')
    package.__path__ = [str(Path(__file__).resolve().parents[1] / 'extensions' / 'core')]
    sys.modules[package.__name__] = package
from _wisp_receipt.team_summary import brief


def planning_task(planner, parts=None, status='RUNNING', team_state='running'):
    team = dict(state=team_state, planner=planner)
    if parts is not None:
        team['parts'] = parts
    return dict(
        status=status,
        approval_version=1,
        allowed_paths=['one.py', 'two.py'],
        allowed_commands=[dict(id='unit', argv=['python3', 'tests.py'])],
        team=team,
    )


def unreceived_parts():
    return [
        dict(state='running', paths=['one.py'], service='codex'),
        dict(state='pending', paths=['two.py'], service='gemini'),
    ]


class PlanningSummaryTests(unittest.TestCase):

    def test_planning_shows_service_instead_of_zero_received_progress(self):
        for service, expected, other in [
            ('codex', 'Codex', 'Gemini'),
            ('gemini', 'Gemini', 'Codex'),
        ]:
            for parts in (unreceived_parts(), [], None):
                with self.subTest(service=service, parts=parts):
                    line = brief(planning_task(dict(state='running', service=service), parts=parts))
                    self.assertIn('正在規劃', line)
                    self.assertIn(expected, line)
                    self.assertNotIn(other, line)
                    self.assertNotIn('已收回', line)
                    self.assertNotIn('0/2', line)
                    self.assertNotIn('通過', line)
                    self.assertLessEqual(len(line), 100)

    def test_planning_hides_unknown_service_values(self):
        for service in ['PRIVATE', '', None, [], {}]:
            with self.subTest(service=service):
                line = brief(planning_task(dict(state='running', service=service), parts=unreceived_parts()))
                self.assertIn('正在規劃', line)
                self.assertNotIn('PRIVATE', line)
                self.assertNotIn('Codex', line)
                self.assertNotIn('Gemini', line)
                self.assertNotIn('已收回', line)
                self.assertNotIn('0/2', line)
                self.assertNotIn('通過', line)
                self.assertLessEqual(len(line), 100)

    def test_completed_or_absent_planner_uses_existing_running_progress(self):
        line = brief(planning_task(dict(state='received', service='codex'), parts=unreceived_parts()))
        self.assertIn('已收回 0/2', line)
        self.assertNotIn('正在規劃', line)

        parts_one = [
            dict(state='received', paths=['one.py'], service='codex'),
            dict(state='running', paths=['two.py'], service='gemini'),
        ]
        for planner in [dict(state='received', service='gemini'), None, {}, [], 'running']:
            with self.subTest(planner=planner):
                line = brief(planning_task(planner, parts=parts_one))
                self.assertIn('已收回 1/2', line)
                self.assertNotIn('正在規劃', line)

        parts_all = [
            dict(state='received', paths=['one.py'], service='codex'),
            dict(state='received', paths=['two.py'], service='gemini'),
        ]
        line = brief(planning_task(dict(state='received', service='codex'), parts=parts_all))
        self.assertIn('已收回全部修改', line)
        self.assertNotIn('正在規劃', line)

        repairing = planning_task(dict(state='received', service='codex'), parts=parts_all)
        repairing['team']['repairs'] = [dict(state='running', before='b' * 64)]
        line = brief(repairing)
        self.assertIn('第 1 次修正', line)
        self.assertNotIn('正在規劃', line)
        self.assertNotIn('通過', line)

    def test_unknown_and_stopped_states_keep_priority_over_planning(self):
        for status, team_state, service in [
            ('TERMINATION_UNKNOWN', 'running', 'codex'),
            ('RUNNING', 'unknown', 'gemini'),
            ('TERMINATION_UNKNOWN', 'unknown', 'PRIVATE'),
        ]:
            with self.subTest(status=status, team_state=team_state):
                line = brief(planning_task(
                    dict(state='running', service=service),
                    parts=unreceived_parts(),
                    status=status,
                    team_state=team_state,
                ))
                self.assertIn('勿重送', line)
                self.assertNotIn('正在規劃', line)
                self.assertNotIn('已收回', line)
                self.assertNotIn('PRIVATE', line)

        stopped = planning_task(
            dict(state='running', service='codex'),
            parts=unreceived_parts(),
            status='FAILED',
            team_state='stopped',
        )
        stopped['error'] = 'TEAM_PLAN_INVALID'
        line = brief(stopped)
        self.assertIn('停止', line)
        self.assertNotIn('正在規劃', line)
        self.assertNotIn('TEAM_PLAN_INVALID', line)


if __name__ == '__main__':
    unittest.main()
