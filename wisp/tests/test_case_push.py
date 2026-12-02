import base64
import json
from pathlib import Path
import tempfile
import unittest

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils

from test_core import load_core

load_core()
from wisp_test_core import case_push, web_push
from wisp_test_core.case_lifecycle import CaseStore
from wisp_test_core.store import Store


def decode(value):
    return base64.urlsafe_b64decode(value + '=' * (-len(value) % 4))


def encode(value):
    return base64.urlsafe_b64encode(value).decode().rstrip('=')


# Public RFC 8291 section 5 interoperability fixture.
AUTH = 'BTBZMqHH6r4Tts7J_aSIgg'
CLIENT_KEY = ('BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcx'
              'aOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4')


class PushProtocolTests(unittest.TestCase):
    def test_ciphertext_matches_the_published_rfc8291_example(self):
        sender = ec.derive_private_key(int.from_bytes(decode('yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw')), ec.SECP256R1())
        wire = web_push.encrypt(b'When I grow up, I want to be a watermelon', decode(CLIENT_KEY), decode(AUTH),
                                salt=decode('DGv6ra1nlYgDCS1FRnbzlw'), sender=sender)
        self.assertEqual(encode(wire),
                         'DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27ml'
                         'mlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPT'
                         'pK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN')

    def test_vapid_authentication_verifies_with_the_published_key_and_audience(self):
        now = 2_000_000
        key = ec.generate_private_key(ec.SECP256R1())
        authorization = web_push.authorization(key, 'https://web.push.apple.com/push/fixture', now,
                                                 'https://wisp.example.test/wisp/')
        token, public_key = authorization.removeprefix('vapid t=').split(', k=')
        header, claims, signature = token.split('.')
        self.assertEqual(json.loads(decode(header)), {'typ': 'JWT', 'alg': 'ES256'})
        self.assertEqual(json.loads(decode(claims)), {'aud': 'https://web.push.apple.com', 'exp': now + 43200,
                                                     'sub': 'https://wisp.example.test/wisp/'})
        sig = decode(signature)
        self.assertEqual(len(sig), 64)
        public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), decode(public_key))
        public.verify(utils.encode_dss_signature(int.from_bytes(sig[:32]), int.from_bytes(sig[32:])),
                      (header + '.' + claims).encode(), ec.ECDSA(hashes.SHA256()))


class CasePushTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.tasks = Store(self.root)
        self.now = 2_000_000
        self.cases = CaseStore(self.tasks, clock=lambda: self.now)
        self.sent = []
        self.status = 201
        self.push = self.reopen()

    def reopen(self):
        def send(endpoint, headers, wire):
            self.sent.append((endpoint, headers, wire))
            return self.status, None
        return case_push.CasePush(self.tasks, clock=lambda: self.now, send=send)

    def subscription(self, device):
        return {'endpoint': f'https://web.push.apple.com/push/{device}',
                'keys': {'p256dh': CLIENT_KEY, 'auth': AUTH}}

    def case(self, task):
        session = 'synthetic-chat-' + task
        self.tasks.create({'objective_id': task, 'session_id': session, 'status': 'TERMINATION_UNKNOWN'})
        return self.cases.start(task, session, 'support@example.test', 'Private synthetic subject', 'Synthetic draft body')

    def test_new_action_is_enqueued_once_per_device_and_survives_restart(self):
        self.case('before-opt-in')
        self.push.subscribe(self.subscription('desktop'))
        self.push.subscribe(self.subscription('ipad'))
        key = self.push.public_key()
        task = self.case('new-action')
        self.assertEqual(task['lifecycle_state'], 'ACTION_REQUIRED_USER')
        self.push.subscribe(self.subscription('desktop'))
        self.assertEqual(self.sent, [])
        self.assertEqual(self.reopen().public_key(), key)
        self.assertEqual(self.reopen().poll(), 2)
        self.assertEqual(self.push.poll(), 0)
        self.assertEqual({endpoint.rsplit('/', 1)[1] for endpoint, _, _ in self.sent}, {'desktop', 'ipad'})
        self.assertEqual({headers['Content-Encoding'] for _, headers, _ in self.sent}, {'aes128gcm'})
        self.assertEqual(len({row[1]['Topic'] for row in self.sent}), 1)
        self.assertNotIn(b'Private synthetic subject', self.sent[0][2])
        self.assertEqual((self.root / 'case-push.sqlite3').stat().st_mode & 0o777, 0o600)

    def test_offline_retry_becomes_due_and_410_removes_only_the_failed_device(self):
        subscription = self.subscription('gone')
        self.push.subscribe(subscription)
        self.case('still-actionable')
        self.status = 503
        self.assertEqual(self.push.poll(), 1)
        self.assertEqual(self.cases.notifications()['count'], 1)
        self.assertEqual(self.reopen().poll(), 0)
        self.now += 300
        self.status = 410
        self.assertEqual(self.reopen().poll(), 1)
        self.assertEqual(self.sent[0][1]['Topic'], self.sent[1][1]['Topic'])
        self.assertFalse(self.push.subscribed(subscription['endpoint']))
        self.case('later-action')
        self.assertEqual(self.reopen().poll(), 0)

    def test_resolved_or_superseded_action_is_not_retried(self):
        self.push.subscribe(self.subscription('desktop'))
        case = self.case('addressed')
        self.status = 503
        self.assertEqual(self.push.poll(), 1)
        self.cases.resolve(case['task_id'], case['session_id'], expected_version=case['version'])
        self.now += 300
        self.assertEqual(self.reopen().poll(), 0)
        self.assertEqual(len(self.sent), 1)

    def test_unsafe_endpoints_are_rejected_without_sending(self):
        for endpoint in ('http://web.push.apple.com/push/fixture', 'https://127.0.0.1/push/fixture',
                         'https://web.push.apple.com@127.0.0.1/push/fixture',
                         'https://web.push.apple.com/somewhere#secret',
                         'https://web.push.apple.com.evil.example/push/fixture',
                         'https://web.push.apple.com:8080/push/fixture'):
            with self.subTest(endpoint=endpoint), self.assertRaisesRegex(ValueError, '^PUSH_ENDPOINT_INVALID$'):
                self.push.subscribe({**self.subscription('foo'), 'endpoint': endpoint})
        self.case('secure')
        self.assertEqual(self.push.poll(), 0)

    def test_subscription_api_only_returns_public_material_and_rejects_cross_site(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from wisp_test_core import case_push_api

        app = FastAPI()
        case_push_api.mount(app, lambda: self.tasks)
        with TestClient(app) as client:
            url = '/case-push/subscription'
            subscription = self.subscription('synthetic-secret')
            public = client.get('/case-push').json()
            self.assertEqual(set(public), {'public_key'})
            self.assertEqual(len(decode(public['public_key'])), 65)
            rejected = client.put(url, json=subscription, headers={'sec-fetch-site': 'cross-site'})
            self.assertEqual(rejected.status_code, 403)
            self.assertFalse(self.push.subscribed(subscription['endpoint']))
            invalid = client.put(url, json={'endpoint': subscription['endpoint'], 'keys': {'auth': 'secret'}})
            self.assertEqual(invalid.status_code, 400)
            self.assertEqual(invalid.json(), {'detail': 'PUSH_KEYS_INVALID'})
            self.assertEqual(client.put(url, json=subscription).json(), {'enabled': True})
            self.assertEqual(client.post(url, json={'endpoint': subscription['endpoint']}).json(), {'enabled': True})
            self.assertEqual(client.request('DELETE', url, json={'endpoint': subscription['endpoint']}).json(),
                             {'enabled': False})
            self.assertFalse(self.push.subscribed(subscription['endpoint']))

    def test_parallel_worker_ticks_cannot_claim_the_same_delivery(self):
        from concurrent.futures import ThreadPoolExecutor

        self.push.subscribe(self.subscription('desktop'))
        self.case('one-action')
        with ThreadPoolExecutor(max_workers=2) as pool:
            attempted = list(pool.map(lambda _: self.reopen().poll(), range(2)))
        self.assertEqual(sorted(attempted), [0, 1])
        self.assertEqual(len(self.sent), 1)

    def test_installed_worker_delivers_after_startup_with_no_browser_request(self):
        from threading import Event
        from unittest.mock import patch
        from fastapi import APIRouter, FastAPI
        from fastapi.testclient import TestClient
        from wisp_test_core import case_push_api

        profile = self.root / 'installed-fixture'
        plugin = profile / 'plugins' / 'wisp-core'
        plugin.mkdir(parents=True)
        tasks = Store(profile / 'plugin-data' / 'wisp-core')
        cases = CaseStore(tasks, clock=lambda: self.now)
        case_push.CasePush(tasks, clock=lambda: self.now).subscribe(self.subscription('browser-closed'))
        tasks.create({'objective_id': 'background-case', 'session_id': 'closed-chat', 'status': 'TERMINATION_UNKNOWN'})
        case = cases.start('background-case', 'closed-chat', 'support@example.test', 'Private subject', 'Draft body')
        self.assertEqual(case['lifecycle_state'], 'ACTION_REQUIRED_USER')
        delivered = Event()
        observed = []

        def send(_endpoint, headers, wire):
            observed.append((headers['Content-Encoding'], len(wire)))
            delivered.set()
            return 201, None

        router = APIRouter(lifespan=case_push_api.lifespan(plugin))
        app = FastAPI()
        app.include_router(router, prefix='/api/plugins/wisp-core')
        with patch.object(case_push_api, '_service', side_effect=lambda store: case_push.CasePush(
                store, clock=lambda: self.now, send=send)), TestClient(app):
            self.assertTrue(delivered.wait(5), 'background lifespan did not deliver the pending action')
        self.assertEqual(len(observed), 1)
        self.assertEqual(observed[0][0], 'aes128gcm')
