"""Exercise the native installed CLI, kernel listeners, file modes and SQLite."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent


class NativeDoctorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = self.root / 'profile'
        self.home.mkdir()
        self.config = self.root / 'config.json'
        self.engine = self.root / 'hermes'
        self.engine.write_text('#!/bin/sh\necho "Hermes v0.23.3"\n')
        self.engine.chmod(0o700)
        self.config.write_text(json.dumps(dict(schema_version=1, hermes=str(self.engine),
            hermes_home=str(self.home), desktop_data=str(self.root / 'desktop'), webapp_dist=None)))
        self.env = dict(os.environ, WISP_CONFIG=str(self.config), PATH=os.defpath)
        self.listener = self.listen('127.0.0.1')
        self.port = self.listener.getsockname()[1]
        self.settings('127.0.0.1')
        (self.home / 'gateway.pid').write_text(json.dumps({'pid': os.getpid()}))
        self.secret = secrets.token_hex(24)
        self.envfile = self.home / '.env'
        self.envfile.write_text('OPENAI_API_KEY=' + self.secret + '\n')
        self.envfile.chmod(0o600)
        self.core = self.home / 'plugins/wisp-core'
        self.mirror = self.home / 'desktop-plugins/wisp-core/plugin.js'
        for p in (self.core / 'desktop/plugin.js', self.mirror):
            p.parent.mkdir(parents=True)
            p.write_text('fixture frontend\n')
        modules = self.home / 'runtime-test/node_modules'
        self.bun = modules / 'bun/bin/bun.exe'
        self.sdk = modules / '@opencode/sdk/dist/index.js'
        self.worker = self.core / 'executor/opencode-worker.mjs'
        for p in (self.bun, self.sdk, self.worker):
            p.parent.mkdir(parents=True)
            p.write_text('')
        self.bun.write_text('#!/bin/sh\necho 1.4.4\n')
        self.bun.chmod(0o700)
        native_bun = modules / '@oven/bun-linux-x64/bin/bun'
        native_bun.parent.mkdir(parents=True)
        native_bun.write_bytes(self.bun.read_bytes())
        for path, version in ((self.bun, '1.4.4'), (native_bun, '1.4.4'), (self.sdk, '2.1.4')):
            (path.parents[1] / 'package.json').write_text(json.dumps({'version': version}))
        (self.core / 'runtime.json').write_text(json.dumps(dict(bun=str(self.bun), sdk=str(self.sdk),
            worker=str(self.worker), bun_version='1.4.4', opencode_version='2.1.4')))
        self.db = self.home / 'plugin-data/wisp-core/tasks.sqlite3'
        self.db.parent.mkdir(parents=True)
        with sqlite3.connect(self.db) as conn:
            conn.execute('CREATE TABLE tasks (body TEXT)')

    def listen(self, host):
        listener = socket.socket()
        self.addCleanup(listener.close)
        listener.bind((host, 0))
        listener.listen(1)
        return listener

    def settings(self, host):
        (self.home / 'config.yaml').write_text(json.dumps({'webapp':
            {'enabled': True, 'host': host, 'port': self.port}}))

    def cli(self, *args, binary=None):
        cmd = [str(binary)] if binary else [sys.executable, '-B', str(ROOT / 'launcher.py')]
        return subprocess.run([*cmd, *args], env=self.env, capture_output=True, text=True, timeout=15)

    def report(self, expected, binary=None):
        run = self.cli('doctor', '--json', binary=binary)
        self.assertNotIn(self.secret, run.stdout + run.stderr)
        self.assertEqual(run.returncode, 0 if expected else 1, run.stderr)
        obj = json.loads(run.stdout)
        self.assertEqual(obj['ready'], expected)
        return obj['checks']

    def test_real_kernel_listener_and_versioned_files_pass_without_modification(self):
        before = self.db.read_bytes()
        checks = self.report(True)
        for name in ('listener', 'frontend', 'runtime', 'env_permissions', 'database'):
            self.assertEqual(checks[name]['status'], 'ok')
        self.assertEqual(self.db.read_bytes(), before)

    def oauth_files(self, *, expiry='2100-01-01T00:00:00+00:00', scopes=None):
        client=self.home/'google_client_secret.json'
        token=self.db.parent/'gmail/token.json'
        token.parent.mkdir(exist_ok=True)
        client.write_text(json.dumps({'installed':{'client_id':'fixture-id','client_secret':self.secret}}))
        token.write_text(json.dumps({'client_id':'fixture-id','token':self.secret,'refresh_token':self.secret,
            'expiry':expiry,'scopes':scopes if scopes is not None else [
                'https://www.googleapis.com/auth/gmail.readonly','https://www.googleapis.com/auth/gmail.send']}))
        client.chmod(0o600);token.chmod(0o600)
        return client,token

    def gmail_report(self, *args):
        p=self.cli('doctor','--json',*args)
        self.assertNotIn(self.secret,p.stdout+p.stderr)
        value=json.loads(p.stdout)
        self.assertEqual(len(value['checks']),6)
        return p.returncode,value['capabilities']['gmail_oauth']

    def test_missing_gmail_is_distinct_from_host_readiness(self):
        code,gmail=self.gmail_report()
        self.assertEqual(code,0)
        self.assertEqual(gmail,{'state':'missing_client','ready':False,'network_checked':False})
        self.assertNotEqual(self.gmail_report('--require-gmail')[0],0)

    def test_doctor_distinguishes_client_installed_from_mailbox_authorized(self):
        _,token=self.oauth_files();token.unlink()
        code,gmail=self.gmail_report('--require-gmail')
        self.assertEqual((code,gmail['state']),(1,'missing_token'))
        self.assertIn('missing_token',self.cli('doctor').stdout)

    def test_strict_doctor_accepts_owner_only_complete_grant_without_network(self):
        _,token=self.oauth_files();before=token.stat().st_mtime_ns
        self.assertEqual(self.gmail_report('--require-gmail'),
                         (0,{'state':'ready','ready':True,'network_checked':False}))
        self.assertEqual(token.stat().st_mtime_ns,before)

    def test_refreshable_grant_is_identified_without_refreshing_it(self):
        _,token=self.oauth_files(expiry='2000-01-01T00:00:00+00:00');before=token.read_bytes()
        self.assertEqual(self.gmail_report('--require-gmail')[1]['state'],'expired_refreshable')
        self.assertEqual(token.read_bytes(),before)

    def test_missing_send_scope_fails_strict_mail_readiness(self):
        self.oauth_files(scopes=['https://www.googleapis.com/auth/gmail.readonly'])
        self.assertEqual(self.gmail_report('--require-gmail')[1]['state'],'missing_scope')
        self.assertNotEqual(self.gmail_report('--require-gmail')[0],0)

    def test_unsafe_mail_credential_fails_the_existing_permission_check(self):
        client,_=self.oauth_files();client.chmod(0o644)
        self.assertEqual(self.gmail_report(),(1,{'state':'unsafe_client','ready':False,'network_checked':False}))
        self.assertEqual(self.report(False)['env_permissions']['status'],'fail')

    def test_permissive_env_drift_corruption_and_wrong_bun_are_distinct(self):
        self.envfile.chmod(0o640)
        self.mirror.write_text('stale')
        self.db.write_bytes(b'invalid sqlite')
        self.bun.write_text('#!/bin/sh\necho 9.9.9\n')
        checks = self.report(False)
        for name in ('env_permissions', 'frontend', 'database', 'runtime'):
            self.assertEqual(checks[name]['status'], 'fail')
        human = self.cli('doctor')
        self.assertNotEqual(human.returncode, 0)
        self.assertNotIn(self.secret, human.stdout + human.stderr)

    def test_other_address_on_a_second_port_owned_by_the_same_gateway_fails(self):
        self.listen('127.0.0.2')
        self.assertEqual(self.report(False)['listener']['status'], 'fail')

    def test_socket_owner_and_yaml_bind_are_verified_independently(self):
        (self.home / 'gateway.pid').write_text('{"pid": 999999999}')
        self.assertNotEqual(self.report(False)['listener']['status'], 'ok')
        (self.home / 'gateway.pid').write_text(json.dumps({'pid': os.getpid()}))
        self.settings('0.0.0.0')
        self.assertEqual(self.report(False)['listener']['status'], 'fail')

    def test_invalid_config_produces_redacted_json(self):
        self.config.write_text(self.secret)
        run = self.cli('doctor', '--json')
        self.assertEqual(run.returncode, 1)
        self.assertFalse(json.loads(run.stdout)['ready'])
        self.assertNotIn(self.secret, run.stdout + run.stderr)

    def test_env_symlink_is_refused_even_with_correct_target_mode(self):
        target = self.root / 'other'
        self.envfile.rename(target)
        self.envfile.symlink_to(target)
        self.assertEqual(self.report(False)['env_permissions']['status'], 'fail')

    def test_checks_the_nested_wisp_database_for_corruption(self):
        database = self.db.parent / 'gmail/mail.sqlite3'
        database.parent.mkdir()
        database.write_bytes(b'corrupt fixture')
        self.assertEqual(self.report(False)['database']['detail'], 'sqlite_integrity')

    def test_integrity_check_keeps_a_closed_wal_snapshot_byte_identical(self):
        # A terminated writer leaves committed rows in the WAL. SQLite can
        # rebuild its index, but doctor must not create one in the real profile.
        subprocess.run([sys.executable, '-B', '-c',
            "import os, sqlite3, sys\n"
            "db=sqlite3.connect(sys.argv[1])\n"
            "db.execute('pragma journal_mode=wal')\n"
            "db.execute('insert into tasks values (?)', ('offline row',))\n"
            "db.commit()\nos._exit(0)", str(self.db)], check=True)
        self.db.with_name(self.db.name + '-shm').unlink(missing_ok=True)
        original = {p.name: p.read_bytes() for p in self.db.parent.iterdir()}
        self.assertIn(self.db.name + '-wal', original)
        self.assertEqual(self.report(True)['database']['count'], 1)
        self.assertEqual(original, {p.name: p.read_bytes() for p in self.db.parent.iterdir()})

    def test_checkout_upgrade_replaces_only_owned_launcher_and_preserves_profile(self):
        prefix = self.root / 'install'
        bindir = self.root / 'bin'
        prefix.mkdir()
        bindir.mkdir()
        binary = bindir / 'wisp'
        binary.write_text('#!/bin/sh\nexit 9\n')
        binary.chmod(0o755)
        (prefix / 'install-receipt.json').write_text(json.dumps(dict(command=str(binary),
            command_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(), config=str(self.config))))
        preserved = [p.read_bytes() for p in (self.config, self.db, self.envfile)]
        run = subprocess.run([sys.executable, '-B', str(ROOT / 'install.py'), '--from-checkout',
            '--prefix', str(prefix), '--bin-dir', str(bindir), '--config', str(self.config)],
            env=self.env, capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn('smoke', self.cli('--help', binary=binary).stdout)
        self.report(True, binary=binary)
        receipt = json.loads((prefix / 'install-receipt.json').read_bytes())
        self.assertEqual((Path(receipt['release']) / 'smoke.py').read_bytes(), (ROOT / 'smoke.py').read_bytes())
        self.assertEqual(preserved, [p.read_bytes() for p in (self.config, self.db, self.envfile)])


if __name__ == '__main__':
    unittest.main()
