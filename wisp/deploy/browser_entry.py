"""One Wisp workspace, reachable only from Caddy's authenticated browser route."""
import http.client
import json
import os
from pathlib import Path
import pwd
import re
import socket
from http.server import BaseHTTPRequestHandler
from socketserver import UnixStreamServer


class LoginError(Exception):
    """The upstream did not establish a complete Webapp session."""


def check_forward(sock):
    # An unprivileged process could bind the high port during an SSH outage.
    # Check the accepted socket, not just a pre-connect snapshot of the listener.
    endpoint = '0100007F:%04X'
    server = endpoint % sock.getpeername()[1]
    client = endpoint % sock.getsockname()[1]
    uid = str(pwd.getpwnam('wisp-forward').pw_uid)
    with open('/proc/net/tcp', encoding='ascii') as connections:
        for row in connections:
            fields = row.split()
            if fields[1:4] == [server, client, '01'] and fields[7] == uid:
                return
    raise LoginError()


def sign_in(password, port=18767):
    # The SSH forward terminates at the existing 4090 Webapp. Never pass on browser
    # credentials, cookies (especially native OAuth state), URLs or request bodies.
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=6)
    try:
        conn.connect()
        if port == 18767:
            check_forward(conn.sock)
        conn.request('POST', '/auth/password-login', json.dumps({
            'provider': 'basic', 'username': 'morris', 'password': password, 'next': '/',
        }), {'Host': 'momonong.me', 'Origin': 'https://momonong.me',
             'X-Forwarded-Proto': 'https', 'X-Forwarded-Prefix': '/wisp',
             'Content-Type': 'application/json'})
        response = conn.getresponse()
        if response.status != 200 or json.loads(response.read(2048)) != {'ok': True, 'next': '/wisp/'}:
            raise LoginError()
        cookies = response.headers.get_all('Set-Cookie', [])
        names, homes = set(), set()
        for raw in cookies:
            parts = raw.split(';')
            match = re.fullmatch(r'__Secure-hermes_(session_at|session_rt|session_provider|webapp_signin)'
                                 r'_([0-9a-f]{16})=(?:"[a-zA-Z0-9_.=-]+"|[a-zA-Z0-9_.=-]+)', parts[0])
            attrs = {part.strip().lower() for part in parts[1:]}
            if (not match or not {'secure', 'httponly', 'samesite=lax', 'path=/wisp'} <= attrs
                    or any(re.split(r'\s*=', attr)[0] == 'domain' for attr in attrs)):
                raise LoginError()
            names.add(match[1])
            homes.add(match[2])
        if len(cookies) != 4 or len(names) != 4 or len(homes) != 1:
            raise LoginError()
        return cookies
    finally:
        conn.close()


class BrowserEntry(BaseHTTPRequestHandler):
    timeout = 8

    def log_message(self, *args):
        pass

    def reply(self, status, page=b'', cookies=()):
        self.send_response(status)
        self.send_header('Cache-Control', 'private, no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'self'; "
                         "style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; "
                         "base-uri 'none'; form-action 'none'")
        for cookie in cookies:
            self.send_header('Set-Cookie', cookie)
        kind = 'text/javascript' if self.path == '/wisp/entry.js' else 'text/html'
        self.send_header('Content-Type', kind + '; charset=utf-8')
        self.send_header('Content-Length', str(len(page)))
        self.end_headers()
        self.wfile.write(page)

    def do_GET(self):
        if self.path.partition('?')[0] == '/wisp/login':
            self.reply(200, self.server.page)
        elif self.path == '/wisp/entry.js':
            self.reply(200, self.server.script)
        else:
            self.reply(404)

    def do_POST(self):
        if (self.path != '/wisp/auth/entry' or self.headers.get_all('X-Wisp-Enter') != ['1']
                or self.headers.get_all('Origin') != ['https://wisp.momonong.me']
                or self.headers.get_all('Sec-Fetch-Site', ['same-origin']) != ['same-origin']
                or self.headers.get_all('Content-Length', ['0']) != ['0'] or 'Transfer-Encoding' in self.headers):
            return self.reply(403)
        try:
            cookies = sign_in(self.server.password, self.server.port)
        except (LoginError, OSError, KeyError, ValueError, http.client.HTTPException):
            return self.reply(503)
        self.reply(204, cookies=cookies)


def serve(sock, password, port=18767):
    with UnixStreamServer('', BrowserEntry, bind_and_activate=False) as server:
        server.socket.close()
        server.socket = sock
        server.password = password
        server.port = port
        server.page = Path(__file__).with_name('entry.html').read_bytes()
        server.script = Path(__file__).with_name('entry.js').read_bytes()
        server.serve_forever()


if __name__ == '__main__':
    if os.environ.get('LISTEN_PID') != str(os.getpid()) or os.environ.get('LISTEN_FDS') != '1':
        raise SystemExit('Requires the Wisp systemd socket')
    sock = socket.socket(fileno=3)
    if sock.family != socket.AF_UNIX or sock.getsockname() != '/run/wisp-entry.sock':
        raise SystemExit('Unexpected Wisp socket')
    secret = (Path(os.environ['CREDENTIALS_DIRECTORY']) / 'workspace').read_text().strip()
    if not secret:
        raise SystemExit('Missing workspace credential')
    serve(sock, secret)
