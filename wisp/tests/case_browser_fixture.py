"""Loopback Gmail provider and persisted Wisp case for the browser acceptance."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib
import json
import os
from pathlib import Path
import socket
import sys
from threading import Thread
from urllib.parse import urlsplit
import uuid
from base64 import urlsafe_b64decode

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gmail_browser_fixture import LoopbackGoogle, encoded, load_api, provision


SESSION = 'wisp-browser-fixture-case'
SENDER = 'desk@example.invalid'
VENDOR = 'support@sugi.example.invalid'
THREAD = 'synthetic-sugi-thread'
SENT = 'synthetic-sugi-sent'
INBOUND = 'synthetic-sugi-inbound'
SUBJECT = '杉丘線材保固詢問'
INITIAL_REQUEST = '幫我聯絡杉丘保固，詢問線材接頭鬆脫怎麼處理。'
INITIAL_DRAFT = '杉丘客服您好，線材接頭無法固定。想請問保固檢測的方式，謝謝。'
REPLY = ('這條線材已過保固，無法免費更換。' if os.environ.get('WISP_TEST_CASE_ADVOCACY') == '1'
         else '您好，請問線材接頭是在什麼情境下鬆脫？能否補充接頭近照？謝謝。')
START = datetime(2026, 12, 2, 5, 30, tzinfo=timezone.utc).timestamp()


class FixtureMailbox:
    def __init__(self, profile):
        self.state_path = profile/'fixture_mailbox.json'
        if not self.state_path.exists():
            self.save({'clock': START, 'sent': [], 'receive_at': None, 'thread_reads': 0})

    def load(self):
        return json.loads(self.state_path.read_text())

    def save(self, state):
        candidate = self.state_path.with_suffix('.tmp')
        candidate.write_text(json.dumps(state, ensure_ascii=False))
        candidate.replace(self.state_path)

    def clock(self):
        return self.load()['clock']

    def advance(self, seconds):
        state = self.load()
        state['clock'] += seconds
        self.save(state)

    def deliver(self):
        state = self.load()
        assert len(state['sent']) == 1
        state['receive_at'] = self.clock() + 300
        self.save(state)

    def send(self, outbound):
        state = self.load()
        raw = outbound['raw']
        mail = BytesParser(policy=policy.default).parsebytes(urlsafe_b64decode(raw + '=' * (-len(raw) % 4)))
        assert str(mail['To']) == VENDOR
        index = len(state['sent'])
        assert outbound.get('threadId') == (THREAD if index else None)
        if index:
            assert str(mail['In-Reply-To']) == '<reply@sugi.example.invalid>'
            assert str(mail['References']).split() == [state['sent'][0]['message_id'], '<reply@sugi.example.invalid>']
        sent_id = f'{SENT}-{index + 1}' if index else SENT
        images = [{'filename': part.get_filename(), 'sha256': sha256(part.get_payload(decode=True)).hexdigest()}
                  for part in mail.iter_attachments()]
        receipt = {'id': sent_id, 'threadId': THREAD, 'message_id': str(mail['Message-ID']), 'raw': raw,
                   'attachments': images, 'body': mail.get_body().get_content(), 'at': self.clock()}
        state['sent'].append(receipt)
        self.save(state)
        return {'id': sent_id, 'threadId': THREAD}

    @staticmethod
    def message(ident, sender, target, text, timestamp, rfc_id, parent=None):
        headers = {'From': sender, 'To': target, 'Subject': SUBJECT, 'Message-ID': rfc_id}
        if parent:
            headers.update({'In-Reply-To': parent, 'References': parent})
        return {'id': ident, 'threadId': THREAD, 'internalDate': str(int(timestamp * 1000)),
                'labelIds': ['SENT' if sender == SENDER else 'INBOX'],
                'snippet': '合成預覽',
                'payload': {'mimeType': 'text/plain',
                            'headers': [{'name': name, 'value': value} for name, value in headers.items()],
                            'body': {'data': encoded(text)}}}

    def thread(self):
        state = self.load()
        state['thread_reads'] += 1
        self.save(state)
        assert state['sent']
        sent = state['sent'][0]
        messages = [self.message(SENT, SENDER, VENDOR, sent['body'], sent['at'], sent['message_id'])]
        received = state['receive_at']
        if received is not None and received <= state['clock']:
            messages.append(self.message(INBOUND, VENDOR, SENDER, REPLY, received,
                                         '<reply@sugi.example.invalid>', sent['message_id']))
        for sent in state['sent'][1:]:
            messages.append(self.message(sent['id'], SENDER, VENDOR, sent['body'], sent['at'], sent['message_id']))
        return {'id': THREAD, 'historyId': str(len(messages)), 'messages': messages}


@contextmanager
def provider(mailbox):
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
            path = urlsplit(self.path).path
            base = '/gmail/v1/users/me'
            if path == f'{base}/profile':
                self.reply(200, {'emailAddress': SENDER})
            elif path == f'{base}/threads/{THREAD}':
                self.reply(200, mailbox.thread())
            elif path.startswith(f'{base}/messages/'):
                message_id = path.rsplit('/', 1)[-1]
                sent = next(item for item in mailbox.load()['sent'] if item['id'] == message_id)
                self.reply(200, {'id': message_id, 'threadId': THREAD, 'labelIds': ['SENT'], 'raw': sent['raw']})
            else:
                self.reply(404, {'error': 'unexpected synthetic GET'})

        def do_POST(self):
            from gmail_browser_fixture import SCOPES
            data = self.rfile.read(int(self.headers.get('Content-Length', '0')))
            if self.path == '/token':
                self.reply(200, {'access_token': 'synthetic-oauth-access-token',
                                 'token_type': 'Bearer', 'scope': ' '.join(SCOPES), 'expires_in': 3600})
            elif self.path == '/gmail/v1/users/me/messages/send':
                self.reply(200, mailbox.send(json.loads(data)))
            else:
                self.reply(404, {'error': 'unexpected synthetic POST'})

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}'
        finally:
            server.shutdown()
            thread.join()


def make_app(api, profile, origin, mailbox):
    from fastapi import FastAPI
    from fastapi.responses import HTMLResponse
    from gateway.session_context import scoped_current_session_id
    from hermes_state import SessionDB

    runtime = api.runtime
    core = sys.modules[runtime.__package__]
    gmail = importlib.import_module(core.__name__ + '.gmail')
    oauth = importlib.import_module(core.__name__ + '.gmail_oauth')
    cases = importlib.import_module(core.__name__ + '.case_lifecycle')
    case_mail = importlib.import_module(core.__name__ + '.case_mail')
    core.case_context.now = mailbox.clock
    transport = LoopbackGoogle(origin)
    runtime.get_gmail_service = lambda: gmail.GmailService(profile, oauth.GmailClient(profile, opener=transport))
    runtime.get_case_store = lambda service: cases.CaseStore(service.store, clock=mailbox.clock)
    runtime.get_case_mail_service = lambda service: case_mail.CaseMailService(
        profile, runtime.get_case_store(service), gmail=runtime.get_gmail_service())
    with SessionDB(profile/'state.db') as transcript:
        if transcript.get_session(SESSION) is None:
            transcript.create_session(SESSION, 'desktop')

    app = FastAPI()
    app.include_router(api.router, prefix='/api/plugins/wisp-core')

    @app.get('/', response_class=HTMLResponse)
    def index():
        return ('<!doctype html><html lang="zh-Hant"><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width, initial-scale=1">'
                '<title>Wisp · 杉丘保固</title><div id="root"></div>'
                '<script src="/__fixture/bundle.js" defer></script></html>')

    @app.get('/__fixture/transcript')
    def history():
        with SessionDB(profile/'state.db') as transcript:
            return [{'role': row['role'], 'text': row['content'], 'timestamp': row['timestamp']}
                    for row in transcript.get_messages(SESSION)]

    @app.post('/__fixture/transcript')
    def submit(payload: dict):
        text = payload['text']
        with scoped_current_session_id(SESSION):
            if text == INITIAL_REQUEST:
                result = core.gmail_tool({'action': 'case_draft', 'objective': text, 'recipient': VENDOR,
                                          'subject': SUBJECT, 'body': INITIAL_DRAFT})
                result = json.loads(result)
                assert result.get('case') and result['case']['session_id'] == SESSION, result.get('error')
                answer = '已為杉丘保固案件準備寄件草稿。\n\n' + result['card']
            else:
                result = core.recall(session_id=SESSION, user_message=text, platform='desktop', turn_id=uuid.uuid4().hex)
                assert result['action'] == 'block'
                answer = result['message']
        with SessionDB(profile/'state.db') as transcript:
            transcript.append_message(SESSION, 'user', text, timestamp=mailbox.clock())
            transcript.append_message(SESSION, 'assistant', answer, timestamp=mailbox.clock())
        return history()

    @app.post('/__fixture/vendor-response')
    def receive():
        mailbox.deliver()
        mailbox.advance(cases.next_check(mailbox.clock()) - mailbox.clock())
        return runtime.get_case_mail_service(runtime.get_service()).poll_due()

    @app.post('/__fixture/next-day')
    def next_day():
        mailbox.advance(86400)
        return {'clock': mailbox.clock()}

    @app.get('/__fixture/receipt')
    def receipt():
        state = mailbox.load()
        return {'pid': os.getpid(), 'clock': state['clock'], 'send_count': len(state['sent']),
                'thread_read_count': state['thread_reads'], 'session_id': SESSION,
                'attachments': state['sent'][-1]['attachments'] if state['sent'] else []}

    return app


def main():
    import uvicorn

    parser = argparse.ArgumentParser()
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--hermes-source', required=True, type=Path)
    parser.add_argument('--profile', required=True, type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.hermes_source.resolve()))
    profile = args.profile.resolve()
    os.environ['HERMES_HOME'] = str(profile)
    api = load_api(args.source.resolve())
    from hermes_constants import get_hermes_home
    assert get_hermes_home() == profile
    if not (profile/'google_client_secret.json').exists():
        provision(profile)
        (profile/'config.yaml').write_text('model:\n  provider: openai-api\n  default: gpt-6.2-sol\n', encoding='utf8')
    mailbox = FixtureMailbox(profile)

    class FixtureServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            if self.started:
                print(json.dumps({'origin': f'http://127.0.0.1:{sockets[0].getsockname()[1]}'}), flush=True)

    with provider(mailbox) as origin, socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        app = make_app(api, profile, origin, mailbox)
        server = FixtureServer(uvicorn.Config(app, log_level='warning', access_log=False))
        listener.bind(('127.0.0.1', 0))

        def stop_after_parent_closes():
            sys.stdin.read()
            server.should_exit = True

        Thread(target=stop_after_parent_closes, daemon=True).start()
        server.run(sockets=[listener])


if __name__ == '__main__':
    main()
