"""Isolated FastAPI and loopback Gmail HTTP fixtures for gmail-browser.mjs."""

import argparse
import base64
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import secrets
import socket
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import parse_qs, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


SESSION = 'gmail-browser-fixture'
THREAD = 'fixture-thread-1'
FIRST = 'fixture-message-1'
LAST = 'fixture-message-2'
SCOPES = ['https://www.googleapis.com/auth/gmail.readonly', 'https://www.googleapis.com/auth/gmail.send']
SUBJECT = '會議改期｜合成驗收'


def encoded(text):
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip('=')


def fixture_message(ident, sender, text, parent=None):
    headers = {'From': sender, 'To': 'tester@example.invalid', 'Subject': SUBJECT,
               'Date': 'Thu, 1 Oct 2026 10:00:00 +0000', 'Message-ID': f'<{ident}@example.invalid>'}
    if parent:
        headers.update({'In-Reply-To': f'<{parent}@example.invalid>', 'References': f'<{parent}@example.invalid>'})
    return {'id': ident, 'threadId': THREAD, 'snippet': '這是簡短預覽', 'internalDate': '1790848800000',
            'payload': {'mimeType': 'multipart/alternative',
                        'headers': [{'name': key, 'value': value} for key, value in headers.items()],
                        'parts': [{'mimeType': 'text/plain', 'body': {'data': encoded(text)}},
                                  {'mimeType': 'text/html', 'body': {'data': encoded(f'<p>{text}</p>')}}]}}


@contextmanager
def gmail_server(receipt):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, code, value):
            data = json.dumps(value, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            url = urlsplit(self.path)
            base = '/gmail/v1/users/me'
            if url.path == f'{base}/profile':
                self.reply(200, {'emailAddress': 'tester@example.invalid'})
            elif url.path == f'{base}/threads':
                receipt['searched'].append(parse_qs(url.query).get('q', [''])[0])
                self.reply(200, {'threads': [{'id': THREAD, 'snippet': '這是簡短預覽'}], 'resultSizeEstimate': 1})
            elif url.path == f'{base}/threads/{THREAD}':
                format_name = parse_qs(url.query).get('format', [''])[0]
                receipt['thread_formats'].append(format_name)
                if format_name != 'full':
                    self.reply(400, {'error': 'fixture requires full thread'})
                    return
                messages = [fixture_message(FIRST, 'First <first@example.invalid>', '第一封：原訂週四下午兩點。'),
                            fixture_message(LAST, 'Last <last@example.invalid>', '第二封：改為週五上午十點。', FIRST)]
                self.reply(200, {'id': THREAD, 'historyId': '2', 'messages': messages})
            else:
                self.reply(404, {'error': 'fixture path unavailable'})

        def do_POST(self):
            content = self.rfile.read(int(self.headers.get('Content-Length', '0')))
            if self.path == '/token':
                if parse_qs(content.decode()).get('grant_type') != ['refresh_token']:
                    self.reply(400, {'error': 'fixture refresh token required'})
                    return
                receipt['oauth_refreshes'] += 1
                self.reply(200, {'access_token': secrets.token_urlsafe(25), 'expires_in': 3600,
                                 'token_type': 'Bearer', 'scope': ' '.join(SCOPES)})
                return
            if self.path != '/gmail/v1/users/me/messages/send':
                self.reply(404, {'error': 'fixture path unavailable'})
                return
            outgoing = json.loads(content)
            raw = outgoing['raw']
            message = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(raw + '=' * (-len(raw) % 4)))
            receipt['sent'].append({'threadId': outgoing.get('threadId'), 'to': str(message['To']),
                                    'subject': str(message['Subject']), 'inReplyTo': str(message['In-Reply-To']),
                                    'references': str(message['References']), 'body': message.get_body().get_content().strip()})
            self.reply(200, {'id': 'fixture-sent-message', 'threadId': THREAD})

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}'
        finally:
            server.shutdown()
            thread.join()


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class LoopbackGoogle:
    def __init__(self, origin):
        self.origin = origin
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def open(self, request, timeout):
        url = urlsplit(request.full_url)
        if url.scheme != 'https' or not (
            url.netloc == 'gmail.googleapis.com' and url.path.startswith('/gmail/v1/users/me/') or
            url.netloc == 'oauth2.googleapis.com' and url.path == '/token'
        ):
            raise AssertionError('Only synthetic OAuth and Gmail endpoints are allowed')
        target = self.origin + url.path + (f'?{url.query}' if url.query else '')
        loopback_request = Request(target, data=request.data, headers=dict(request.header_items()), method=request.get_method())
        return self.opener.open(loopback_request, timeout=timeout)


class ModelTools:
    def __init__(self):
        self.handlers = {}
        self.hooks = []

    def register_tool(self, *, name, handler, **kwargs):
        self.handlers[name] = handler

    def register_hook(self, name, hook, **kwargs):
        if name == 'pre_tool_call':
            self.hooks.append(hook)

    def register_middleware(self, name, callback):
        pass

    def register_system_prompt_section(self, *args, **kwargs):
        pass


def load_api(source):
    plugin_api = source/'wisp/extensions/core/dashboard/plugin_api.py'
    spec = importlib.util.spec_from_file_location('wisp_gmail_browser_api', plugin_api)
    api = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(api)
    return api


def provision(profile):
    client_id = 'wisp-synthetic.apps.googleusercontent.com'
    client_file=profile/'google_client_secret.json'
    client_file.write_text(json.dumps({'installed': {
        'client_id': client_id, 'client_secret': secrets.token_urlsafe(25),
        'auth_uri': 'https://accounts.google.com/o/oauth2/auth', 'token_uri': 'https://oauth2.googleapis.com/token',
        'redirect_uris': ['http://localhost'],
    }}), encoding='utf8')
    client_file.chmod(0o600)
    token = profile/'plugin-data/wisp-core/gmail/token.json'
    token.parent.mkdir(parents=True, exist_ok=True)
    token.write_text(json.dumps({'client_id': client_id, 'token': secrets.token_urlsafe(25),
                                 'refresh_token': secrets.token_urlsafe(25), 'scopes': SCOPES,
                                 'expiry': (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()}), encoding='utf8')
    token.chmod(0o600)


def make_app(api, profile, provider, receipt):
    from fastapi import FastAPI, HTTPException
    from fastapi.responses import HTMLResponse
    from gateway.session_context import scoped_current_session_id

    runtime = api.runtime
    core = sys.modules[runtime.__package__]
    oauth = importlib.import_module(runtime.__package__ + '.gmail_oauth')
    gmail = importlib.import_module(runtime.__package__ + '.gmail')
    transport = LoopbackGoogle(provider)
    runtime.get_gmail_service = lambda: gmail.GmailService(profile, oauth.GmailClient(profile, opener=transport))
    if hasattr(core, 'get_gmail_service'):
        core.get_gmail_service = runtime.get_gmail_service
    model = ModelTools()
    core.register(model)
    app = FastAPI()
    app.include_router(api.router, prefix='/api/plugins/wisp-core')

    @app.get('/', response_class=HTMLResponse)
    def index():
        return ('<!doctype html><html lang="zh-Hant"><meta charset="utf-8">'
                '<title>Wisp Gmail 合成驗收</title><div id="root"></div>'
                '<script src="/__fixture/bundle.js" defer></script></html>')

    @app.post('/__fixture/provision')
    def fixture_provision():
        provision(profile)
        return {'ok': True}

    @app.get('/__fixture/receipt')
    def fixture_receipt():
        return {**receipt, 'model_tools': sorted(name for name in model.handlers if 'mail' in name)}

    @app.post('/__fixture/model')
    def invoke_model_tool(payload: dict):
        if 'wisp_gmail' not in model.handlers:
            raise HTTPException(404, 'The model-facing Gmail tool is unregistered')
        with scoped_current_session_id(SESSION):
            outcome = model.handlers['wisp_gmail'](payload)
        return json.loads(outcome) if isinstance(outcome, str) else outcome

    @app.post('/__fixture/model/terminal')
    def fixture_model_terminal_gate(payload: dict):
        with scoped_current_session_id(SESSION):
            return [value for hook in model.hooks if (value := hook(
                tool_name='terminal', session_id=SESSION, user_message=payload['user_message']))]

    return app


def main():
    import uvicorn

    parser = argparse.ArgumentParser()
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--hermes-source', type=Path)
    args = parser.parse_args()
    if args.hermes_source:
        sys.path.insert(0, str(args.hermes_source.resolve()))
    receipt = {'searched': [], 'thread_formats': [], 'oauth_refreshes': 0, 'sent': []}
    with TemporaryDirectory(prefix='wisp-gmail-browser-') as directory, gmail_server(receipt) as provider:
        profile = Path(directory).resolve()
        os.environ['HERMES_HOME'] = str(profile)
        api = load_api(args.source.resolve())
        from hermes_constants import get_hermes_home

        assert get_hermes_home() == profile
        app = make_app(api, profile, provider, receipt)

        class FixtureServer(uvicorn.Server):
            async def startup(self, sockets=None):
                await super().startup(sockets=sockets)
                if self.started:
                    row = {'origin': f'http://127.0.0.1:{sockets[0].getsockname()[1]}', 'profile': str(profile)}
                    print(json.dumps(row), flush=True)

        server = FixtureServer(uvicorn.Config(app, log_level='warning', access_log=False))
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(('127.0.0.1', 0))

            def stop_after_parent_closes():
                sys.stdin.read()
                server.should_exit = True

            Thread(target=stop_after_parent_closes, daemon=True).start()
            server.run(sockets=[listener])


if __name__ == '__main__':
    main()
