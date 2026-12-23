"""Goal acceptance tests for batch, worker, resuming, and repair team summaries."""

import sys
import types
import unittest
from pathlib import Path

if '_wisp_receipt' not in sys.modules:
    package = types.ModuleType('_wisp_receipt')
    package.__path__ = [str(Path(__file__).resolve().parents[1] / 'extensions' / 'core')]
    sys.modules[package.__name__] = package
from _wisp_receipt.team_summary import brief


def make_task(
    parts=None,
    *,
    batches=None,
    repairs=None,
    planner=None,
    status='RUNNING',
    team_state='running',
    error=None,
):
    team = dict(state=team_state)
    if parts is not None:
        team['parts'] = parts
    if batches is not None:
        team['batches'] = batches
    if repairs is not None:
        team['repairs'] = repairs
    if planner is not None:
        team['planner'] = planner
    count = len(parts) if isinstance(parts, list) and parts else 1
    task = dict(
        status=status,
        approval_version=1,
        allowed_paths=[f'secret/mod_{i}.py' for i in range(count)],
        allowed_commands=[dict(id='unit', argv=['python3', 'tests.py'])],
        objective='PRIVATE_OBJECTIVE',
        summary='PRIVATE_SUMMARY',
        team=team,
    )
    if error is not None:
        task['error'] = error
    return task


def part(state, service='codex', work='implementation', index=0):
    return dict(
        state=state,
        service=service,
        work=work,
        paths=[f'secret/mod_{index}.py'],
    )


class RunningBatchSummaryTests(unittest.TestCase):

    def _assert_safe_line(self, line):
        self.assertIsInstance(line, str)
        self.assertTrue(line)
        self.assertNotIn('\n', line)
        self.assertNotIn('\r', line)
        self.assertLessEqual(len(line), 100)
        self.assertNotIn('PRIVATE', line)
        self.assertNotIn('secret/', line)

    def test_example_batch_progress_and_running_implementation_worker(self):
        parts = [
            part('received', 'codex', 'implementation', 0),
            part('received', 'codex', 'test', 1),
            part('running', 'gemini', 'implementation', 2),
            part('pending', 'codex', 'test', 3),
            part('pending', 'codex', 'implementation', 4),
            part('pending', 'gemini', 'test', 5),
        ]
        line = brief(make_task(parts, batches=[[0, 1], [2, 3], [4, 5]]))
        self._assert_safe_line(line)
        self.assertIn('第 2/3 批', line)
        self.assertIn('Gemini 正在實作', line)
        self.assertIn('2/6', line)
        self.assertNotIn('Codex', line)
        self.assertNotIn('寫測試', line)
        self.assertNotIn('通過', line)

    def test_running_test_work_and_multiple_running_workers(self):
        test_parts = [
            part('running', 'codex', 'test', 0),
            part('pending', 'gemini', 'implementation', 1),
            part('pending', 'gemini', 'implementation', 2),
        ]
        line = brief(make_task(test_parts, batches=[[0], [1, 2]]))
        self._assert_safe_line(line)
        self.assertIn('第 1/2 批', line)
        self.assertIn('Codex', line)
        self.assertIn('寫測試', line)
        self.assertIn('0/3', line)
        self.assertNotIn('Gemini', line)
        self.assertNotIn('實作', line)
        self.assertNotIn('通過', line)

        parallel_parts = [
            part('received', 'codex', 'test', 0),
            part('running', 'codex', 'implementation', 1),
            part('running', 'gemini', 'test', 2),
        ]
        line = brief(make_task(parallel_parts, batches=[[0], [1, 2]]))
        self._assert_safe_line(line)
        self.assertIn('第 2/2 批', line)
        self.assertIn('Codex', line)
        self.assertIn('Gemini', line)
        self.assertIn('實作', line)
        self.assertIn('寫測試', line)
        self.assertIn('1/3', line)
        self.assertNotIn('通過', line)

    def test_counts_only_received_and_hides_workers_when_idle(self):
        parts = [
            part('received', 'codex', 'implementation', 0),
            part('done', 'gemini', 'test', 1),
            part('queued', 'codex', 'implementation', 2),
            part('pending', 'gemini', 'test', 3),
        ]
        line = brief(make_task(parts, batches=[[0, 1], [2, 3]]))
        self._assert_safe_line(line)
        self.assertIn('第 1/2 批', line)
        self.assertIn('1/4', line)
        self.assertNotIn('Codex', line)
        self.assertNotIn('Gemini', line)
        self.assertNotIn('實作', line)
        self.assertNotIn('寫測試', line)
        self.assertNotIn('全部', line)

        next_batch_idle = [
            part('received', 'codex', 'implementation', 0),
            part('received', 'gemini', 'test', 1),
            part('pending', 'codex', 'implementation', 2),
            part('pending', 'gemini', 'test', 3),
        ]
        line = brief(make_task(next_batch_idle, batches=[[0, 1], [2, 3]]))
        self._assert_safe_line(line)
        self.assertIn('第 2/2 批', line)
        self.assertIn('2/4', line)
        self.assertNotIn('Codex', line)
        self.assertNotIn('Gemini', line)
        self.assertNotIn('實作', line)
        self.assertNotIn('寫測試', line)

    def test_invalid_batches_hide_batch_number_conservatively(self):
        parts = [
            part('received', 'codex', 'implementation', 0),
            part('running', 'gemini', 'test', 1),
        ]
        bad_batches = [
            [[False], [True]],
            [[True]],
            [[1], [0]],
            [[1, 0]],
            [[0], [0, 1]],
            [[0]],
            [[0], [1], [2]],
            [[0], [], [1]],
            [],
            {},
            '01',
            [0, 1],
            [[0, '1']],
            [['PRIVATE'], [1]],
        ]
        for batches in bad_batches:
            with self.subTest(batches=batches):
                line = brief(make_task(parts, batches=batches))
                self._assert_safe_line(line)
                self.assertNotIn('批', line)
                self.assertIn('1/2', line)
                self.assertIn('Gemini', line)
                self.assertIn('寫測試', line)
                self.assertNotIn('Codex', line)
                self.assertNotIn('通過', line)

        for bad_parts in ([None], {}, 'PRIVATE'):
            with self.subTest(parts=bad_parts):
                line = brief(make_task(bad_parts, batches=[[0]]))
                self._assert_safe_line(line)
                self.assertIn('進行中', line)
                self.assertNotIn('批', line)
                self.assertNotIn('Codex', line)
                self.assertNotIn('Gemini', line)

    def test_malformed_running_work_or_service_never_guesses_or_leaks(self):
        for bad_work in ('PRIVATE', '', None, [], {}, 1, True):
            with self.subTest(work=bad_work):
                parts = [
                    part('received', 'gemini', 'test', 0),
                    part('running', 'codex', bad_work, 1),
                ]
                line = brief(make_task(parts, batches=[[0], [1]]))
                self._assert_safe_line(line)
                self.assertIn('第 2/2 批', line)
                self.assertIn('1/2', line)
                self.assertNotIn('實作', line)
                self.assertNotIn('寫測試', line)
                self.assertNotIn('Gemini', line)
                self.assertNotIn('通過', line)

        for bad_service in ('PRIVATE', '', None, [], {}):
            with self.subTest(service=bad_service):
                parts = [
                    part('received', 'codex', 'implementation', 0),
                    part('running', bad_service, 'implementation', 1),
                ]
                line = brief(make_task(parts, batches=[[0], [1]]))
                self._assert_safe_line(line)
                self.assertIn('第 2/2 批', line)
                self.assertIn('1/2', line)
                self.assertNotIn('Codex', line)
                self.assertNotIn('Gemini', line)
                self.assertNotIn('通過', line)

    def test_resuming_reports_continuing_original_task(self):
        idle_parts = [
            part('received', 'codex', 'implementation', 0),
            part('pending', 'gemini', 'test', 1),
        ]
        for parts, batches in ((None, None), (idle_parts, [[0], [1]])):
            with self.subTest(parts=parts):
                line = brief(make_task(parts, batches=batches, team_state='resuming'))
                self._assert_safe_line(line)
                self.assertIn('正在接續原任務', line)
                self.assertNotIn('Codex', line)
                self.assertNotIn('Gemini', line)
                self.assertNotIn('通過', line)

    def test_running_repair_reports_worker_and_round(self):
        done_parts = [
            part('received', 'codex', 'implementation', 0),
            part('received', 'gemini', 'test', 1),
        ]
        repairs = [
            dict(state='received', service='codex', before='b' * 64, after='c' * 64),
            dict(state='running', service='gemini', before='c' * 64),
        ]
        line = brief(make_task(done_parts, batches=[[0], [1]], repairs=repairs))
        self._assert_safe_line(line)
        self.assertIn('Gemini', line)
        self.assertIn('第 2 次修正', line)
        self.assertNotIn('Codex', line)
        self.assertNotIn('通過', line)

        first_repair = [dict(state='running', service='codex', before='b' * 64)]
        line = brief(make_task(done_parts, batches=[[0], [1]], repairs=first_repair))
        self._assert_safe_line(line)
        self.assertIn('Codex', line)
        self.assertIn('第 1 次修正', line)
        self.assertNotIn('Gemini', line)
        self.assertNotIn('通過', line)

        for bad_service in ('PRIVATE', '', None, [], {}):
            with self.subTest(service=bad_service):
                unknown_repair = [
                    dict(state='received', service='codex', before='b' * 64, after='c' * 64),
                    dict(state='running', service=bad_service, before='c' * 64),
                ]
                line = brief(make_task(done_parts, batches=[[0], [1]], repairs=unknown_repair))
                self._assert_safe_line(line)
                self.assertIn('第 2 次修正', line)
                self.assertNotIn('Codex', line)
                self.assertNotIn('Gemini', line)
                self.assertNotIn('通過', line)

    def test_unknown_verifying_planning_and_verified_keep_existing_semantics(self):
        active_parts = [
            part('received', 'codex', 'implementation', 0),
            part('running', 'gemini', 'implementation', 1),
        ]
        running_repairs = [dict(state='running', service='codex', before='b' * 64)]
        for status, team_state in [
            ('TERMINATION_UNKNOWN', 'running'),
            ('TERMINATION_UNKNOWN', 'resuming'),
            ('RUNNING', 'unknown'),
            ('UNKNOWN', 'resuming'),
        ]:
            with self.subTest(status=status, team_state=team_state):
                line = brief(make_task(
                    active_parts,
                    batches=[[0], [1]],
                    repairs=running_repairs,
                    status=status,
                    team_state=team_state,
                    error='PRIVATE_ERROR',
                ))
                self._assert_safe_line(line)
                self.assertIn('勿重送', line)
                self.assertNotIn('批', line)
                self.assertNotIn('實作', line)
                self.assertNotIn('次修正', line)
                self.assertNotIn('正在接續原任務', line)
                self.assertNotIn('通過', line)

        verifying_line = brief(make_task(
            active_parts,
            batches=[[0], [1]],
            status='VERIFYING',
            team_state='running',
        ))
        self._assert_safe_line(verifying_line)
        self.assertIn('重驗', verifying_line)
        self.assertNotIn('批', verifying_line)
        self.assertNotIn('通過', verifying_line)

        planning_line = brief(make_task(
            active_parts,
            batches=[[0], [1]],
            planner=dict(state='running', service='codex'),
        ))
        self._assert_safe_line(planning_line)
        self.assertIn('Codex', planning_line)
        self.assertIn('正在規劃', planning_line)
        self.assertNotIn('批', planning_line)
        self.assertNotIn('已收回', planning_line)
        self.assertNotIn('通過', planning_line)

        digest = 'a' * 64
        verified_task = dict(
            status='REVIEW',
            approval_version=1,
            candidate_fingerprint=digest,
            allowed_paths=['secret/one.py', 'secret/two.py'],
            allowed_commands=[dict(id='unit', argv=['python3', 'tests.py'])],
            objective='PRIVATE_OBJECTIVE',
            team=dict(
                state='verified',
                version=1,
                fingerprint=digest,
                batches=[[0], [1]],
                repairs=[dict(state='received', service='gemini', before='b' * 64, after=digest)],
                parts=[
                    dict(state='received', paths=['secret/one.py'], service='codex', work='implementation'),
                    dict(
                        state='received',
                        paths=['secret/two.py'],
                        service='gemini',
                        work='test',
                        results=[dict(id='unit', exit_code=0, fingerprint=digest)],
                    ),
                ],
            ),
            checks=[dict(id='unit', version=1, exit_code=0, fingerprint=digest)],
        )
        done_line = brief(verified_task)
        self._assert_safe_line(done_line)
        self.assertIn('Codex', done_line)
        self.assertIn('Gemini', done_line)
        self.assertIn('2 個檔案', done_line)
        self.assertIn('1 項', done_line)
        self.assertIn('修正 1 次', done_line)
        self.assertIn('通過', done_line)
        self.assertIn('檢閱', done_line)
        self.assertNotIn('進行中', done_line)
        self.assertNotIn('批', done_line)


if __name__ == '__main__':
    unittest.main()
