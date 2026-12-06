"""Exercise native Wisp launch with isolated systemd, Hermes and browser fixtures."""
import argparse
from contextlib import redirect_stderr, redirect_stdout
import hashlib
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
import json
import os
from pathlib import Path
import socketserver
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from wisp import launcher
if sys.platform == 'linux':
    from wisp import app_mode, native_desktop


ORIGIN = 'http://127.0.0.1:18766'
TICKET = 'T' * 43
LAUNCH_URL = f'{ORIGIN}/webapp/launch#ticket={TICKET}'
PWA = Path(__file__).resolve().parent / 'pwa'


@unittest.skipUnless(sys.platform == 'linux', 'XDG launcher is a native Linux feature')
class DesktopIconTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='wisp icon ')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        command = self.root / 'wisp'
        command.touch(mode=0o700)
        data = self.root / 'xdg'
        self.desktop = data / 'applications/wisp.desktop'
        self.icon = data / 'icons/hicolor/512x512/apps/wisp.png'
        self.icon_data = (PWA / 'wisp-icon-512.png').read_bytes()
        environment = patch.dict(os.environ, {
            'WISP_COMMAND': str(command), 'XDG_DATA_HOME': str(data), 'HOME': str(self.root),
        })
        environment.start()
        self.addCleanup(environment.stop)

    def test_desktop_install_uses_the_checkout_pwa_icon(self):
        with redirect_stdout(StringIO()):
            self.assertEqual(app_mode.install_desktop(), 0)
        self.assertEqual(self.icon.read_bytes(), self.icon_data)

    def test_desktop_install_replaces_known_previous_icon_only_once(self):
        installed_source = self.root / 'wisp-icon-512.png'
        installed_source.write_bytes(self.icon_data)
        previous_icon = (PWA / 'wisp-icon-192.png').read_bytes()
        with (patch.object(app_mode, '__file__', str(self.root / 'app_mode.py')),
              patch.object(app_mode, 'PREVIOUS_DESKTOP_ICON_SHA256',
                           hashlib.sha256(previous_icon).hexdigest(), create=True),
              redirect_stdout(StringIO())):
            self.assertEqual(app_mode.install_desktop(), 0)
            launcher_mtime = self.desktop.stat().st_mtime_ns
            self.icon.write_bytes(previous_icon)

            self.assertEqual(app_mode.install_desktop(), 0)
            self.assertEqual(self.icon.read_bytes(), self.icon_data)
            self.assertEqual(self.desktop.stat().st_mtime_ns, launcher_mtime)

            icon_mtime = self.icon.stat().st_mtime_ns
            self.assertEqual(app_mode.install_desktop(), 0)
            self.assertEqual(self.icon.stat().st_mtime_ns, icon_mtime)

    def test_desktop_upgrade_recognizes_official_icons_but_preserves_a_custom_icon(self):
        known = ('667ff6ce2591c7bbe143d1f4fcea9cdb6a4d434ba4a8e32f404af3dbc6409822',
                 '43b46cffc819baa3df098d2234139e56b40ada540150d4d541bec99d64cd0493')
        self.icon.parent.mkdir(parents=True)
        self.icon.write_bytes(b'custom')
        with self.assertRaises(ValueError):
            app_mode.install_desktop()
        self.assertEqual(self.icon.read_bytes(), b'custom')
        for previous in known:
            self.icon.write_bytes(b'previous')
            with self.subTest(previous=previous), patch.object(app_mode.hashlib, 'sha256') as digest, redirect_stdout(StringIO()):
                digest.return_value.hexdigest.return_value = previous
                self.assertEqual(app_mode.install_desktop(), 0)
            self.assertEqual(self.icon.read_bytes(), self.icon_data)

    def test_desktop_icon_upgrade_refuses_a_symlinked_destination_directory(self):
        previous_icon = (PWA / 'wisp-icon-192.png').read_bytes()
        external_directory = self.root / 'external'
        external_directory.mkdir()
        external_icon = external_directory / self.icon.name
        external_icon.write_bytes(previous_icon)
        self.icon.parent.parent.mkdir(parents=True)
        self.icon.parent.symlink_to(external_directory, target_is_directory=True)
        with patch.object(app_mode, 'PREVIOUS_DESKTOP_ICON_SHA256', hashlib.sha256(previous_icon).hexdigest()):
            with self.assertRaises((OSError, ValueError)):
                app_mode.install_desktop()
        self.assertEqual(external_icon.read_bytes(), previous_icon)
        self.assertFalse(self.desktop.exists())


@unittest.skipUnless(sys.platform == 'linux', 'Native Wisp app mode uses Linux peer credentials')
class GatedAppModeTests(unittest.TestCase):
    def test_gated_webapp_starts_the_same_profiles_native_desktop_without_chromium(self):
        config = {'hermes_home': '/synthetic/wisp-profile', 'desktop_data':'/old/hermes', 'desktop': {'version': '0.23.2'}}
        with patch.dict(os.environ, {'DISPLAY': ':fixture'}), patch.object(app_mode, 'ready_gateway', return_value=42), \
                patch.object(app_mode, 'gateway_control', side_effect=AssertionError('native app requested a browser ticket')), \
                patch.object(app_mode.shutil, 'which', return_value=None), \
                patch.object(native_desktop, 'launch', return_value=0) as launched:
            args = argparse.Namespace(app_mode=True, command='open')
            self.assertEqual(launcher.run_command(args, None, config), 0)
        self.assertIs(launched.call_args.args[0], config)

    def test_gated_webapp_without_a_native_desktop_has_an_explicit_error(self):
        config = {'hermes_home': '/synthetic/wisp-profile'}
        launch = {'url': 'https://example.test/wisp/', 'private': False, 'expires_in_seconds': None, 'sign_in': True}
        with patch.dict(os.environ, {'DISPLAY': ':fixture'}), patch.object(app_mode, 'ready_gateway', return_value=42), \
                patch.object(app_mode, 'gateway_control', return_value=launch), \
                patch.object(app_mode.shutil, 'which', return_value='/synthetic/chromium'):
            args = argparse.Namespace(app_mode=True, command='open')
            with self.assertRaisesRegex(ValueError, '原生 Wisp 桌面'):
                launcher.run_command(args, None, config)


@unittest.skipUnless(sys.platform == 'linux', 'Native Wisp app mode uses Linux peer credentials')
class AppModeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='wisp app ')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / 'profile'
        self.home.mkdir(mode=0o700)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.active = self.root / 'active'
        self.trace = self.root / 'systemd'
        self.config = self.root / 'config.json'
        self.browser_trace = self.root / 'browser.json'
        self.requests = []
        self.url = LAUNCH_URL
        self.refuse_health_once = False
        self.healthy_requests = 0
        self.make_program('hermes', "raise SystemExit('unexpected legacy engine launch')")
        self.make_program('systemctl', '''
args = sys.argv[1:]
assert args[0] == '--user' and args[-1] == 'wisp-gateway.service'
with (root/'systemd').open('a') as log:
    print(args[1], file=log)
if args[1] == 'start':
    (root/'active').touch()
elif args[1] == 'show':
    active = (root/'active').exists()
    print('LoadState=loaded')
    print('ActiveState=active' if active else 'ActiveState=inactive')
    print('MainPID=' + (os.environ['TEST_GATEWAY_PID'] if active else '0'))
else:
    sys.exit(84)
''')
        self.make_program('google-chrome', '''
import subprocess
import time
from urllib.parse import unquote, urlsplit
args = sys.argv[1:]
if os.environ.get('TEST_FORWARD_LAUNCH'):
    env = {k: v for k, v in os.environ.items() if k != 'TEST_FORWARD_LAUNCH'}
    subprocess.Popen([sys.executable, '-c', 'import os,sys,time; time.sleep(.3); os.execv(sys.argv[1], sys.argv[1:])',
                      sys.argv[0], *args], env=env)
    sys.exit(0)
uri = next(arg.removeprefix('--app=') for arg in args if arg.startswith('--app='))
parts = urlsplit(uri)
if parts.scheme != 'file':
    print('fixture received a URL directly', uri)
    sys.exit(81)
page = Path(unquote(parts.path))
if os.environ.get('TEST_IGNORE_BOOTSTRAP'):
    (root/'ignored').write_text(str(page))
    sys.exit(0)
with page.open() as handle:
    st = page.stat()
    event = {'args': args, 'mode': st.st_mode & 0o777, 'owner': st.st_uid,
             'directory_mode': page.parent.stat().st_mode & 0o777, 'page': str(page),
             'contents': handle.read(), 'env_has_ticket': any('T' * 43 in value for value in os.environ.values())}
    with (root/'browser.json').open('a') as trace:
        print(json.dumps(event), file=trace)
    print(event['contents'])
''')
        self.config.write_text(json.dumps({
            'schema_version': 1, 'hermes': str(self.bin/'hermes'),
            'hermes_home': str(self.home), 'desktop_data': str(self.root/'desktop'),
            'webapp_dist': None,
        }))
        test = self

        class Control(socketserver.StreamRequestHandler):
            def handle(self):
                line = self.rfile.readline()
                if not line:
                    return
                request = json.loads(line)
                test.requests.append((request, test.healthy_requests))
                result = ({'state': 'serving', 'url': ORIGIN} if request['verb'] == 'webapp-status'
                          else {'url': test.url, 'private': False, 'expires_in_seconds': 60})
                response = {'protocol': 1, 'id': request['id'], 'ok': True, 'result': result}
                self.wfile.write(json.dumps(response).encode() + b'\n')

        control_path = self.home/'gateway.sock'
        self.serve(socketserver.UnixStreamServer(str(control_path), Control))
        control_path.chmod(0o600)

        class Health(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path != '/api/health' or not test.active.exists():
                    self.send_error(503)
                    return
                test.healthy_requests += 1
                if test.refuse_health_once and test.healthy_requests == 1:
                    self.send_error(503)
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"ok":true,"auth_required":false}')

            def log_message(self, *args):
                pass

        self.http = self.serve(ThreadingHTTPServer(('127.0.0.1', 0), Health))

    def serve(self, server):
        threading.Thread(target=server.serve_forever, daemon=True, kwargs={'poll_interval': .01}).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def make_program(self, name, body):
        program = self.bin/name
        program.write_text('#!' + sys.executable + '\nimport json,os,sys\nfrom pathlib import Path\n'
                           'root = Path(os.environ["TEST_WISP_ROOT"])\n' + body)
        program.chmod(0o700)

    def run_cli(self, *, peer_pid=None, **extra_env):
        def use_fixture_address(host, port, *args, **kwargs):
            self.assertEqual((host, port), ('127.0.0.1', 18766))
            return HTTPConnection(*self.http.server_address, *args, **kwargs)

        output = StringIO()
        env = dict(WISP_CONFIG=str(self.config), PATH=str(self.bin),
                   TEST_WISP_ROOT=str(self.root), TEST_GATEWAY_PID=str(peer_pid or os.getpid()),
                   DISPLAY=':fixture', XDG_DATA_HOME=str(self.root/'user-data'), **extra_env)
        with patch.dict(os.environ, env, clear=True), patch('http.client.HTTPConnection', use_fixture_address):
            with redirect_stdout(output), redirect_stderr(output):
                code = launcher.main([])
        return code, output.getvalue()

    def browser_events(self):
        return [json.loads(line) for line in self.browser_trace.read_text().splitlines()]

    def test_cold_launch_waits_then_uses_official_ticket_and_leaves_gateway_running(self):
        self.refuse_health_once = True
        code, output = self.run_cli()
        self.assertEqual(code, 0, output)
        calls = self.trace.read_text().splitlines()
        self.assertEqual(calls.count('start'), 1)
        self.assertNotIn('stop', calls)
        self.assertTrue(self.active.exists())
        self.assertEqual([request['verb'] for request, _ in self.requests], ['webapp-status', 'webapp-launch'])
        self.assertEqual(self.requests[-1][0]['params'], {})
        self.assertGreaterEqual(self.requests[-1][1], 2)
        event, = self.browser_events()
        args = event['args']
        self.assertNotIn(TICKET, ' '.join(args))
        self.assertFalse(event['env_has_ticket'])
        self.assertTrue(all(not arg.startswith('--remote-debugging') for arg in args))
        self.assertEqual((event['mode'], event['directory_mode'], event['owner']), (0o600, 0o700, os.getuid()))
        self.assertIn(LAUNCH_URL, event['contents'])
        self.assertFalse(Path(event['page']).exists())
        self.assertIn('--class=wisp', args)
        browser_dir = Path(next(arg.removeprefix('--user-data-dir=') for arg in args if arg.startswith('--user-data-dir=')))
        self.assertTrue(browser_dir.is_relative_to(self.root / 'user-data/wisp-desktop'))
        self.assertFalse((self.root / 'desktop').exists())
        self.assertEqual(browser_dir.stat().st_mode & 0o777, 0o700)
        self.assertNotIn(TICKET, output)

    def test_warm_launch_uses_the_running_unit_without_starting_another(self):
        self.active.touch()
        code, output = self.run_cli()
        self.assertEqual(code, 0, output)
        self.url = self.url.replace(TICKET, 'W' * 43)
        code, output = self.run_cli(TEST_FORWARD_LAUNCH='1')
        self.assertEqual(code, 0, output)
        self.assertNotIn('start', self.trace.read_text().splitlines())
        first, second = self.browser_events()
        self.assertNotEqual(first['page'], second['page'])
        self.assertIn(self.url, second['contents'])
        self.assertFalse(Path(second['page']).exists())

    def test_refuses_ticket_returned_for_a_different_origin(self):
        self.active.touch()
        self.url = LAUNCH_URL.replace('127.0.0.1', 'attacker.invalid')
        code, output = self.run_cli()
        self.assertEqual(code, 1, output)
        self.assertIn('安全的本機登入', output)
        self.assertNotIn(TICKET, output)
        self.assertFalse(self.browser_trace.exists())

    def test_unread_bootstrap_is_removed_when_the_browser_does_not_load_it(self):
        self.active.touch()
        with patch('wisp.app_mode.BOOTSTRAP_TIMEOUT', .3):
            code, output = self.run_cli(TEST_IGNORE_BOOTSTRAP='1')
        self.assertEqual(code, 1, output)
        self.assertIn('未讀取', output)
        self.assertNotIn(TICKET, output)
        self.assertFalse(Path((self.root/'ignored').read_text()).exists())

    def test_does_not_request_a_ticket_from_a_different_os_process(self):
        self.active.touch()
        code, output = self.run_cli(peer_pid=os.getpid()+1)
        self.assertEqual(code, 1, output)
        self.assertIn('systemd', output)
        self.assertEqual(self.requests, [])
        self.assertFalse(self.browser_trace.exists())
