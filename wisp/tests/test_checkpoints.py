"""Stage contracts use real SQLite and candidate files without calling a provider."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_core import load_core


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.repo, self.state = root / 'repo', root / 'state'
        self.repo.mkdir()
        for name in ('one', 'two'):
            (self.repo / f'{name}.py').write_text(f'{name} = 1\n')
            (self.repo / f'test_{name}.py').write_text('assert True\n')
        self.started = []
        self.Service = load_core()
        self.service = self.Service(self.state, launch=self.started.append)
        self.brief = {'objective': 'Improve the feature', 'mode': 'full_goal',
            'read_paths': ['test_one.py', 'test_two.py'], 'allowed_paths': ['one.py', 'two.py'],
            'allowed_commands': [{'id': name, 'argv': ['python3', '-B', f'test_{name}.py']} for name in ('one', 'two')],
            'provider': 'hermes-openai-codex', 'model': 'test-model',
            'spec': {'fields': {'audience': 'Operators', 'deliverable': 'Improved feature', 'architecture': 'Two modules',
                      'interface': 'User screen', 'milestones': 'One then two', 'stop_conditions': 'Both tests pass'},
                     'acceptance': [{'steps': 'Run check', 'expected': 'Pass', 'command_id': name} for name in ('one', 'two')],
                     'stages': [{'title': 'First stage', 'instruction': 'Improve the first module',
                                 'allowed_paths': ['one.py'], 'command_ids': ['one']},
                                {'title': 'Second stage', 'instruction': 'Improve the second module',
                                 'allowed_paths': ['two.py'], 'command_ids': ['one', 'two']}]}}

    def lock(self):
        proposal = self.service.propose('chat', self.repo, self.brief)
        task = self.service.lock_goal('chat', proposal['objective_id'], proposal['approval_version'])
        return task['objective_id']

    def checkpoint(self, *, exit_code=0):
        ident = self.lock()
        self.service.tool(ident, 1, {'action': 'edit', 'path': 'one.py', 'content': 'one = 2\n'})
        self.service.record_check(ident, 1, 'one', {'exit_code': exit_code, 'stdout': 'stage output'})
        self.service.settle(ident, 1, native_session='native-stage', text='Stage one result', success=True)
        return ident, self.service.snapshot('chat', ident)['checkpoint']

    def test_invalid_explicit_stage_cannot_lock_or_enlarge_initial_scope(self):
        for index, key, value in ((0, 'allowed_paths', ['outside.py']), (0, 'command_ids', ['outside']),
                                   (1, 'command_ids', ['two']), (0, 'allowed_paths', ['one.py', 'one.py'])):
            stages = [dict(stage) for stage in self.brief['spec']['stages']]
            stages[index][key] = value
            brief = {**self.brief, 'spec': {**self.brief['spec'], 'stages': stages}}
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'GOAL_STAGE'):
                self.service.propose('chat', self.repo, brief)
        self.assertEqual(self.started, [])
        self.assertEqual(self.service.snapshot('chat'), [])

    def test_worker_payload_and_host_gate_are_stage_only(self):
        from wisp_test_core import checkpoints
        ident = self.lock()
        self.assertEqual(len(self.started), 1)
        brief = checkpoints.worker_brief(self.started[0])
        self.assertEqual(brief['stage'], {'stage_index': 0, 'title': 'First stage', 'instruction': 'Improve the first module'})
        self.assertEqual(brief['allowed_paths'], ['one.py'])
        self.assertEqual([c['id'] for c in brief['allowed_commands']], ['one'])
        self.assertNotIn('locked_spec', brief)
        self.assertNotIn('Improve the second module', json.dumps(brief))
        self.assertNotIn('two.py', brief['read_paths'])
        for run, error in ((lambda: self.service.tool(ident, 1, {'action':'edit','path':'two.py','content':'two = 2\n'}), 'WRITE_NOT_ALLOWED'),
                           (lambda: self.service.tool(ident, 1, {'action':'read','path':'two.py'}), 'READ_NOT_ALLOWED'),
                           (lambda: self.service.request_check(ident, 1, 'two'), 'COMMAND_NOT_ALLOWED'),
                           (lambda: self.service.record_check(ident, 1, 'two', {'exit_code':0}), 'COMMAND_NOT_ALLOWED')):
            with self.assertRaisesRegex(ValueError, error):
                run()
        self.assertEqual((self.service.candidate(ident) / 'two.py').read_text(), 'two = 1\n')

    def test_hold_and_next_reopen_real_checkpoint_and_continue_same_session(self):
        ident, checkpoint = self.checkpoint()
        self.assertEqual(checkpoint['summary'], 'Stage one result')
        self.assertTrue(checkpoint['checks_ready'])
        self.assertIn('+one = 2', checkpoint['diff'])
        self.assertEqual(checkpoint['checks'][0]['stdout'], 'stage output')
        self.assertEqual(len(self.started), 1)
        with self.assertRaisesRegex(ValueError, 'NOT_RUNNING'):
            self.service.tool(ident, 1, {'action':'edit','path':'one.py','content':'one = 3\n'})
        held = self.service.decide_checkpoint('chat', ident, 1, checkpoint['id'], 'hold')
        self.assertEqual(held['status'], 'WAITING_CHECKPOINT')
        self.assertTrue(held['checkpoint']['held'])
        self.assertEqual(held['checkpoint']['id'], checkpoint['id'])
        self.assertEqual(held['approval_version'], 2)
        self.assertEqual(len(self.started), 1)
        code = ('from test_core import load_core; import json,sys; '
                'print(json.dumps(load_core()(sys.argv[1]).snapshot("chat",sys.argv[2])["checkpoint"]))')
        output = subprocess.check_output([sys.executable, '-B', '-c', code, str(self.state), ident],
                                         cwd=Path(__file__).parent, text=True)
        self.assertEqual(json.loads(output), held['checkpoint'])
        for session, version, token, error in (('other', 2, checkpoint['id'], 'SESSION_MISMATCH'),
                ('chat', 1, checkpoint['id'], 'VERSION_CONFLICT'), ('chat', 2, 'wrong', 'CHECKPOINT_MISMATCH')):
            with self.assertRaisesRegex(ValueError, error):
                self.service.decide_checkpoint(session, ident, version, token, 'next')
        before = held['seconds_used']
        successor = self.Service(self.state, launch=self.started.append)
        started = successor.decide_checkpoint('chat', ident, 2, checkpoint['id'], 'next')
        self.assertEqual((started['stage_index'], started['status'], started['approval_version']), (1, 'RUNNING', 3))
        self.assertEqual(started['native_session'], 'native-stage')
        self.assertEqual(started['seconds_used'], before)
        self.assertEqual(len(self.started), 2)
        self.assertEqual(started['checkpoint_history'][0]['checks'], checkpoint['checks'])
        with self.assertRaisesRegex(ValueError, 'WRITE_NOT_ALLOWED'):
            successor.tool(ident, 3, {'action':'edit','path':'one.py','content':'one = 3\n'})
        successor.tool(ident, 3, {'action':'edit','path':'two.py','content':'two = 2\n'})
        for name in ('one', 'two'):
            successor.record_check(ident, 3, name, {'exit_code':0})
        successor.settle(ident, 3, native_session='native-stage', text='Stage two result', success=True)
        review = successor.snapshot('chat', ident)
        self.assertEqual(review['status'], 'REVIEW')
        self.assertIn('+one = 2', review['diff'])
        self.assertIn('+two = 2', review['diff'])
        self.assertNotIn('+one = 2', review['stage_diff'])
        self.assertIn('+two = 2', review['stage_diff'])
        self.assertEqual(successor.accept('chat', ident, 3)['status'], 'ACCEPTED')

    def test_failed_stage_checks_block_next_and_adjust_never_expands(self):
        ident, checkpoint = self.checkpoint(exit_code=1)
        self.assertFalse(checkpoint['checks_ready'])
        with self.assertRaisesRegex(ValueError, 'CHECKPOINT_CHECKS_REQUIRED'):
            self.service.decide_checkpoint('chat', ident, 1, checkpoint['id'], 'next')
        with self.assertRaisesRegex(ValueError, 'CHECKPOINT_SCOPE_LOCKED'):
            self.service.decide_checkpoint('chat', ident, 1, checkpoint['id'], 'adjust', 'Fix `two.py`.')
        with self.assertRaisesRegex(ValueError, 'CHECKPOINT_SCOPE_LOCKED'):
            self.service.decide_checkpoint('chat', ident, 1, checkpoint['id'], 'adjust', 'Run `python3 -B test_two.py`.')
        with self.assertRaisesRegex(ValueError, 'CHECKPOINT_REQUIRES_HUMAN'):
            self.service.decide_checkpoint('chat', ident, 1, checkpoint['id'], 'adjust', 'Try again.', actor='delegated-operator')
        self.assertEqual(len(self.started), 1)
        started = self.service.decide_checkpoint('chat', ident, 1, checkpoint['id'], 'adjust', 'Fix `one.py`.')
        self.assertEqual((started['status'], started['stage_index'], started['approval_version']), ('RUNNING', 0, 2))
        self.assertEqual(len(self.started), 2)
        self.assertEqual(started['checkpoint_history'][0]['decision'], 'adjust')
        self.assertEqual(started['native_session'], 'native-stage')
        self.assertEqual((self.service.candidate(ident) / 'one.py').read_text(), 'one = 2\n')

    def test_checkpoint_adjust_rejection_preserves_checkpoint_and_grant_resumes_same_stage(self):
        ident, checkpoint = self.checkpoint()
        adjust = 'Create `extra.py`. Add 2 model requests.'
        paused = self.service.decide_checkpoint('chat', ident, 1, checkpoint['id'], 'adjust', adjust)
        self.assertEqual(paused['status'], 'WAITING_SCOPE_APPROVAL')
        self.assertEqual(paused['checkpoint'], checkpoint)
        self.assertEqual(len(self.started), 1)
        rejected = self.service.decide_scope('chat', ident, 1, paused['scope_request']['id'], False)
        self.assertEqual(rejected['status'], 'WAITING_CHECKPOINT')
        self.assertEqual(rejected['checkpoint'], checkpoint)
        self.assertEqual(len(self.started), 1)
        requested = self.service.decide_checkpoint('chat', ident, 1, checkpoint['id'], 'adjust', adjust)
        approved = self.service.decide_scope('chat', ident, 1, requested['scope_request']['id'], True)
        self.assertEqual((approved['status'], approved['stage_index'], approved['approval_version']), ('RUNNING', 0, 2))
        self.assertEqual(approved['checkpoint_history'][0]['decision'], 'adjust')
        self.assertEqual(approved['native_session'], 'native-stage')
        self.assertEqual(approved['limits']['max_requests'], 10)
        self.assertEqual(approved['locked_spec']['stages'][0]['allowed_paths'], ['one.py'])
        with self.assertRaisesRegex(ValueError, 'WRITE_NOT_ALLOWED'):
            self.service.tool(ident, 2, {'action':'edit','path':'two.py','content':'two = 3\n'})
        self.service.tool(ident, 2, {'action':'edit','path':'extra.py','content':'extra = 3\n'})
        self.assertEqual((self.service.candidate(ident) / 'extra.py').read_text(), 'extra = 3\n')

    def test_final_review_can_approve_budget_only_and_new_stage_paths(self):
        from wisp_test_core import checkpoints
        ident, checkpoint = self.checkpoint()
        self.service.decide_checkpoint('chat', ident, 1, checkpoint['id'], 'next')
        for index in range(8):
            token = f'request-{index}'
            self.service.reserve_request(ident, 2, token)
            self.service.commit_request(ident, 2, token)
            self.service.finish_request(ident, 2, token, 'completed')
        self.service.settle(ident, 2, native_session='native-stage', text='Finished', success=True)
        budget = self.service.revise('chat', ident, 2, 'Add 2 model requests.')
        self.assertEqual(budget['status'], 'WAITING_SCOPE_APPROVAL')
        self.assertEqual(budget['scope_request']['added']['allowed_paths'], [])
        self.service.decide_scope('chat', ident, 2, budget['scope_request']['id'], True)
        self.service.settle(ident, 3, native_session='native-stage', text='Finished', success=True)
        revision = self.service.revise('chat', ident, 3, 'Create `extra.py`.')
        approved = self.service.decide_scope('chat', ident, 3, revision['scope_request']['id'], True)
        self.assertEqual((approved['status'], approved['stage_index'], approved['approval_version']), ('RUNNING', 1, 4))
        self.assertEqual(approved['locked_spec']['stages'][1]['allowed_paths'], ['two.py'])
        brief = checkpoints.worker_brief(self.started[-1])
        self.assertEqual(brief['allowed_paths'], ['two.py', 'extra.py'])
        self.assertEqual([check['id'] for check in brief['allowed_commands']], ['one', 'two'])

    def test_legacy_full_goal_plan_starts_with_readonly_preparation(self):
        from wisp_test_core import checkpoints
        self.brief['spec'].pop('stages')
        self.brief['read_paths'].append('one.py')
        task = self.service.propose('chat', self.repo, self.brief)
        self.assertEqual(len(task['spec']['stages']), 2)
        ident = task['objective_id']
        self.service.lock_goal('chat', ident, 1)
        brief = checkpoints.worker_brief(self.started[0])
        self.assertEqual((brief['allowed_paths'], brief['allowed_commands']), ([], []))
        self.assertIn('one.py', brief['read_paths'])
        self.assertNotIn('Improve the feature', json.dumps(brief))
        self.service.settle(ident, 1, native_session='legacy-staged', text='Preparation complete', success=True)
        paused = self.service.snapshot('chat', ident)
        self.assertEqual(paused['status'], 'WAITING_CHECKPOINT')
        self.assertEqual(paused['checkpoint']['checks'], [])
        self.service.decide_checkpoint('chat', ident, 1, paused['checkpoint']['id'], 'next')
        self.assertIn('Improve the feature', checkpoints.worker_brief(self.started[1])['stage']['instruction'])

    def test_checkpoint_hook_blocks_model_bypass_on_same_session(self):
        import wisp_test_core as plugin
        self.checkpoint()
        with patch.object(plugin, 'get_service', return_value=self.service), \
                patch.object(plugin, 'current_session', return_value='chat'), \
                patch.object(plugin.runtime, 'get_gmail_service') as mail:
            mail.return_value.is_mail_session.return_value = False
            for tool in ('terminal', 'write_file', 'delegate_task', 'wisp_propose'):
                self.assertEqual(plugin.protect_draft(tool, session_id='chat')['action'], 'block')
                self.assertIsNone(plugin.protect_draft(tool, session_id='elsewhere'))
            self.assertIsNone(plugin.protect_draft('read_file', session_id='chat'))
            self.assertEqual(json.loads(plugin.propose({'objective':'a separate goal'}))['error'], 'CHECKPOINT_DECISION_REQUIRED')

    def test_stopped_stage_verifier_persists_only_current_checks_and_same_checkpoint(self):
        from wisp_test_core.verification import run_verification
        ident = self.lock()
        self.service.tool(ident, 1, {'action':'edit','path':'one.py','content':'one = 2\n'})
        self.service.settle(ident, 1, native_session='native-stage', text='Known stop', success=False)
        verifier_launches = []
        self.service.verify_launch = verifier_launches.append
        preview = self.service.preview_verify('chat', ident, 1)
        self.assertEqual(preview['files'], ['one.py'])
        self.assertEqual([command['id'] for command in preview['commands']], ['one'])
        self.service.verify('chat', ident, 1, preview['token'])
        with self.assertRaisesRegex(ValueError, 'STATE_CONFLICT'):
            self.service.verify('chat', ident, 1, preview['token'])
        self.assertEqual(len(verifier_launches), 1)
        calls = []
        def execute(candidate, argv, seconds, *, cancelled):
            calls.append(argv)
            if len(calls) == 1:
                duplicate = run_verification(self.service, ident, 1, execute=execute)
                self.assertEqual(duplicate['status'], 'VERIFYING')
            process = subprocess.run(argv, cwd=candidate, capture_output=True, text=True, timeout=seconds)
            return {'exit_code': process.returncode, 'stdout': process.stdout, 'stderr': process.stderr}
        run_verification(self.service, ident, 1, execute=execute)
        self.assertEqual(calls, [['python3', '-B', 'test_one.py']])
        result = self.Service(self.state).snapshot('chat', ident)
        self.assertEqual(result['status'], 'WAITING_CHECKPOINT')
        self.assertEqual(result['verification']['status'], 'PASSED')
        self.assertEqual(result['checkpoint']['native_session'], 'native-stage')
        self.assertEqual(result['checkpoint']['stage_index'], 0)
        self.assertTrue(result['checkpoint']['checks_ready'])
        self.assertEqual([check['id'] for check in result['checkpoint']['checks']], ['one'])
        self.assertEqual(len(self.started), 1)

    def test_operator_stopped_stage_with_failed_recheck_preserves_native_and_requires_adjust(self):
        from wisp_test_core.verification import run_verification
        ident = self.lock()
        # The worker persists the native ID on session-ready, before a terminal result.
        self.service.store.update(ident, lambda task: task.update(native_session='native-progress'), version=1)
        self.service.cancel('chat', ident, 1)
        self.service.terminated(ident, 1, confirmed=True)
        self.service.verify_launch = lambda task: None
        preview = self.service.preview_verify('chat', ident, 1)
        self.service.verify('chat', ident, 1, preview['token'])
        result = run_verification(self.service, ident, 1, execute=lambda *a, **k: {'exit_code':1, 'stderr':'expected failure'})
        self.assertEqual(result['status'], 'WAITING_CHECKPOINT')
        self.assertEqual(result['verification']['status'], 'FAILED')
        self.assertEqual(result['checkpoint']['native_session'], 'native-progress')
        self.assertFalse(result['checkpoint']['checks_ready'])
        with self.assertRaisesRegex(ValueError, 'CHECKPOINT_CHECKS_REQUIRED'):
            self.service.decide_checkpoint('chat', ident, 1, result['checkpoint']['id'], 'next')

    def test_intermediate_verifier_refuses_later_checks_scope_and_missing_session(self):
        for mode, code in (('no checks', 'CHECKPOINT_STAGE_HAS_NO_CHECKS'),
                           ('no session', 'CHECKPOINT_SESSION_UNSETTLED'),
                           ('changed outside stage', 'STAGE_SCOPE_CHANGED')):
            with self.subTest(mode=mode):
                commands = self.brief['spec']['stages'][0]['command_ids']
                if mode == 'no checks':
                    self.brief['spec']['stages'][0]['command_ids'] = []
                ident = self.lock()
                self.brief['spec']['stages'][0]['command_ids'] = commands
                self.service.settle(ident, 1, native_session=None if mode == 'no session' else 'known',
                                    text='Stopped', success=False)
                if mode == 'changed outside stage':
                    (self.service.candidate(ident)/'two.py').write_text('two = 9\n')
                with self.assertRaisesRegex(ValueError, code):
                    self.service.preview_verify('chat', ident, 1)
