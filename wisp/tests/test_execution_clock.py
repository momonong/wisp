"""The persistent execution clock charges active segments, including interrupted ones."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from test_core import load_core


class ExecutionClockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.repo = root / 'repo'
        self.repo.mkdir()
        (self.repo / 'value.py').write_text('value = 0\n')
        self.Service = load_core()
        self.state = root / 'state'
        self.service = self.Service(self.state, launch=lambda _: None)
        self.clock = patch('time.time', return_value=1000)
        self.now = self.clock.start()
        self.addCleanup(self.clock.stop)
        t = self.service.propose('chat', self.repo, {'objective': 'Update value', 'allowed_paths': ['value.py'],
            'allowed_commands': [{'id': 'read', 'argv': ['python3', 'value.py']}],
            'provider': 'hermes-openai-api', 'model': 'test-model', 'limits': {'max_seconds': 600}})
        self.ident = t['objective_id']
        self.args = ('chat', self.ident, 1)

    def test_each_human_wait_freezes_then_only_new_active_segment_is_charged(self):
        self.now.return_value = 8200
        self.assertEqual(self.service.budget(self.ident, 1)['seconds_remaining'], 600)
        self.service.approve(*self.args)
        self.now.return_value += 12
        first = self.service.request_check(self.ident, 1, 'read')
        waiting = self.service.snapshot('chat', self.ident)
        self.assertEqual(waiting['seconds_used'], 12)
        self.assertIsNone(waiting['deadline'])
        self.now.return_value += 10800
        self.assertEqual(self.service.budget(self.ident, 1)['seconds_remaining'], 588)
        with self.assertRaisesRegex(ValueError, 'NOT_RUNNING'):
            self.service.reserve_request(self.ident, 1, 'forbidden')
        self.service.decide_check(*self.args, first['id'], True)
        self.now.return_value += 7
        second = self.service.request_check(self.ident, 1, 'read')
        self.now.return_value += 9000
        self.service.decide_check(*self.args, second['id'], False)
        self.now.return_value += 3
        reviewed = self.service.settle(self.ident, 1, native_session='test', text='finished', success=True)
        self.assertEqual(reviewed['seconds_used'], 22)
        self.now.return_value += 7200
        self.assertEqual(self.service.budget(self.ident, 1)['seconds_remaining'], 578)

    def test_cancel_or_unknown_owner_during_check_wait_charges_no_idle_time(self):
        self.service.approve(*self.args)
        self.now.return_value += 11
        self.service.request_check(self.ident, 1, 'read')
        self.now.return_value += 14400
        self.service.cancel(*self.args)
        stopped = self.service.terminated(self.ident, 1, confirmed=False)
        self.assertEqual(stopped['seconds_used'], 11)
        self.assertEqual(stopped['status'], 'TERMINATION_UNKNOWN')
        self.now.return_value += 3600
        self.assertEqual(self.service.terminated(self.ident, 1, confirmed=True)['seconds_used'], 11)

    def test_reopened_pre_v5_wait_uses_durable_check_event_time_not_reopen_time(self):
        self.service.approve(*self.args)
        self.now.return_value = 1014
        permission = self.service.request_check(self.ident, 1, 'read')
        # Recreate the actual v4 wire format; its wait boundary is in the event table.
        with self.service.store.connection() as conn:
            t = self.service.store._load(conn, self.ident)
            t.pop('active_since', None)
            t.update(seconds_used=0, deadline=1600, started_at=1000, updated_at=1350)
            t['permissions'][-1].pop('requested_at', None)
            conn.execute('UPDATE tasks SET body=? WHERE id=?', (json.dumps(t), self.ident))
            conn.execute('PRAGMA user_version=0')
        self.now.return_value = 10000
        reopened = self.Service(self.state, launch=lambda _: None)
        self.assertEqual(reopened.budget(self.ident, 1)['seconds_remaining'], 586)
        after = reopened.decide_check(*self.args, permission['id'], True)
        self.assertEqual(after['deadline'], 10586)
        self.assertEqual(after['seconds_used'], 14)

    def test_actual_owner_exit_settles_without_waiting_for_another_dashboard_read(self):
        import subprocess
        import sys
        import threading
        from wisp_test_core.executor import identity, observe_owner_exit
        task = self.service.approve(*self.args)
        child = subprocess.Popen([sys.executable, '-c', 'import sys; sys.stdin.readline(); sys.exit(7)'],
                                 stdin=subprocess.PIPE)
        try:
            owner = {'pid': child.pid, 'start': identity(child.pid)}
            self.service.store.update(self.ident, lambda t: t.update(worker=owner))
            observer = threading.Thread(target=observe_owner_exit, args=(self.service, task, child, owner))
            observer.start()
            self.now.return_value += 17
            child.stdin.close()
            observer.join(timeout=5)
            self.assertFalse(observer.is_alive())
            self.now.return_value += 3600
            stopped = self.service.store.load(self.ident)
            self.assertEqual(stopped['seconds_used'], 17)
            self.assertEqual(stopped['status'], 'TERMINATION_UNKNOWN')
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()

    def test_reconcile_without_an_observer_uses_latest_persisted_active_evidence(self):
        from wisp_test_core.executor import reconcile
        self.service.approve(*self.args)
        owner = {'pid': 2147483647, 'start': 'missing'}
        self.service.store.update(self.ident, lambda t: t.update(worker=owner))
        self.now.return_value += 18
        self.service.store.observe_worker(self.ident, 1, owner['pid'], self.now.return_value)
        self.now.return_value += 7200
        stopped = reconcile(self.service, self.service.store.load(self.ident))
        self.assertEqual(stopped['status'], 'TERMINATION_UNKNOWN')
        self.assertEqual(stopped['seconds_used'], 18)
        self.assertEqual(stopped['clock_observation']['kind'], 'last-confirmed-active')
