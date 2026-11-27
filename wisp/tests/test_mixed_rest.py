import importlib.util
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from test_core import CORE


class MixedReviewRestTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('wisp_mixed_api', CORE / 'dashboard/plugin_api.py')
        api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(api)
        self.calls = []
        fake = SimpleNamespace(open_artifact=self.open_artifact, decide_manual=self.decide, revise_manual=self.revise)
        replacement = patch.object(api, 'get_service', return_value=fake)
        self.addCleanup(replacement.stop)
        replacement.start()
        app = FastAPI()
        app.include_router(api.router)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.task = {'session_id': 'chat-a', 'task_id': 'c' * 32, 'version': 4}
        self.review = {'review_id': 'report-figures', 'review_token': 'd' * 64}
        self.query = {**self.task, 'path': 'docs/報告.md', 'sha256': 'b' * 64}

    def open_artifact(self, session, task, version, path, sha256):
        self.calls.append(('open', session, task, version, path, sha256))
        if session != 'chat-a':
            raise ValueError('TASK_NOT_FOUND')
        return {'path': path, 'label': '報告', 'encoding': 'utf-8', 'media_type': 'text/markdown', 'content': '# 報告'}

    def decide(self, session, task, version, review, token, verdict, comment):
        self.calls.append(('manual', session, task, version, review, token, verdict, comment))
        return {'verdict': verdict}

    def revise(self, session, task, version, review, token):
        self.calls.append(('revise', session, task, version, review, token))
        return {'status': 'RUNNING'}

    def action(self, action, **extra):
        return self.client.post('/action', json={**self.task, **self.review, 'action': action, **extra})

    def test_preview_uses_bound_get_without_serving_active_content(self):
        response = self.client.get('/artifacts', params=self.query)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['content'], '# 報告')
        self.assertIn('application/json', response.headers['Content-Type'])
        self.assertIn('no-store', response.headers['Cache-Control'])
        self.assertEqual(self.calls[-1], ('open', 'chat-a', 'c' * 32, 4, 'docs/報告.md', 'b' * 64))
        self.assertEqual(self.client.get('/artifacts', params={**self.query, 'session_id':'chat-b'}).status_code, 409)
        self.assertEqual(self.client.get('/artifacts', params={**self.query, 'sha256':'bad'}).status_code, 422)

    def test_manual_decision_binds_comment_and_revise_passes_only_review_identity(self):
        for verdict in ('passed', 'changes_requested'):
            response = self.action('manual_review', verdict=verdict, comment='請補數字')
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['verdict'], verdict)
            self.assertEqual(self.calls[-1], ('manual', 'chat-a', 'c' * 32, 4, 'report-figures', 'd' * 64, verdict, '請補數字'))
        response = self.action('revise_manual')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.calls[-1], ('revise', 'chat-a', 'c' * 32, 4, 'report-figures', 'd' * 64))

    def test_manual_actions_reject_client_evidence_actor_and_unbound_fields(self):
        for action, extra in [('manual_review', {'verdict':'passed','actor':'human'}),
                              ('manual_review', {'verdict':'passed','evidence':{}}),
                              ('manual_review', {'verdict':'passed','review_token':''}),
                              ('manual_review', {'verdict':'wrong'}),
                              ('revise_manual', {'comment':'改用另一個目標'}),
                              ('revise_manual', {'verdict':'passed'}),
                              ('revise_manual', {'feedback':'改用另一個目標'})]:
            with self.subTest(action=action, extra=extra):
                response = self.action(action, **extra)
                self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.calls, [])
