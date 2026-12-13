from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

WISP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WISP/'extensions/core'))
sys.path.insert(0, str(WISP/'deploy'))
from phone_devices import Denied, Devices, encode
import phone_pairing


class PhoneTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.now = 1000
        self.devices = Devices(Path(directory.name)/'devices.db', lambda: self.now)
        self.devices.initialize()
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.public = encode(self.key.public_key().public_bytes(serialization.Encoding.DER,
                             serialization.PublicFormat.SubjectPublicKeyInfo))
        self.pending = self.devices.begin(self.public)

    def signed(self, challenge, key=None):
        message = self.devices.signed_message(challenge, self.pending['device'])
        return encode((key or self.key).sign(message, ec.ECDSA(hashes.SHA256())))

    def approve(self):
        self.devices.approve(self.pending['code'])
        return self.devices.begin(self.public)['challenge']

    def test_requires_local_approval_and_fresh_signature(self):
        self.assertNotIn('challenge', self.devices.begin(self.public))
        with self.assertRaises(Denied):
            self.devices.approve('000')
        challenge = self.approve()
        with self.assertRaises(Denied):
            self.devices.issue(challenge, self.signed(challenge, ec.generate_private_key(ec.SECP256R1())))
        tokens = self.devices.issue(challenge, self.signed(challenge))
        with self.assertRaises(Denied):
            self.devices.issue(challenge, self.signed(challenge))
        self.assertTrue(self.devices.verify('edge',tokens['edge']))
        self.assertFalse(self.devices.verify('workspace',tokens['edge']))
        workspace, _ = self.devices.login(tokens['login'])
        with self.assertRaises(Denied):
            self.devices.login(tokens['login'])
        self.devices.revoke(self.pending['device'])
        self.assertFalse(self.devices.verify('edge',tokens['edge']))
        self.assertFalse(self.devices.verify('workspace',workspace))
        self.assertIn('code',self.devices.begin(self.public))

    def test_asset_verification_reads_while_another_device_pairs(self):
        nonce = self.approve()
        token = self.devices.issue(nonce, self.signed(nonce))['edge']
        writer = sqlite3.connect(self.devices.path)
        self.addCleanup(writer.close)
        writer.execute('BEGIN IMMEDIATE')
        self.assertIsNotNone(self.devices.verify('edge', token))

    def test_expiry(self):
        self.now += 601
        with self.assertRaises(Denied):
            self.devices.approve(self.pending['code'])
        self.pending = self.devices.begin(self.public)
        challenge = self.approve()
        self.now += 91
        with self.assertRaises(Denied):
            self.devices.issue(challenge,self.signed(challenge))
        challenge = self.devices.begin(self.public)['challenge']
        tokens = self.devices.issue(challenge,self.signed(challenge))
        self.now += 31
        with self.assertRaises(Denied):
            self.devices.login(tokens['login'])
        self.now += 3600
        self.assertFalse(self.devices.verify('edge',tokens['edge']))

    def test_concurrent_proof_consumed_once(self):
        challenge = self.approve()
        signature = self.signed(challenge)
        def issue(_):
            try:
                self.devices.issue(challenge,signature)
                return True
            except Denied:
                return False
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(pool.map(issue, range(4))), 1)

    def test_http_and_real_hermes_provider(self):
        from fastapi.testclient import TestClient
        from hermes_cli.dashboard_auth import InvalidCredentialsError
        from hermes_cli.dashboard_auth.routes import router
        from hermes_cli.dashboard_auth.middleware import gated_auth_middleware
        from hermes_cli.dashboard_auth.registry import register_global_provider, unregister_global_provider
        from fastapi import FastAPI
        import types
        package = types.ModuleType('phone_test_core')
        package.__path__ = [str(WISP/'extensions/core')]
        sys.modules[package.__name__] = package
        from phone_test_core.phone_provider import PhoneProvider
        provider = PhoneProvider(self.devices.path)
        provider.devices.clock = self.devices.clock
        register_global_provider(provider)
        self.addCleanup(unregister_global_provider, provider.name, provider)
        http = TestClient(phone_pairing.app(self.devices))
        self.assertEqual(http.get('/check').status_code,403)
        self.assertEqual(http.post('/approve',json={'code':self.pending['code']}).status_code,404)
        self.assertEqual(http.post('/begin',json={'public':self.public}).json(),self.pending)
        challenge = self.approve()
        response = http.post('/prove',json={'challenge':challenge,'signature':self.signed(challenge)})
        self.assertEqual(response.status_code,200)
        tokens = response.json()
        self.assertEqual(http.get('/check',headers={'Cookie':phone_pairing.EDGE_COOKIE+'='+tokens['edge']}).status_code,204)
        with self.assertRaises(InvalidCredentialsError):
            provider.complete_password_login(username='owner',password=tokens['login'])
        application = FastAPI()
        application.state.auth_required = True
        application.middleware('http')(gated_auth_middleware)
        application.include_router(router)
        client = TestClient(application,base_url='https://testserver')
        body = {'provider':'wisp-phone','username':'morris','password':tokens['login'],'next':'/'}
        response = client.post('/auth/password-login',json=body)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['ok'])
        self.assertTrue(any('HttpOnly' in c and 'Secure' in c for c in response.headers.get_list('set-cookie')))
        me = client.get('/api/auth/me')
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()['user_id'], 'morris')
        self.assertEqual(me.json()['provider'], 'wisp-phone')
        self.assertEqual(client.post('/auth/password-login',json=body).status_code,401)


if __name__=='__main__':
    unittest.main()
