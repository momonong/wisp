"""Offline contracts for profile model selection and request accounting."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_core import CORE as CORE_PATH, load_core


CORE = load_core()


class ModelLedgerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        (self.repo / 'app.py').write_text('x = 1\n')
        self.service = CORE(self.root / 'state', launch=lambda task: None)

    def create_task(self, session, route):
        provider, model, effort = route
        return self.service.propose(session, self.repo, {
            'objective': 'PRIVATE_TASK', 'read_paths': ['app.py'], 'allowed_paths': ['app.py'],
            'provider': provider, 'model': model, 'reasoning_effort': effort,
        })

    def test_profile_switch_preserves_provider_other_settings_and_approved_snapshot(self):
        from wisp_test_core import runtime

        profile = self.root / 'profile'
        profile.mkdir()
        options = profile / 'config.yaml'
        options.write_text(
            'model:\n  provider: openai-api\n  default: gpt-6.2-sol\n'
            'agent:\n  reasoning_effort: high\n  reasoning_overrides:\n'
            '    unrelated-model: medium\n'
            'private_test_section:\n  sample: PRIVATE_CONFIG\n'
        )
        with patch.dict(os.environ, {'HERMES_HOME': str(profile)}):
            from hermes_cli import config
            initial = runtime.current_development_route()
            card = self.create_task('chat-a', initial)
            ident = card['objective_id']
            self.service.approve('chat-a', ident, 1)
            selected = runtime.save_model_selection('hermes-openai-api', 'gpt-6.2-astra', 'xhigh')
            self.assertEqual(selected['current']['model'], 'gpt-6.2-astra')
            self.assertEqual(selected['current']['reasoning_effort'], 'xhigh')
            model = config.load_config_readonly()['model']
            self.assertEqual((model['provider'], model['default']), ('openai-api', 'gpt-6.2-astra'))
            route = runtime.current_development_route()
            self.assertEqual(route, ('hermes-openai-api', 'gpt-6.2-astra', 'xhigh'))
            self.assertEqual(self.create_task('chat-b', route)['model'], 'gpt-6.2-astra')
            self.assertEqual(self.service.store.load(ident)['model'], 'gpt-6.2-sol')
            self.assertEqual(self.service.store.load(ident)['reasoning_effort'], 'high')
            self.assertIn('unrelated-model: medium', options.read_text())
            self.assertIn('PRIVATE_CONFIG', options.read_text())
            self.assertNotIn('PRIVATE_CONFIG', json.dumps(selected))
            for bad in [('hermes-openai-api', 'bad-model', 'high'),
                        ('hermes-openai-api', 'gpt-6.2-sol', 'ultra'),
                        ('hermes-openai-codex', 'gpt-6.2-sol', 'high')]:
                with self.assertRaises(ValueError):
                    runtime.save_model_selection(*bad)
            self.assertEqual(runtime.current_development_route(), route)
            with self.assertRaisesRegex(ValueError, 'MODEL_SELECTION_INVALID'):
                runtime.current_development_route('different-model')
            raw = config.require_readable_config_before_write()
            raw['model']['base_url'] = 'https://foreign.invalid/v1'
            config.save_config(raw)
            before = options.read_bytes()
            with self.assertRaisesRegex(ValueError, 'OFFICIAL_MODEL_ENDPOINT_REQUIRED'):
                runtime.save_model_selection('hermes-openai-api', 'gpt-6.2-sol', 'high')
            self.assertEqual(options.read_bytes(), before)

    def test_unapproved_api_card_switches_to_current_subscription_before_approval(self):
        from fastapi import HTTPException
        from wisp_test_core import runtime

        draft = self.create_task('chat-a', ('hermes-openai-api', 'gpt-6.2-sol', 'high'))
        api_path = CORE_PATH/'dashboard/plugin_api.py'
        spec = importlib.util.spec_from_file_location('subscription_test_api', api_path)
        api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(api)
        desired = ('hermes-openai-codex', 'gpt-6.2-astra', 'xhigh')
        body = {'session_id':'chat-a','task_id':draft['objective_id'],'version':1}
        with patch.object(api, 'get_service', return_value=self.service), \
                patch.object(api.runtime, 'current_development_route', return_value=desired), \
                patch.object(runtime, 'current_development_route', return_value=desired):
            prior = runtime.snapshots(self.service, 'chat-a', draft['objective_id'])
            self.assertEqual(prior['subscription_choice']['model'], 'gpt-6.2-astra')
            with patch.object(self.service, 'launch') as launch:
                selected = api.action(api.Action(**body, action='select_subscription'))
                launch.assert_not_called()
            self.assertEqual({k:selected[k] for k in ('provider','model','reasoning_effort')},
                             dict(zip(('provider','model','reasoning_effort'), desired)))
            for key in ('objective_id','session_id','status','allowed_paths','requests_used'):
                self.assertEqual(prior[key],selected[key])
            self.assertEqual(selected['approval_version'],2)
            with self.assertRaises(HTTPException) as invalid:
                api.action(api.Action(**body, action='approve'))
            self.assertEqual(invalid.exception.detail,'VERSION_CONFLICT')
            self.assertEqual(api.action(api.Action(**{**body,'version':2}, action='approve'))['status'],'RUNNING')

        earlier = self.create_task('chat-b', ('hermes-openai-api', 'gpt-6.2-sol', 'high'))
        self.service.approve('chat-b', earlier['objective_id'], 1)
        with self.assertRaisesRegex(ValueError,'UNAPPROVED_API_DRAFT_REQUIRED'):
            self.service.select_subscription('chat-b', earlier['objective_id'], 1, desired)
        self.assertEqual(self.service.store.load(earlier['objective_id'])['provider'],'hermes-openai-api')

    def test_selection_write_route_binds_to_existing_protected_router_and_rejects_extra_fields(self):
        from fastapi import HTTPException
        from pydantic import ValidationError

        spec = importlib.util.spec_from_file_location('wisp_model_selection_api', CORE_PATH/'dashboard/plugin_api.py')
        api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(api)
        route = next(route for route in api.router.routes if route.path == '/model-selection')
        self.assertEqual(route.methods, {'PUT'})
        self.assertIn(api.private_response, [dependency.dependency for dependency in route.dependencies])
        values = {'provider': 'hermes-openai-codex', 'model': 'gpt-6.2-sol', 'reasoning_effort': 'low'}
        with self.assertRaises(ValidationError):
            api.ModelSelection(**values, profile='other')
        with patch.object(api.runtime, 'save_model_selection') as save:
            route.endpoint(api.ModelSelection(**values))
            save.assert_called_once_with('hermes-openai-codex', 'gpt-6.2-sol', 'low')
            save.side_effect = ValueError('PRIVATE_CONFIGURATION_ERROR')
            with self.assertRaises(HTTPException) as exc:
                route.endpoint(api.ModelSelection(**values))
            self.assertEqual((exc.exception.status_code, exc.exception.detail), (409, 'MODEL_CONFIG_UNAVAILABLE'))

    def test_ledger_counts_only_committed_worker_requests_and_preserves_unknown_usage(self):
        from wisp_test_core import model_ledger
        a = self.create_task('chat-a', ('hermes-openai-api', 'gpt-6.2-sol', 'high'))
        ident = a['objective_id']
        self.service.approve('chat-a', ident, 1)
        self.service.store.update(ident, lambda t: t.update(deadline=2000000000))
        self.service.reserve_request(ident, 1, 'worker-1')
        with patch('wisp_test_core.service.time.time', return_value=1795910399.0):
            self.service.commit_request(ident, 1, 'worker-1')
        self.service.finish_request(ident, 1, 'worker-1', 'completed',
                                    usage={'input_tokens': 0, 'output_tokens': 0, 'total_tokens': 0,
                                           'prompt': 'PRIVATE_RESPONSE'})
        self.service.reserve_request(ident, 1, 'worker-2')
        with patch('wisp_test_core.service.time.time', return_value=1795910401.0):
            self.service.commit_request(ident, 1, 'worker-2')
        self.service.finish_request(ident, 1, 'worker-2', 'failed')
        self.service.reserve_request(ident, 1, 'worker-reserved')
        private = self.create_task('secret-chat', ('hermes-openai-codex', 'legacy-model', None))
        old_id = private['objective_id']
        self.service.store.update(old_id, lambda t: t.update(
            requests_used=2, requests=[{'id': 'old', 'status': 'failed', 'committed_at': 1795910401.0}]))
        reopened = CORE(self.root / 'state')
        ledger = model_ledger.summary(reopened.store, 'chat-a')
        self.assertEqual(ledger['totals']['requests'], 3)
        self.assertEqual(ledger['totals']['openai_api_requests'], 2)
        self.assertEqual(ledger['totals']['subscription_requests'], 1)
        self.assertEqual(ledger['totals']['legacy_unattributed_slots'], 1)
        self.assertEqual(ledger['current_session']['tokens']['total_tokens'], 0)
        self.assertEqual(ledger['current_session']['requests_with_total_tokens'], 1)
        self.assertEqual([row['requests'] for row in ledger['by_date']], [2, 1])
        self.assertEqual([(row['task_id'], row['requests']) for row in ledger['by_task']], [(ident, 2)])
        self.assertEqual(reopened.store.load(ident)['requests_used'], 3)
        child = subprocess.check_output([sys.executable, '-B', '-c',
            'import json,sys; sys.path.insert(0, sys.argv[1]); from test_core import load_core; '
            'service = load_core()(sys.argv[2]); from wisp_test_core.model_ledger import summary; '
            'print(json.dumps(summary(service.store, "chat-a")))',
            str(Path(__file__).parent), str(self.root / 'state')], text=True, timeout=15)
        self.assertEqual(json.loads(child), ledger)
        summary = json.dumps(ledger)
        for secret in ['PRIVATE_', 'secret-chat', old_id, 'worker-1']:
            self.assertNotIn(secret, summary)
        self.assertNotIn('PRIVATE_RESPONSE', json.dumps(reopened.store.load(ident)))

    def test_chat_hooks_record_attempt_retries_without_retaining_payloads(self):
        from wisp_test_core import model_ledger, runtime
        inputs = {'api_request_id': 'turn:api:1', 'session_id': 'chat-a',
                  'provider': 'openai-api', 'base_url': 'https://api.openai.com/v1',
                  'started_at': 1795910399.0, 'request': {'prompt': 'PRIVATE_CHAT'},
                  'error': {'message': 'PRIVATE_ERROR'}}
        with patch.object(runtime, 'get_service', return_value=self.service):
            model_ledger.begin_chat_request(**inputs)
            model_ledger.begin_chat_request(**inputs)
            model_ledger.error_chat_request(**inputs, status_code=429)
            model_ledger.begin_chat_request(**inputs)
            model_ledger.finish_chat_request(**inputs, usage={
                'prompt_tokens': 9, 'output_tokens': 1, 'total_tokens': 10})
            model_ledger.finish_chat_request(**inputs, usage={
                'prompt_tokens': 99, 'output_tokens': 99, 'total_tokens': 198})
            model_ledger.begin_chat_request(**{**inputs, 'base_url': 'https://api.openai.com.example/v1'})
        reopened = CORE(self.root / 'state')
        result = model_ledger.summary(reopened.store, 'chat-a')
        self.assertEqual(result['current_session']['openai_api_requests'], 2)
        self.assertEqual(result['current_session']['chat_requests'], 2)
        self.assertEqual(result['current_session']['requests_with_total_tokens'], 1)
        self.assertEqual(result['current_session']['tokens'], {'input_tokens': 9, 'output_tokens': 1, 'total_tokens': 10})
        self.assertEqual(result['by_task'], [])
        with reopened.store.connection() as conn:
            dump = ' '.join(conn.iterdump())
        for private in ('PRIVATE_CHAT', 'PRIVATE_ERROR', 'turn:api:1', 'api.openai.com'):
            self.assertNotIn(private, dump)

    def test_response_usage_comes_from_terminal_envelope(self):
        from wisp_test_core import model_ledger
        response = {'body': 'event: response.output_text.delta\n'
            'data: {"type":"response.output_text.delta","usage":{"total_tokens":123}}\n\n'
            'event: response.completed\n'
            'data: {"type":"response.completed","response":{"usage":{"input_tokens":12,'
            '"output_tokens":3,"total_tokens":15},"output":[{"text":"PRIVATE_RESPONSE"}]}}\n\n'}
        self.assertEqual(model_ledger.response_terminal(response), ('completed', {
            'input_tokens': 12, 'output_tokens': 3, 'total_tokens': 15,
        }))
        self.assertEqual(model_ledger.response_terminal({'body':'data: {"type":"response.completed",'
            '"response":{"usage":{"total_tokens":false,"output_tokens":-1}}}'}), ('completed', None))
        self.assertEqual(model_ledger.response_terminal({'body':'data: {"type":"response.created"}\n\n'}),
                         ('unknown', None))
