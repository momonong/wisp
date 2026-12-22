"""Two existing subscriptions, one SQLite task. No network, credentials or real CLI."""
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from test_core import CORE


def snapshot(left=0.6):
    return dict(state='ready' if left else 'exhausted', checked_at=100,
                windows=[dict(seconds=18000, remaining=left, reset_at=800)])


class SubscriptionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location('wisp_subscription_api', CORE/'dashboard/plugin_api.py')
        cls.api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.api)
        cls.core = sys.modules[cls.api.name]
        cls.sub = cls.core.subscriptions
        cls.app = FastAPI()
        cls.app.include_router(cls.api.router)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        repo = root/'repo'
        repo.mkdir()
        (repo/'x.py').write_text('x=1\n')
        self.service = self.core.service.Service(root/'state', launch=lambda t: None)
        self.api.get_service = lambda: self.service
        self.store = self.service.store
        task = self.service.propose('chat', repo, dict(
            objective='PRIVATE_CARD', read_paths=['x.py'], allowed_paths=['x.py'],
            allowed_commands=[], provider='hermes-openai-codex', model='test-model'))
        self.ident = task['objective_id']
        self.store.update(self.ident, lambda t: t.update(status='REVIEW', candidate_fingerprint='f'*64))
        self.spec = dict(task_id=self.ident, session_id='chat', fingerprint='f'*64,
                         version=task['approval_version'], work='test', requested=None, prompt='write a test')
        self.salt = 'private-account'
        self.readings = {'codex': snapshot(), 'gemini': snapshot()}
        self.probes = []
        self.clock = patch.object(self.sub, '_now', return_value=100)
        self.now = self.clock.start()
        self.addCleanup(self.clock.stop)
        mock = patch.object(self.sub, '_probe', side_effect=self.probe)
        mock.start()
        self.addCleanup(mock.stop)
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    def probe(self, key, job):
        self.probes.append(key)
        return self.readings[key], self.salt

    def post(self, path, payload):
        response = self.client.post('/subscriptions/'+path, json=payload)
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response.headers['cache-control'])
        self.assertNotIn('private-account', response.text)
        self.assertNotIn('PRIVATE_CARD', response.text)
        return response.json()

    def plan(self, **changes):
        spec = dict(self.spec, **changes)
        data = self.post('preview', spec)
        self.assertTrue(data['selection'])
        return dict(spec=spec, selection=data['selection'])

    def test_no_work_on_lookup_preview_or_invalid_scope(self):
        self.assertEqual(self.post('limits', {}), self.readings)
        self.assertFalse(self.store.load(self.ident).get('agy_reviews'))
        self.probes.clear()
        for prompt in ('', '::wisp-task{}', 'a@b.org', 'bearer abc', 'token=secret',
                       '-----BEGIN PRIVATE KEY-----', 'x'*12001):
            self.assertEqual(self.post('preview', dict(self.spec, prompt=prompt))['blocked'], 'public_text_only')
        for change in (dict(fingerprint='a'*64), dict(version=5), dict(requested='api'), dict(extra=1)):
            self.assertIn('blocked', self.post('preview', dict(self.spec, **change)))
        with self.assertRaises(ValueError):
            self.sub.preview(self.store, self.spec, actor='delegated-operator')
        self.assertEqual(self.client.post('/subscriptions/preview', json=dict(self.spec, session_id='else')).status_code, 409)
        self.assertEqual(self.probes, [])
        self.assertEqual(self.post('preview', self.spec)['selection']['service'], 'gemini')
        self.assertFalse(self.store.load(self.ident).get('agy_reviews'))

    def test_auto_and_deliberate_manual_choices(self):
        self.readings['gemini'] = snapshot(.1)
        auto = self.post('preview', self.spec)
        self.assertEqual((auto['reason'], auto['selection']['service']), ('low', 'codex'))
        self.probes.clear()
        manual = self.post('preview', dict(self.spec, requested='gemini'))
        self.assertEqual((manual['reason'], manual['selection']['service']), ('manual', 'gemini'))
        self.assertEqual(self.probes, ['gemini'])
        self.readings['gemini'] = snapshot(0)
        self.assertIsNone(self.post('preview', dict(self.spec, requested='gemini'))['selection'])
        self.assertEqual(self.post('preview', self.spec)['reason'], 'exhausted')
        self.readings['codex'] = snapshot(0)
        self.assertIsNone(self.post('preview', self.spec)['selection'])

    def test_confirmation_pinned_to_text_user_version_model_and_live_quota(self):
        plan = self.plan()
        with patch.object(self.sub, '_gemini_text') as worker:
            for what, delta in [('spec', dict(prompt='different')), ('spec', dict(work='review')),
                                ('selection', dict(model='different')), ('selection', dict(approval='0'*64))]:
                changed = {**plan, what: dict(plan[what], **delta)}
                self.assertEqual(self.post('send', changed)['blocked'], 'preview_changed')
            self.now.return_value = 221
            self.assertEqual(self.post('send', plan)['blocked'], 'preview_changed')
            self.now.return_value = 102
            self.salt = 'different-account'
            self.assertEqual(self.post('send', plan)['blocked'], 'preview_changed')
            self.salt = 'private-account'
            self.readings['gemini'] = snapshot(0)
            self.assertEqual(self.post('send', plan)['blocked'], 'quota_changed')
            self.store.update(self.ident, lambda t: t.update(status='RUNNING'))
            self.assertEqual(self.post('send', plan)['blocked'], 'card_changed')
            worker.assert_not_called()
        self.assertFalse(self.store.load(self.ident).get('agy_reviews'))

    def test_lost_connection_and_concurrent_confirm_only_dispatch_once(self):
        plan = self.plan()
        receipt = dict(session_id='chat', task_id=self.ident, job=plan['selection']['job'])
        self.assertEqual(self.post('receipt', receipt)['status'], 'absent')
        start, finish = threading.Event(), threading.Event()
        def waiting(store, selection, account, prompt):
            self.assertEqual(prompt, 'write a test')
            start.set()
            if not finish.wait(8):
                raise TimeoutError()
            return 'answer', {'total_tokens': 0}

        with patch.object(self.sub, '_gemini_text', side_effect=waiting) as worker, ThreadPoolExecutor(1) as pool:
            future = pool.submit(self.post, 'send', plan)
            try:
                self.assertTrue(start.wait(5))
                self.assertEqual(self.store.load(self.ident)['agy_reviews'][0]['status'], 'unknown')
                self.assertEqual(self.post('receipt', receipt)['status'], 'inflight')
                self.assertEqual(self.service.public(self.store.load(self.ident))['agy_reviews'][0]['status'], 'inflight')
                self.assertEqual(self.post('send', plan)['status'], 'inflight')
                self.assertEqual(self.post('send', self.plan(requested='codex'))['blocked'], 'duplicate')
            finally:
                finish.set()
            self.assertEqual(future.result()['status'], 'completed')
            self.assertEqual(self.post('receipt', receipt)['status'], 'completed')
            self.assertEqual(self.post('send', plan)['status'], 'completed')
            worker.assert_called_once()
        self.assertEqual(self.client.post('/subscriptions/receipt', json=dict(receipt, session_id='x')).status_code, 409)
        task = self.store.load(self.ident)
        self.assertEqual(len(task['agy_reviews']), 1)
        self.assertEqual(task['requests_used'], 0)
        self.assertNotIn('write a test', json.dumps(task))
        visible = self.service.public(task)
        item = visible['agy_reviews'][0]
        self.assertEqual(set(item), {'provider','work','slot','version','fingerprint','status','response','reconciled'})
        self.assertNotIn('agy_reviews', self.core.model_card(visible))

    def test_unknown_never_replays_or_changes_service(self):
        plan = self.plan()
        with patch.object(self.sub, '_gemini_text', side_effect=TimeoutError('private-account')) as gemini, \
                patch.object(self.sub, '_codex_text') as codex:
            self.assertEqual(self.post('send', plan)['blocked'], 'unconfirmed')
            self.assertEqual(self.post('send', plan)['blocked'], 'unconfirmed')
            self.assertEqual(self.post('send', self.plan(requested='codex'))['blocked'], 'duplicate')
            self.assertEqual(self.post('send', self.plan(prompt='new'))['blocked'], 'pending')
            self.assertEqual(self.post('receipt', dict(session_id='chat',task_id=self.ident,
                job=plan['selection']['job']))['status'], 'unknown')
            gemini.assert_called_once()
            codex.assert_not_called()

    def test_account_ledger_with_api_legacy_and_partial_reporting(self):
        def legacy(task):
            task.update(requests_used=1, requests=[{'committed_at': 42,'usage': {'total_tokens': 7}}],
                        agy_reviews=[{'slot':'4090','status':'completed','response':'PRIVATE_ADVICE','usage':{}},
                                     {'slot':'local','provider':'codex','status':'unknown'}])
        self.store.update(self.ident, legacy)
        with patch.object(self.sub, '_gemini_text', return_value=('note', {'total_tokens':0})):
            self.assertEqual(self.post('send', self.plan())['status'], 'completed')
        with self.store.connection() as conn:
            other = dict(objective_id='1'*32, session_id='else', provider='hermes-openai-api',
                         requests_used=1, requests=[dict(committed_at=123, usage={'total_tokens':30})],
                         agy_reviews=[{'slot':'local','provider':'gemini','status':'completed','usage':{'total_tokens':23}}])
            conn.execute('INSERT INTO tasks VALUES (?,?,?)',(other['objective_id'],'else',json.dumps(other)))
        ledger = self.core.model_ledger.summary(self.store, 'chat')
        self.assertEqual(ledger['totals']['requests'], 2)
        self.assertEqual(ledger['totals']['tokens']['total_tokens'], 37)
        current = ledger['subscriptions']['current_session']
        self.assertEqual(current['codex'], dict(worker_requests=1,assignments=1,total_tokens=7,with_total_tokens=1,unconfirmed=1))
        self.assertEqual(current['gemini'],dict(worker_requests=0,assignments=2,total_tokens=0,with_total_tokens=1,unconfirmed=0))
        self.assertEqual(ledger['subscriptions']['profile']['gemini']['total_tokens'], 23)
        self.assertNotIn('PRIVATE_ADVICE', json.dumps(ledger))
        with patch.object(self.core, 'get_service', return_value=self.service), \
                patch.object(self.core, 'current_session', return_value='chat'), \
                patch.object(self.core, 'overview', return_value={}):
            self.probes.clear()
            result = json.loads(self.core.status({'overview': True}))
            self.assertEqual(result, {'overview': {'subscription_usage': current}})
            self.assertFalse(self.probes)


    def test_authorized_transport_only_plain_text_with_completed_terminal(self):
        def stream(model, *, reasoning_effort):
            self.assertEqual(model, 'gpt-6.3-astra')
            self.assertEqual(reasoning_effort, 'high')
            def call(payload, timeout):
                self.assertEqual(payload['body']['tools'], [])
                self.assertEqual(payload['body']['input'][0]['content'][0]['text'], 'write a test')
                self.assertNotIn('PRIVATE_CARD', json.dumps(payload))
                return dict(status=200, body=body)
            return call
        event = dict(type='response.completed', response=dict(status='completed', usage=dict(total_tokens=2),
                    output=[dict(type='message',role='assistant',content=[dict(type='output_text',text='reply')])]))
        body = 'data: ' + json.dumps(event) + '\n\n'
        plan = self.plan(work='implementation')
        result = self.sub.send(self.store, **plan, actor='human', codex_transport=stream)
        self.assertEqual(result['service'], 'codex')
        self.assertEqual(self.store.load(self.ident)['agy_reviews'][0]['usage'], {'total_tokens':2})
        body += body
        with self.assertRaises(self.sub.Unavailable):
            self.sub._codex_text('write a test', stream)


if __name__ == '__main__':
    unittest.main()
