import importlib.util
import json
from pathlib import Path
import unittest


spec = importlib.util.spec_from_file_location('wisp_private_access', Path(__file__).resolve().parents[1] / 'private_access.py')
access = importlib.util.module_from_spec(spec)
spec.loader.exec_module(access)


class PrivateAccessTests(unittest.TestCase):
    origin = 'https://workstation.example.ts.net'
    backend = 'http://127.0.0.1:18769'

    def test_only_exact_https_dns_origins_and_literal_loopback_backends(self):
        self.assertEqual(access.origin_url('https://wisp.momonong.me/'), 'https://wisp.momonong.me')
        self.assertEqual(access.backend_url('http://[::1]:23456'), 'http://[::1]:23456')
        for value in ('http://workstation.example.ts.net', 'https://*.example.ts.net', 'https://u:p@host.test',
                      'https://host.test/path', 'https://host.test/#secret', 'https://host.test?ticket=x',
                      'https://127.0.0.1', 'https://host.test:0'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                access.origin_url(value)
        for value in ('http://0.0.0.0:18769', 'http://192.0.2.1:18769', 'http://localhost:18769',
                      'http://127.0.0.1', 'http://127.0.0.1:18769/path'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                access.backend_url(value)

    def test_live_gateway_must_match_bind_auth_and_launch_origin(self):
        bind = 'LISTEN 0 256 127.0.0.1:18769 0.0.0.0:*'
        sign_in = 'Open the Webapp and sign in with your dashboard account: ' + self.origin + '/'
        def verify(bind=bind, gated=True, launch=sign_in, protected=401):
            return access.verify_gateway(self.origin, self.backend, 'Serving at ' + self.backend, bind, gated, launch, protected)
        verify()
        for inputs in ({'bind':bind.replace('127.0.0.1', '0.0.0.0')}, {'bind':bind+'\nLISTEN 0 10 [::]:18769 *:*'},
                       {'gated':False}, {'launch':sign_in.replace('workstation', 'different')},
                       {'launch':'http://127.0.0.1:18769/webapp/launch#ticket=fixture'}, {'protected':200}):
            with self.subTest(inputs=list(inputs)), self.assertRaises(ValueError):
                verify(**inputs)

    def test_public_proxy_uses_the_wisp_path_without_widening_origin_validation(self):
        url = 'https://momonong.me/wisp'
        self.assertEqual(access.public_url(url + '/'), url)
        with self.assertRaises(ValueError):
            access.origin_url(url)
        for suffix in ('/other', '/wisp//', '/wisp/child', '/wisp?query=1', '/wisp#fragment', '/%77isp'):
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                access.public_url('https://momonong.me' + suffix)
        bind = 'LISTEN 0 256 127.0.0.1:18769 0.0.0.0:*'
        sign_in = 'Open the Webapp and sign in with your dashboard account: '
        access.verify_gateway(url, self.backend, 'Serving at ' + self.backend, bind, True, sign_in + url + '/', 401)
        with self.assertRaises(ValueError):
            access.verify_gateway(url, self.backend, 'Serving at ' + self.backend, bind, True,
                                  sign_in + 'https://momonong.me/', 401)

    def test_serve_is_tailnet_only_idempotent_and_preserves_other_routes(self):
        dns = 'workstation.example.ts.net'
        status = {'BackendState':'Running', 'Self':{'DNSName':dns+'.'}}
        expected = {'TCP':{'443':{'HTTPS':True}}, 'Web':{dns+':443':{'Handlers':{'/':{'Proxy':self.backend}}}}}
        self.assertFalse(access.route_present(self.origin, self.backend, status, {}))
        self.assertFalse(access.route_present(self.origin, self.backend, status, None))
        self.assertTrue(access.route_present(self.origin, self.backend, status, expected))
        for data in ({'AllowFunnel':{dns+':443':True}}, {'TCP':{'443':{'TCPForward':'elsewhere'}}},
                     {'Web':{'other.example:443':{}}}, {'Foreground':{'other':expected}},
                     {**expected,'Web':{dns+':443':{'Handlers':{'/':{'Proxy':'http://127.0.0.1:9876'}}}}}):
            with self.subTest(data=list(data)), self.assertRaises(ValueError):
                access.route_present(self.origin, self.backend, status, data)
        for state in ({**status, 'BackendState':'NeedsLogin'}, {**status, 'Self':{'DNSName':'other.example.ts.net'}}):
            with self.assertRaises(ValueError):
                access.route_present(self.origin, self.backend, state, expected)

    def test_check_command_exercises_loopback_http_and_never_starts_serve(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread
        from unittest.mock import patch

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                if self.path == '/api/health':
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(json.dumps({'ok':True, 'auth_required':True}).encode())
                else:
                    self.send_response(401)
                    self.end_headers()
        with ThreadingHTTPServer(('127.0.0.1',0),Handler) as http:
            thread = Thread(target=http.serve_forever,daemon=True)
            thread.start()
            self.addCleanup(thread.join, 2)
            backend = 'http://127.0.0.1:' + str(http.server_port)
            output = ['Serving at ' + backend, 'LISTEN 0 128 ' + backend[7:] + ' 0.0.0.0:*',
                      'Open the Webapp and sign in with your dashboard account: ' + self.origin + '/']
            try:
                with patch.object(access, 'command', side_effect=output) as runner:
                    access.check(self.origin, backend, ['wisp'], ['ss'])
                    self.assertEqual(runner.call_count, 3)
            finally:
                http.shutdown()
