"""Durable revision approvals on one real SQLite task and candidate directory."""
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from test_core import load_core


class ScopeApprovalTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / 'project'
        self.repo.mkdir()
        for name, text in {'old.py': 'result = 1\n', 'check.py': 'assert True\n',
                           'data.py': 'value = 3\n', 'verify.py': 'assert True\n'}.items():
            (self.repo / name).write_text(text)
        self.launches = []
        self.Service = load_core()
        self.service = self.Service(self.root / 'state', launch=lambda task: self.launches.append(task['round']))
        proposal = self.service.propose('chat', self.repo, {
            'objective': 'Correct the result', 'provider': 'hermes-openai-api', 'model': 'fixture-model',
            'allowed_paths': ['old.py'], 'read_paths': ['check.py'],
            'allowed_commands': [{'id': 'first', 'argv': ['python3', '-B', 'check.py']}]})
        self.ident = proposal['objective_id']
        self.args = ('chat', self.ident, 1)
        self.service.approve(*self.args)
        self.service.tool(self.ident, 1, {'action': 'edit', 'path': 'old.py', 'content': 'result = 2\n'})
        self.service.record_check(self.ident, 1, 'first', {'exit_code': 0, 'stdout': 'round one'})
        self.first = self.service.settle(self.ident, 1, native_session='original-session', text='first', success=True)
        self.candidate = self.service.candidate(self.ident)
        self.delta = {'read_paths': ['verify.py'], 'allowed_paths': ['data.py'],
                      'allowed_commands': [{'id': 'second', 'argv': ['python3', '-B', 'verify.py']}],
                      'additional_requests': 3, 'reason': 'The data layer needs its own regression test.'}

    def propose(self):
        return self.service.revise(*self.args, 'Extend the data layer.', scope=self.delta)

    def test_rejection_preserves_round_version_and_first_checks_can_still_be_accepted(self):
        pending = self.propose()
        self.assertEqual(pending['status'], 'WAITING_SCOPE_APPROVAL')
        self.assertEqual(self.service.store.open_scope_decision('chat'), self.ident)
        request = pending['scope_request']
        self.assertEqual(request['original']['max_requests'], 8)
        self.assertEqual(request['added']['additional_requests'], 3)
        self.assertEqual(pending['seconds_used'], self.first['seconds_used'])
        self.assertEqual(self.launches, [1])
        self.assertFalse((self.candidate / 'data.py').exists())
        self.assertEqual((self.repo / 'data.py').read_text(), 'value = 3\n')
        with self.assertRaisesRegex(ValueError, 'NOT_RUNNING'):
            self.service.tool(self.ident, 1, {'action': 'edit', 'path': 'data.py', 'content': 'changed'})
        with self.assertRaises(ValueError):
            self.service.decide_scope('wrong-chat', self.ident, 1, request['id'], True)
        with self.assertRaises(ValueError):
            self.service.decide_scope(*self.args, 'outdated-request', True)
        rejected = self.service.decide_scope(*self.args, request['id'], False)
        self.assertEqual(rejected['status'], 'REVIEW')
        self.assertEqual(rejected['scope_history'][-1]['status'], 'rejected')
        for field in ('round', 'approval_version', 'diff', 'checks', 'native_session', 'allowed_paths', 'limits'):
            self.assertEqual(rejected[field], self.first[field])
        self.assertEqual((self.candidate / 'old.py').read_text(), 'result = 2\n')
        self.assertIsNone(self.service.store.open_scope_decision('chat'))
        self.assertEqual(self.service.accept(*self.args)['status'], 'ACCEPTED')

    def test_two_approvals_launch_once_wait_does_not_charge_and_history_binds_to_original(self):
        pending = self.propose()
        token = pending['scope_request']['id']
        barrier = threading.Barrier(2)
        def approve():
            barrier.wait()
            try:
                return self.service.decide_scope(*self.args, token, True)['status']
            except ValueError as err:
                return str(err)
        with patch('wisp_test_core.service.time.time', return_value=self.first['updated_at'] + 3600):
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda _: approve(), range(2)))
        self.assertIn('RUNNING', results)
        self.assertEqual(self.launches, [1, 2])
        now = self.service.store.load(self.ident)
        self.assertEqual((now['round'], now['approval_version'], now['limits']['max_requests']), (2, 2, 11))
        self.assertEqual(now['seconds_used'], self.first['seconds_used'])
        self.assertAlmostEqual(now['deadline'] - now['started_at'], 600 - self.first['seconds_used'], places=4)
        self.assertEqual(now['native_session'], self.first['native_session'])
        self.assertEqual(now['round_history'][0]['checks'], self.first['checks'])
        self.assertEqual(now['round_history'][0]['diff'], self.first['diff'])
        self.assertEqual(len(now['scope_history']), 1)
        self.assertEqual(now['scope_history'][0]['id'], token)
        self.assertEqual(now['scope_history'][0]['status'], 'approved')
        self.assertEqual(now['scope_history'][0]['original']['allowed_paths'], ['old.py'])
        self.assertEqual((self.candidate / 'data.py').read_text(), 'value = 3\n')
        self.assertEqual((self.candidate / 'old.py').read_text(), 'result = 2\n')

    def test_source_change_after_proposal_is_refused_before_grant(self):
        pending = self.propose()
        (self.repo / 'data.py').write_text('changed during review\n')
        with self.assertRaisesRegex(ValueError, 'SOURCE_CHANGED'):
            self.service.decide_scope(*self.args, pending['scope_request']['id'], True)
        task = self.service.snapshot('chat', self.ident)
        self.assertEqual(task['status'], 'WAITING_SCOPE_APPROVAL')
        self.assertEqual(self.launches, [1])
        self.assertFalse((self.candidate / 'data.py').exists())

    def test_hydration_interruption_resumes_the_committed_grant_without_replacing_first_round(self):
        token = self.propose()['scope_request']['id']
        from wisp_test_core import workspace
        original_write = workspace.write
        def interrupt(root, name, text, **kwargs):
            if name == 'verify.py':
                raise OSError('fixture interruption')
            return original_write(root, name, text, **kwargs)
        with patch.object(workspace, 'write', side_effect=interrupt):
            with self.assertRaisesRegex(OSError, 'fixture interruption'):
                self.service.decide_scope(*self.args, token, True)
        reopened = self.Service(self.root / 'state', launch=lambda task: self.launches.append(task['round']))
        self.assertEqual(reopened.snapshot('chat', self.ident)['status'], 'SCOPE_APPROVED')
        self.assertEqual(self.launches, [1])
        resumed = reopened.decide_scope(*self.args, token, True)
        self.assertEqual((resumed['round'], self.launches), (2, [1, 2]))
        self.assertEqual(resumed['round_history'][0]['diff'], self.first['diff'])
        self.assertEqual(len(resumed['scope_history']), 1)

    def test_new_blank_file_and_read_to_write_promotion_keep_the_right_baselines(self):
        self.delta.update(allowed_paths=['check.py', 'new.py'], read_paths=[], allowed_commands=[])
        token = self.propose()['scope_request']['id']
        current = self.service.decide_scope(*self.args, token, True)
        self.assertIn('check.py', current['allowed_paths'])
        self.assertFalse((self.candidate / 'new.py').exists())
        self.service.tool(self.ident, 2, {'action': 'edit', 'path': 'new.py', 'content': ''})
        after = self.service.settle(self.ident, 2, native_session='original-session', text='done', success=True)
        self.assertIn('new file mode', after['diff'])
        self.assertEqual((self.candidate / 'check.py').read_text(), 'assert True\n')
        self.assertFalse((self.repo / 'new.py').exists())

    def test_multiple_expansions_keep_initial_scope_and_cumulative_request_ceiling(self):
        first = self.propose()['scope_request']
        self.service.decide_scope(*self.args, first['id'], True)
        self.service.tool(self.ident, 2, {'action': 'edit', 'path': 'data.py', 'content': 'value = 4\n'})
        self.service.settle(self.ident, 2, native_session='original-session', text='data', success=True)
        # Completely consumed quota is valid input to an explicit request for more.
        self.service.store.update(self.ident, lambda t: t.update(requests_used=t['limits']['max_requests']))
        second = self.service.revise('chat', self.ident, 2, '增加 2 次模型請求。')['scope_request']
        self.assertNotEqual(first['id'], second['id'])
        self.assertEqual(second['original']['max_requests'], 11)
        self.assertEqual(second['added']['allowed_paths'], [])
        with self.assertRaisesRegex(ValueError, 'SCOPE_REQUEST_MISMATCH'):
            self.service.decide_scope('chat', self.ident, 2, first['id'], True)
        third = self.service.decide_scope('chat', self.ident, 2, second['id'], True)
        self.assertEqual((third['limits']['max_requests'], third['requests_used']), (13, 11))
        self.assertEqual((third['round'], self.launches), (3, [1, 2, 3]))
        self.assertEqual(third['original_scope']['max_requests'], 8)
        self.assertEqual([v['original']['max_requests'] for v in third['scope_history']], [8, 11])
        self.assertIn('data.py', third['round_history'][1]['round_diff'])
        self.assertNotIn('old.py', third['round_history'][1]['round_diff'])

    def test_unsettled_requests_and_nonhuman_decisions_cannot_expand_scope(self):
        pending = self.propose()
        token = pending['scope_request']['id']
        with self.assertRaisesRegex(ValueError, 'SCOPE_REQUIRES_HUMAN'):
            self.service.decide_scope(*self.args, token, True, actor='delegated-operator')
        self.service.decide_scope(*self.args, token, False)
        self.service.store.update(self.ident, lambda t: t['requests'].append({'id': 'prior', 'status': 'unknown'}))
        with self.assertRaisesRegex(ValueError, 'REQUEST_UNSETTLED'):
            self.propose()
        self.assertEqual(self.launches, [1])
        self.assertFalse((self.candidate / 'data.py').exists())

    def test_rejected_request_id_is_stale_even_if_original_card_version_is_current(self):
        request = self.propose()['scope_request']
        self.service.decide_scope(*self.args, request['id'], False)
        another = self.propose()['scope_request']
        with self.assertRaisesRegex(ValueError, 'SCOPE_REQUEST_MISMATCH'):
            self.service.decide_scope(*self.args, request['id'], True)
        actual = self.service.snapshot('chat', self.ident)
        self.assertEqual(actual['scope_request']['id'], another['id'])
        self.assertEqual(len(actual['scope_history']), 1)
        self.assertEqual(actual['execution_state'], {'kind': 'waiting', 'waiting_for': 'scope_approval'})
        self.assertIsNone(actual['checkpoint'])
        self.assertEqual((actual['artifacts'], actual['manual_reviews']), ([], []))

    def test_drift_after_committed_grant_preserves_files_and_frees_conversation(self):
        token = self.propose()['scope_request']['id']
        from wisp_test_core import workspace
        with patch.object(workspace, 'write', side_effect=OSError('interrupted')):
            with self.assertRaises(OSError):
                self.service.decide_scope(*self.args, token, True)
        old = self.candidate / 'old.py'
        first_bytes = old.read_bytes()
        old.write_text('# operator edit\n')
        stopped = self.service.decide_scope(*self.args, token, True)
        self.assertEqual(stopped['status'], 'SCOPE_RECOVERY_REQUIRED')
        self.assertEqual(stopped['scope_resume_error'], 'CANDIDATE_CHANGED')
        self.assertEqual(stopped['scope_history'][0]['status'], 'approved')
        self.assertEqual(old.read_text(), '# operator edit\n')
        self.assertEqual(self.launches, [1])
        self.assertIsNone(self.service.store.open_scope_decision('chat'))
        old.write_bytes(first_bytes)
        resumed = self.service.decide_scope(*self.args, token, True)
        self.assertEqual(self.launches, [1, 2])
        self.assertEqual(len(resumed['scope_history']), 1)
        self.assertEqual(resumed['round_history'][0]['diff'], self.first['diff'])

    def test_in_scope_revision_on_a_pre_v5_card_launches_without_an_expansion(self):
        def legacy(t):
            for field in ('original_scope', 'scope_request', 'scope_history', 'checkpoint', 'artifacts', 'manual_reviews'):
                t.pop(field, None)
        self.service.store.update(self.ident, legacy)
        reopened = self.service.snapshot('chat', self.ident)
        self.assertIsNone(reopened['scope_request'])
        self.assertEqual(reopened['scope_history'], [])
        next_round = self.service.revise(*self.args, 'Update old.py')
        self.assertEqual(self.launches, [1, 2])
        self.assertEqual(next_round['status'], 'RUNNING')
        self.assertIsNone(next_round['scope_request'])
        self.assertEqual(next_round['scope_history'], [])
        self.assertEqual(next_round['round_history'][0]['diff'], self.first['diff'])
        self.assertEqual(next_round['native_session'], self.first['native_session'])
