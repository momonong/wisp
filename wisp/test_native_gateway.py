"""Run the deployment templates against disposable profiles and loopback servers."""
import base64
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest


DEPLOY = Path(__file__).resolve().with_name('deploy')
HOST = 'wisp.example.test'
ORIGIN = 'https://' + HOST


class NativeGatewayTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.profile = self.root / 'private-wisp'
        self.profile.mkdir()
        self.port = '29000'
        self.config = self.root / 'wisp.json'
        engine = self.root / 'hermes test engine'
        engine.write_text(
            '#!/usr/bin/python3\n'
            'import json, os, sys\n'
            'print(json.dumps({"home": os.environ.get("HERMES_HOME"), "argv": sys.argv[1:],\n'
            '                  "profile": os.environ.get("HERMES_PROFILE")}))\n',
            encoding='utf-8',
        )
        engine.chmod(0o700)
        self.config.write_text(json.dumps({
            'schema_version': 1, 'hermes': str(engine), 'hermes_home': str(self.profile),
            'desktop_data': str(self.root / 'desktop'), 'webapp_dist': None,
        }), encoding='utf-8')
        module = self.root / 'gateway'
        source = self.root / 'hermes-source'
        reader = source / 'gateway'
        reader.mkdir(parents=True)
        module.mkdir()
        (module / '__init__.py').write_text(f'__path__ = [{str(reader)!r}]\n', encoding='utf-8')
        (source / 'fixture_root_config.py').write_text('ROOT_IMPORT_AVAILABLE = True\n', encoding='utf-8')
        (reader / 'webapp_listener.py').write_text(
            'import json, os\n'
            'from types import SimpleNamespace\n'
            'def webapp_settings(home):\n'
            '    from fixture_root_config import ROOT_IMPORT_AVAILABLE\n'
            '    assert ROOT_IMPORT_AVAILABLE\n'
            '    assert str(home) == os.environ["HERMES_HOME"]\n'
            '    data = json.loads((home / "webapp.json").read_text())\n'
            '    return SimpleNamespace(**data)\n',
            encoding='utf-8',
        )
        self.env = {'PATH': os.defpath, 'HOME': str(self.root), 'PYTHONPATH': str(self.root),
                    'HERMES_HOME': str(self.root / 'unrelated'), 'HERMES_PROFILE': 'another-profile'}

    def run_gateway(self, expected_url=ORIGIN, **overrides):
        settings = {'enabled': True, 'host': '127.0.0.1', 'port': int(self.port), 'public_url': ORIGIN}
        (self.profile / 'webapp.json').write_text(json.dumps(settings | overrides), encoding='utf-8')
        entrypoint = DEPLOY / 'native_gateway.py'
        self.assertTrue(entrypoint.is_file(), 'The foreground service entrypoint is missing')
        return subprocess.run(
            [sys.executable, '-B', str(entrypoint), str(self.config), expected_url, self.port],
            capture_output=True, text=True, env=self.env, timeout=5,
        )

    def test_uses_only_wisp_profile_and_execs_the_foreground_gateway(self):
        result = self.run_gateway()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            'home': str(self.profile), 'profile': None,
            'argv': ['gateway', 'run', '--no-supervise', '--external-supervisor'],
        })

    def test_refuses_misconfigured_listener_before_executing_hermes(self):
        for overrides in ({'host': '0.0.0.0'}, {'public_url': ''}, {'public_url': 'https://other.example.test'},
                          {'port': 29001}, {'enabled': False}):
            with self.subTest(overrides=overrides):
                result = self.run_gateway(**overrides)
                self.assertEqual(result.returncode, 78)
                self.assertEqual(result.stdout, '')

    def test_accepts_wisp_path_only_when_it_matches_the_profile_public_url(self):
        url = 'https://example.test/wisp'
        result = self.run_gateway(expected_url=url + '/', public_url=url)
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.run_gateway(expected_url=url, public_url='https://example.test')
        self.assertEqual(result.returncode, 78)

    def test_foreground_entrypoint_refuses_an_unfinished_profile_migration(self):
        self.config.with_name('.wisp.json.profile-migration.json').write_text('{}')
        result = self.run_gateway()
        self.assertEqual(result.returncode, 78)
        self.assertEqual(result.stdout, '')

    def test_running_engine_keeps_the_home_lock_after_exec(self):
        engine = Path(json.loads(self.config.read_text())['hermes'])
        engine.write_text(
            '#!/usr/bin/python3\n'
            'import fcntl, os\n'
            'fd = os.open(os.environ["HERMES_HOME"], os.O_RDONLY | os.O_DIRECTORY)\n'
            'try: fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)\n'
            'except BlockingIOError: print("locked")\n'
            'else: print("unlocked")\n')
        result = self.run_gateway()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'locked')

    @unittest.skipUnless(shutil.which('systemd-analyze'), 'systemd-analyze is unavailable')
    def test_systemd_user_unit_verifies(self):
        unit = DEPLOY / 'wisp-gateway.service'
        self.assertTrue(unit.is_file(), 'The systemd user service template is missing')
        runtime = self.root / 'systemd-runtime'
        runtime.mkdir(mode=0o700)
        result = subprocess.run(
            ['systemd-analyze', '--user', '--man=no', '--generators=no', 'verify', str(unit)],
            capture_output=True, text=True, timeout=10, env=self.env | {'XDG_RUNTIME_DIR': str(runtime)},
        )
        self.assertEqual(result.returncode, 0, result.stderr)


class Upstream(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.calls.append((self.path, dict(self.headers)))
        if self.headers.get('Upgrade', '').lower() == 'websocket':
            key = self.headers['Sec-WebSocket-Key'] + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
            accept = base64.b64encode(hashlib.sha1(key.encode('ascii')).digest()).decode('ascii')
            self.send_response(101)
            self.send_header('Upgrade', 'websocket')
            self.send_header('Connection', 'Upgrade')
            self.send_header('Sec-WebSocket-Accept', accept)
            self.end_headers()
            self.wfile.write(b'\x81\x04wisp')
            self.close_connection = True
        else:
            body = b'synthetic upstream'
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'public, max-age=3600')
            self.end_headers()
            self.wfile.write(body)


@unittest.skipUnless(shutil.which('caddy'), 'Caddy is unavailable')
class CaddyGatewayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        snippet = DEPLOY / 'wisp-gateway.caddy'
        if not snippet.is_file():
            raise AssertionError('The Caddy authentication and reverse proxy snippet is missing')

        work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        root = Path(work.name)
        server = ThreadingHTTPServer(('127.0.0.1', 0), Upstream)
        server.calls = []
        cls.calls = server.calls
        cls.addClassCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        cls.addClassCleanup(server.shutdown)
        with socket.socket() as port_picker:
            port_picker.bind(('127.0.0.1', 0))
            cls.port = port_picker.getsockname()[1]

        password = secrets.token_urlsafe(24)
        cls.authorization = 'Basic ' + base64.b64encode(f'wisp-test:{password}'.encode()).decode()
        env = {'PATH': os.defpath, 'HOME': str(root), 'XDG_CONFIG_HOME': str(root), 'XDG_DATA_HOME': str(root),
               'WISP_PUBLIC_HOST': HOST, 'WISP_RELAY_PORT': str(server.server_port),
               'WISP_CADDY_LISTEN_PORT': str(cls.port), 'WISP_CADDY_AUTH_FILE': str(root / 'users')}
        hashed = subprocess.run(['caddy', 'hash-password', '--algorithm', 'bcrypt', '--bcrypt-cost', '4'],
                                input=password + '\n', capture_output=True, text=True, env=env, timeout=15)
        if hashed.returncode != 0 or not hashed.stdout.strip():
            raise AssertionError('Caddy did not produce a disposable account hash')
        account_file = Path(env['WISP_CADDY_AUTH_FILE'])
        account_file.touch(mode=0o600)
        account_file.write_text(f'wisp-test {hashed.stdout.strip()}\n', encoding='utf-8')

        config = root / 'Caddyfile'
        config.write_text(f'''{{
    admin off
    auto_https off
}}
import {snippet}
http://:{cls.port} {{
    bind 127.0.0.1
    @home host home.example.test
    respond @home "shared homepage"
    respond 403
}}
''', encoding='utf-8')
        cls.config = config
        cls.env = env
        cls.root = root
        validate = subprocess.run(['caddy', 'validate', '--config', str(config)],
                                  capture_output=True, env=env, timeout=15)
        if validate.returncode:
            raise AssertionError('Caddy rejected the disposable route configuration')
        process = subprocess.Popen(['caddy', 'run', '--config', str(config)],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, env=env)
        cls.addClassCleanup(cls.stop, process)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and process.poll() is None:
            try:
                with socket.create_connection(('127.0.0.1', cls.port), timeout=0.2):
                    return
            except OSError:
                time.sleep(0.02)
        raise AssertionError('Disposable Caddy did not start')

    @staticmethod
    def stop(process):
        if process.poll() is None:
            process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)

    def request(self, path, headers=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=3)
        try:
            connection.request('GET', path, headers={'Host': HOST, 'X-Forwarded-Proto': 'https'} | (headers or {}))
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def upgrade(self, headers):
        fields = {'Host': HOST, 'X-Forwarded-Proto': 'https', 'Upgrade': 'websocket',
                  'Connection': 'Upgrade', 'Sec-WebSocket-Version': '13',
                  'Sec-WebSocket-Key': base64.b64encode(secrets.token_bytes(16)).decode()}
        request_headers = (fields | headers).items() if isinstance(headers, dict) else [*fields.items(), *headers]
        request = 'GET /api/ws HTTP/1.1\r\n' + ''.join(f'{k}: {v}\r\n' for k, v in request_headers) + '\r\n'
        with socket.create_connection(('127.0.0.1', self.port), timeout=3) as conn:
            conn.sendall(request.encode('ascii'))
            with conn.makefile('rb') as response:
                status = int(response.readline().split()[1])
                while response.readline() not in (b'\r\n', b''):
                    pass
                frame = response.read(6) if status == 101 else None
                return status, frame

    def test_anonymous_browser_routes_do_not_reach_upstream(self):
        before = len(self.calls)
        for path in ('/', '/assets/app.js', '/manifest.webmanifest', '/wisp-sw.js', '/webapp/launch',
                     '/api/health', '/api/plugins/wisp-core/tasks', '/auth/callback', '/unrecognized'):
            with self.subTest(path=path):
                status, headers, _ = self.request(path)
                self.assertEqual(status, 401)
                self.assertIn('Basic ', headers['Www-Authenticate'])
        self.assertEqual(len(self.calls), before)

    def test_shared_homepage_remains_anonymous_on_another_host(self):
        before = len(self.calls)
        status, _, body = self.request('/', {'Host': 'home.example.test'})
        self.assertEqual((status, body), (200, b'shared homepage'))
        self.assertEqual(len(self.calls), before)

    def test_missing_account_file_prevents_caddy_configuration_load(self):
        env = self.env | {'WISP_CADDY_AUTH_FILE': str(self.root / 'absent-users')}
        result = subprocess.run(['caddy', 'validate', '--config', str(self.config)],
                                capture_output=True, env=env, timeout=15)
        self.assertNotEqual(result.returncode, 0)

    def test_identity_headers_and_invalid_credentials_do_not_grant_access(self):
        before = len(self.calls)
        status, _, _ = self.request('/api/health', {
            'Authorization': 'Basic invalid', 'X-Forwarded-User': 'owner', 'Remote-User': 'owner',
            'Cf-Access-Authenticated-User-Email': 'owner@example.test', 'X-Auth-Request-User': 'owner',
        })
        self.assertEqual(status, 401)
        self.assertEqual(len(self.calls), before)

    def test_valid_access_preserves_path_and_cookie_and_rebuilds_proxy_headers(self):
        status, headers, body = self.request('/assets/app.js?build=1', {
            'Authorization': self.authorization, 'Origin': ORIGIN, 'Forwarded': 'proto=http;host=invalid',
            'X-Forwarded-Host': 'invalid', 'X-Forwarded-Port': '80', 'X-Forwarded-For': '192.0.2.65',
            'X-Forwarded-User': 'invalid', 'X-Real-Ip': '192.0.2.65', 'Cf-Connecting-Ip': '192.0.2.65',
            'X-Original-Uri': '/alternate', 'Cookie': 'fixture=present',
        })
        self.assertEqual((status, body), (200, b'synthetic upstream'))
        self.assertEqual(headers['Cache-Control'], 'private, no-store')
        path, forwarded = self.calls[-1]
        self.assertEqual(path, '/assets/app.js?build=1')
        self.assertEqual(forwarded['Host'], HOST)
        self.assertEqual(forwarded['X-Forwarded-Host'], HOST)
        self.assertEqual(forwarded['X-Forwarded-Proto'], 'https')
        self.assertEqual(forwarded['X-Forwarded-Port'], '443')
        self.assertEqual(forwarded['Cookie'], 'fixture=present')
        for name in ('Authorization', 'Forwarded', 'X-Forwarded-For', 'X-Forwarded-User', 'X-Real-Ip',
                     'Cf-Connecting-Ip', 'X-Original-Uri'):
            self.assertFalse(name in forwarded, f'{name} reached the upstream')

    def test_authenticated_wrong_host_origin_or_insecure_scheme_is_denied(self):
        before = len(self.calls)
        for headers in ({'Host': 'wrong.example.test'}, {'Origin': 'null'},
                        {'Origin': 'http://' + HOST}, {'Origin': ORIGIN + '.wrong'},
                        {'X-Forwarded-Proto': 'http'}, {'X-Forwarded-Proto': 'https,http'}):
            with self.subTest(headers=headers):
                status, _, _ = self.request('/', {'Authorization': self.authorization} | headers)
                self.assertEqual(status, 403)
        self.assertEqual(len(self.calls), before)

    def test_websocket_requires_access_and_trusted_origin_then_transfers_frames(self):
        before = len(self.calls)
        self.assertEqual(self.upgrade({'Origin': ORIGIN}), (401, None))
        self.assertEqual(self.upgrade({'Authorization': self.authorization}), (403, None))
        self.assertEqual(self.upgrade({'Authorization': self.authorization, 'Origin': 'null'}), (403, None))
        self.assertEqual(self.upgrade([('Authorization', self.authorization), ('Origin', ORIGIN),
                                      ('Origin', 'https://wrong.example.test')]), (403, None))
        self.assertEqual(len(self.calls), before)
        self.assertEqual(self.upgrade({'Authorization': self.authorization, 'Origin': ORIGIN}), (101, b'\x81\x04wisp'))
        self.assertEqual(self.calls[-1][0], '/api/ws')


if __name__ == '__main__':
    unittest.main()
