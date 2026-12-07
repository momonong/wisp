"""Exercise the secretary routes served inside the Wisp authenticated plugin."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient


PLUGIN = Path(__file__).resolve().parents[1] / 'extensions/core/dashboard/plugin_api.py'
ENGINE = 'local-secretary-v1'
SYNTHETIC = [{'role': 'user', 'content': '先比對新版退款條文。'}]


class SecretaryAPITest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location('wisp_secretary_test_api', PLUGIN)
        cls.api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.api)
        app = FastAPI()
        app.include_router(cls.api.router)
        cls.client = TestClient(app)
        cls.root_module = cls.api.name

    def test_discovery_without_model_or_gmail_calls(self):
        # An absent profile-local configuration is not reported as executable.
        with patch('hermes_constants.get_hermes_home', return_value=Path('/wisp-nonexistent-test-profile')):
            response = self.client.get('/secretary/engines')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['cache-control'], 'private, no-store')
        self.assertEqual(response.json()['engines'][0]['id'], ENGINE)
        self.assertEqual(response.json()['engines'][0]['status'], 'unconfigured')

    def test_direct_review_calls_tool_free_backend_and_does_not_store(self):
        profile = Path('/wisp-read-only-test-profile')
        result = {'engine': ENGINE, 'review': {'draft': '請提供現行條文全文。'}, 'action_required': True}
        with patch('hermes_constants.get_hermes_home', return_value=profile), \
                patch(self.root_module + '.local_secretary.review', return_value=result) as backend, \
                patch.object(self.api, 'get_service', side_effect=AssertionError('must not use case store')):
            answer = self.client.post('/secretary/review', json={'engine': ENGINE, 'messages': SYNTHETIC})
        self.assertEqual(answer.status_code, 200)
        body = answer.json()
        self.assertEqual({key:body[key] for key in result}, result)
        self.assertEqual(body['constraint_check']['status'], 'no_constraints')
        self.assertEqual(answer.headers['cache-control'], 'private, no-store')
        backend.assert_called_once_with(profile, ENGINE, SYNTHETIC)

    def test_provider_labels_cannot_hide_a_missing_constraint(self):
        result = {'engine': ENGINE, 'review': {'draft': '請寄回報價。', 'protections': ['不得簽兩年約']}}
        user = [{'role': 'user', 'content': '我不接受兩年綁約。'}]
        with patch('hermes_constants.get_hermes_home', return_value=Path('/wisp-read-only-test-profile')), \
                patch(self.root_module + '.local_secretary.review', return_value=result):
            answer = self.client.post('/secretary/review', json={'engine': ENGINE, 'messages': user})
        self.assertEqual(answer.status_code, 200)
        review = answer.json()
        self.assertEqual(review['review']['draft'], '請寄回報價。')
        self.assertEqual(review['constraint_check']['status'], 'review_required')
        self.assertIn('missing', [item['status'] for item in review['constraint_check']['items']])

    def test_invalid_body_has_no_private_data_echo(self):
        answer = self.client.post('/secretary/review',
                                  json={'messages': SYNTHETIC, 'unsupported': 'private input sentinel'})
        self.assertEqual(answer.status_code, 422)
        self.assertEqual(answer.json(), {'detail': 'SECRETARY_INPUT_INVALID'})
        self.assertNotIn('private input sentinel', answer.text)

    def test_an_inflight_request_is_reported_without_fallback(self):
        from importlib import import_module
        engine_module = import_module(self.root_module + '.local_secretary')
        with patch.object(engine_module, 'review', side_effect=engine_module.SecretaryError('SECRETARY_BUSY')):
            answer = self.client.post('/secretary/review', json={'engine': ENGINE, 'messages': SYNTHETIC})
        self.assertEqual(answer.status_code, 429)
        self.assertEqual(answer.json(), {'detail': 'SECRETARY_BUSY'})
