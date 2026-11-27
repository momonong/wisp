import importlib.util
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from test_core import CORE


class ScopeRestTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('wisp_scope_api', CORE / 'dashboard/plugin_api.py')
        self.api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.api)
        self.calls = []
        service = SimpleNamespace(decide_scope=self.decide, revise=self.revise)
        replace_service = patch.object(self.api, 'get_service', return_value=service)
        self.addCleanup(replace_service.stop)
        replace_service.start()
        app = FastAPI()
        app.include_router(self.api.router)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.identity = {'session_id': 'chat-a', 'task_id': 'c' * 32, 'version': 2}
        self.request_id = 'a' * 32

    def decide(self, session, task, version, request, allow):
        self.calls.append((session, task, version, request, allow))
        return {'decision': 'approved' if allow else 'rejected'}

    def revise(self, session, task, version, feedback, *, scope=None):
        self.calls.append((session, task, version, feedback, scope))
        return {'status': 'WAITING_SCOPE_APPROVAL'}

    def action(self, payload):
        return self.client.post('/action', json=payload)

    def test_approve_and_reject_forward_the_request_bound_to_the_version(self):
        for action, decision, allow in [('approve_scope', 'approved', True), ('reject_scope', 'rejected', False)]:
            response = self.action({**self.identity, 'action': action, 'request_id': self.request_id})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['decision'], decision)
            self.assertEqual(self.calls[-1], ('chat-a', 'c' * 32, 2, self.request_id, allow))
            self.assertIn('no-store', response.headers['Cache-Control'])

    def test_scope_decision_rejects_missing_id_and_spoofed_input(self):
        payload = {**self.identity, 'action': 'reject_scope', 'request_id': self.request_id}
        for extra in [{'request_id': ''}, {'request_id': 'malformed'}, {'allow': True},
                      {'actor': 'human'}, {'scope': {'additional_requests': 4}}]:
            with self.subTest(extra=extra):
                response = self.action({**payload, **extra})
                self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.calls, [])

    def test_revise_accepts_an_optional_scope_proposal_and_retains_argv(self):
        proposed = {'read_paths': ['test_store.py'], 'allowed_paths': ['store.py'],
                    'allowed_commands': [{'id': 'test_store', 'argv': ['python3', 'test store.py']}],
                    'additional_requests': 4, 'reason': '需要調整資料層'}
        payload = {**self.identity, 'action': 'revise', 'feedback': '需要調整資料層'}
        for body in (payload, {**payload, 'scope': proposed}):
            response = self.action(body)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['status'], 'WAITING_SCOPE_APPROVAL')
        self.assertEqual(self.calls, [('chat-a', 'c' * 32, 2, '需要調整資料層', None),
                                      ('chat-a', 'c' * 32, 2, '需要調整資料層', proposed)])
        invalid = self.action({**payload, 'scope': {'additional_requests': True}})
        self.assertEqual(invalid.status_code, 422, invalid.text)
        self.assertEqual(len(self.calls), 2)
