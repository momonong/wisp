"""Run the browser hand-off against a synthetic, password-protected workspace."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import secrets
import sys
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'deploy'))
import browser_entry as entry


class Workspace(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        data = self.rfile.read(int(self.headers['Content-Length']))
        self.server.seen.append((self.path, self.headers, json.loads(data)))
        self.send_response(self.server.status)
        for name in self.server.names:
            self.send_header('Set-Cookie', f'__Secure-hermes_{name}_1234567890abcdef="demo=="; '
                             'Path=/wisp; Secure; HttpOnly; SameSite=lax')
        self.end_headers()
        self.wfile.write(b'{"ok":true,"next":"/wisp/"}')


class EntryTest(unittest.TestCase):
    def setUp(self):
        self.server = HTTPServer(('127.0.0.1', 0), Workspace)
        self.server.status = 200
        self.server.seen = []
        self.server.names = ['session_at', 'session_rt', 'session_provider', 'webapp_signin']
        thread = threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.password = secrets.token_urlsafe()
        self.port = self.server.server_port

    def test_only_fixed_login_and_native_session_cookies(self):
        cookies = entry.sign_in(self.password, self.port)
        self.assertEqual(len(cookies), 4)
        path, headers, payload = self.server.seen[0]
        self.assertEqual(path, '/auth/password-login')
        self.assertEqual(headers['X-Forwarded-Proto'], 'https')
        self.assertEqual(headers['X-Forwarded-Prefix'], '/wisp')
        self.assertNotIn('Cookie', headers)
        self.assertNotIn('Authorization', headers)
        self.assertTrue(secrets.compare_digest(payload.pop('password'), self.password))
        self.assertEqual(payload, dict(provider='basic', username='morris', next='/'))
        self.assertFalse(self.password in ''.join(cookies))

    def test_denial_outage_and_incomplete_cookies_never_establish_login(self):
        for status in (302, 401, 429, 503):
            self.server.status = status
            with self.assertRaises(entry.LoginError):
                entry.sign_in(self.password, self.port)
        self.server.status = 200
        self.server.names.pop()
        with self.assertRaises(entry.LoginError):
            entry.sign_in(self.password, self.port)
        self.assertEqual(len(self.server.seen), 5)

    def test_socket_requires_same_origin_post_and_ignores_client_secrets(self):
        import http.client
        import socket
        import tempfile
        from socketserver import UnixStreamServer

        with tempfile.TemporaryDirectory() as temp:
            path = str(Path(temp) / 'test.sock')
            with UnixStreamServer(path, entry.BrowserEntry) as server:
                server.password, server.port = self.password, self.port
                server.page, server.script = b'login', b'script'
                thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
                thread.start()
                try:
                    def request(method, target, headers, body=None):
                        with socket.socket(socket.AF_UNIX) as sock:
                            sock.settimeout(3)
                            sock.connect(path)
                            conn = http.client.HTTPConnection('localhost')
                            conn.sock = sock
                            conn.request(method, target, body=body, headers=headers)
                            response = conn.getresponse()
                            data = response.read()
                            return response.status, response.headers.get_all('Set-Cookie', []), data

                    route = '/wisp/auth/entry'
                    headers = {'Origin': 'https://wisp.momonong.me', 'X-Wisp-Enter': '1'}
                    for change in ({'Origin': 'null'}, {'Origin': 'https://momonong.me'},
                                   {'Sec-Fetch-Site': 'cross-site'}, {'X-Wisp-Enter': ''}):
                        self.assertEqual(request('POST', route, headers | change), (403, [], b''))
                    self.assertEqual(request('POST', route, {}), (403, [], b''))
                    self.assertEqual(request('POST', route, headers, b'{}'), (403, [], b''))
                    self.assertEqual(request('GET', route, headers), (404, [], b''))
                    self.assertEqual(request('GET', '/wisp/login?next=/', {}), (200, [], b'login'))
                    self.assertFalse(self.server.seen)
                    status, cookies, data = request('POST', route, headers | {'Cookie': 'untrusted=1'})
                    self.assertEqual((status, len(cookies), data), (204, 4, b''))
                    self.assertNotIn('Cookie', self.server.seen[0][1])
                    self.server.status = 401
                    self.assertEqual(request('POST', route, headers), (503, [], b''))
                finally:
                    server.shutdown()
                    thread.join(2)

    def test_refuse_a_different_process_on_forward_port(self):
        from unittest.mock import Mock, patch, mock_open
        sock = Mock()
        sock.getpeername.return_value = ('127.0.0.1', 18767)
        sock.getsockname.return_value = ('127.0.0.1', 4096)
        table = '0: 0100007F:494F 0100007F:1000 01 0 0 0 123\n'
        with patch('browser_entry.pwd.getpwnam') as user:
            user.return_value.pw_uid = 123
            with patch('builtins.open', mock_open(read_data=table)):
                entry.check_forward(sock)
            user.assert_called_once_with('wisp-forward')
            for invalid in (table.replace('123', '456'), table.replace('1000', '1001'), ''):
                with patch('builtins.open', mock_open(read_data=invalid)), self.assertRaises(entry.LoginError):
                    entry.check_forward(sock)
