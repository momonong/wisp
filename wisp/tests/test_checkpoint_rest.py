import importlib.util
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from test_core import CORE


class CheckpointRestTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('wisp_checkpoint_api', CORE / 'dashboard/plugin_api.py')
        api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(api)
        self.calls = []
        service = SimpleNamespace(decide_checkpoint=self.decide)
        replace_service = patch.object(api, 'get_service', return_value=service)
        self.addCleanup(replace_service.stop)
        replace_service.start()
        app = FastAPI()
        app.include_router(api.router)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.identity = {'session_id': 'chat-a', 'task_id': 'c' * 32, 'version': 2,
                         'action': 'checkpoint', 'request_id': 'e' * 32}

    def decide(self, session, task, version, request, decision, feedback):
        self.calls.append((session, task, version, request, decision, feedback))
        if version != 2:
            raise ValueError('VERSION_CONFLICT')
        return {'decision': decision}

    def action(self, **extra):
        return self.client.post('/action', json={**self.identity, **extra})

    def test_all_actions_forward_bound_checkpoint_and_adjustment_feedback(self):
        for decision in ('hold', 'adjust', 'next'):
            extra = {'feedback': '修正待測行為'} if decision == 'adjust' else {}
            response = self.action(decision=decision, **extra)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['decision'], decision)
            self.assertEqual(self.calls[-1], ('chat-a', 'c' * 32, 2, 'e' * 32, decision, extra.get('feedback', '')))
            self.assertIn('no-store', response.headers['Cache-Control'])

    def test_checkpoint_rejects_missing_or_forged_review_fields(self):
        for extra in ({}, {'decision': 'unknown'}, {'decision': 'hold', 'request_id': ''},
                      {'decision': 'next', 'request_id': 'foo'}, {'decision': 'next', 'actor': 'human'},
                      {'decision': 'hold', 'allow': True}, {'decision': 'next', 'feedback': 'unexpected'},
                      {'decision': 'adjust'}, {'decision': 'adjust', 'feedback': '  '}):
            with self.subTest(extra=extra):
                response = self.action(**extra)
                self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.calls, [])

    def test_stale_checkpoint_uses_the_conflict_response(self):
        response = self.action(decision='next', version=3)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()['detail'], 'VERSION_CONFLICT')
