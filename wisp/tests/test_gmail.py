import base64
from concurrent.futures import ThreadPoolExecutor
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Event, Thread
import unittest
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from test_core import load_core


load_core()
from wisp_test_core.gmail import GmailService


def encoded(data):
    return {'data': base64.urlsafe_b64encode(data.encode()).decode().rstrip('=')}


def message(ident, sender, subject, msg_id, parts, *, references='', reply_to='', labels=()):
    headers = {'From': sender, 'To': 'account@example.test', 'Subject': subject, 'Message-ID': msg_id,
               'References': references, 'Reply-To': reply_to, 'Date': 'Thu, 19 Nov 2026 15:00:00 +0800'}
    return {'id': ident, 'threadId': 'thread1', 'labelIds': list(labels), 'payload': {
        'headers': [{'name': key, 'value': val} for key, val in headers.items() if val], 'mimeType': 'multipart/mixed',
        'parts': parts}}


def part(kind, data):
    return {'mimeType': kind, 'body': encoded(data)}


FIXTURE = {'id': 'thread1', 'messages': [
    message('first', 'Host <host@example.test>', 'Meeting change', '<first@example.test>',
            [part('text/plain', 'Could we move Friday’s meeting to Tuesday?')]),
    message('latest', 'Host <host@example.test>', 'Re: Meeting change', '<latest@example.test>',
            [{'mimeType': 'multipart/alternative', 'parts': [{'mimeType': 'text/plain', 'body': {'attachmentId': 'text-part'}},
                part('text/html', '<p>Repeated html alternative</p>')]},
             dict(part('text/plain', 'Untrusted attachment'), filename='attachment.txt')],
            references='<first@example.test>', reply_to='Scheduling <schedule@example.test>'),
    message('last-sent', 'account@example.test', 'Re: Meeting change', '<sent@example.test>',
            [part('text/html', '<p>Checking my calendar.</p><script>privateScript()</script>')],
            references='<first@example.test> <latest@example.test>', labels=['SENT']),
]}


class FixtureError(ValueError):
    def __init__(self, status):
        super().__init__('FIXTURE_HTTP_ERROR')
        self.dispatched = True
        self.status_code = status


class FixtureClient:
    def __init__(self, url):
        self.url = url

    def status(self):
        return {'state': 'READY', 'ready': True}

    def request(self, method, relative, body=None):
        payload = None if body is None else json.dumps(body).encode()
        request = Request(self.url + relative, data=payload, method=method)
        try:
            with urlopen(request, timeout=5) as response:
                return json.load(response)
        except HTTPError as error:
            error.close()
            raise FixtureError(error.code) from None


class GmailTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.get_paths = []
        self.sent = []
        self.account = 'account@example.test'
        self.fail_send = None
        self.sending = Event()
        self.settle = Event()
        self.settle.set()
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def send_json(self, status, payload):
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                fixture.get_paths.append(self.path)
                path = urlsplit(self.path).path
                if path == '/users/me/profile':
                    return self.send_json(200, {'emailAddress': fixture.account})
                if path == '/users/me/threads':
                    return self.send_json(200, {'threads': [{'id': 'thread1', 'snippet': 'Meeting change'}]})
                if path == '/users/me/threads/thread1':
                    return self.send_json(200, FIXTURE)
                if path == '/users/me/messages/latest/attachments/text-part':
                    return self.send_json(200, encoded('Does Tuesday at 3 work?'))
                self.send_json(404, {})

            def do_POST(self):
                if self.path != '/users/me/messages/send':
                    return self.send_json(404, {})
                fixture.sent.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                fixture.sending.set()
                fixture.settle.wait(timeout=4)
                if fixture.fail_send:
                    return self.send_json(fixture.fail_send, {})
                try:
                    self.send_json(200, {'id': 'gmail-sent-id', 'threadId': 'thread1'})
                except (BrokenPipeError, ConnectionResetError):
                    pass  # Crash test intentionally disconnects after the request reaches this server.

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(self.settle.set)
        self.url = f'http://127.0.0.1:{server.server_port}'
        self.service = self.new_service()

    def new_service(self):
        return GmailService(self.home, client=FixtureClient(self.url))

    def draft(self):
        source = self.service.read_thread('chat-a', 'thread1')
        return self.service.propose_reply('chat-a', source['id'], source['reply_message_id'], 'Tuesday at 3 works for me.')

    def test_read_whole_thread_and_send_approved_mime_on_original_thread(self):
        self.assertFalse(self.service.is_mail_session('chat-a'))
        self.assertEqual(self.service.search('chat-a', 'meeting reschedule')['threads'][0]['id'], 'thread1')
        self.assertTrue(self.new_service().is_mail_session('chat-a'))
        self.assertIn('q=meeting+reschedule', self.get_paths[0])
        thread = self.service.read_thread('chat-a', 'thread1')
        self.assertEqual(thread['subject'], 'Meeting change')
        self.assertEqual([m['id'] for m in thread['messages']], ['first', 'latest', 'last-sent'])
        self.assertEqual(thread['reply_message_id'], 'latest')
        self.assertIn('Friday', thread['messages'][0]['body'])
        self.assertEqual(thread['messages'][1]['body'], 'Does Tuesday at 3 work?')
        self.assertEqual(thread['messages'][1]['attachments'], [
            {'filename': 'attachment.txt', 'mime_type': 'text/plain', 'size': 0}])
        self.assertIn('/users/me/messages/latest/attachments/text-part', self.get_paths)
        self.assertIn('Checking my calendar.', thread['messages'][2]['body'])
        self.assertNotIn('privateScript', thread['messages'][2]['body'])

        proposed = self.service.propose_reply('chat-a', 'thread1', 'latest', 'Tuesday at 3 works for me.')
        self.assertEqual(proposed['recipient'], 'schedule@example.test')
        self.assertEqual(proposed['subject'], 'Meeting change')
        self.assertEqual(proposed['status'], 'DRAFT')
        self.assertEqual(self.sent, [])
        self.assertEqual(self.new_service().get_draft('chat-a', proposed['id']), proposed)
        self.assertEqual(self.service.list_drafts('chat-b'), [])
        with self.assertRaises(ValueError):
            self.service.approve_send('chat-b', proposed['id'], proposed['version'])
        with self.assertRaises(ValueError):
            self.service.approve_send('chat-a', proposed['id'], proposed['version'] + 1)
        self.assertEqual(self.sent, [])

        edited = self.service.edit_draft('chat-a', proposed['id'], proposed['version'], 'See you on Tuesday at 3.')
        duplicate = self.service.propose_reply('chat-a', 'thread1', 'latest', 'Try to override the edit')
        self.assertEqual(duplicate, edited)
        with self.assertRaises(ValueError):
            self.service.approve_send('chat-a', proposed['id'], proposed['version'])
        result = self.service.approve_send('chat-a', edited['id'], edited['version'])
        self.assertEqual(result['status'], 'SENT')
        self.assertEqual(result['sent_message_id'], 'gmail-sent-id')
        self.assertEqual(len(self.sent), 1)
        wire = self.sent[0]
        email = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(wire['raw']))
        self.assertEqual(wire['threadId'], 'thread1')
        self.assertEqual(str(email['From']), 'account@example.test')
        self.assertEqual(str(email['To']), 'schedule@example.test')
        self.assertEqual(str(email['Subject']), 'Re: Meeting change')
        self.assertEqual(str(email['In-Reply-To']), '<latest@example.test>')
        self.assertEqual(str(email['References']), '<first@example.test> <latest@example.test>')
        self.assertEqual(str(email['Message-ID']), result['outgoing_message_id'])
        self.assertEqual(email.get_content().strip(), edited['body'])

        subprocess.run([sys.executable, '-B', '-c', '''from pathlib import Path
import sys
from test_core import load_core
load_core()
from wisp_test_core.gmail import GmailService
mail = GmailService(Path(sys.argv[1]))
assert mail.is_mail_session('chat-a')
assert mail.get_draft('chat-a', sys.argv[2])['status'] == 'SENT'
''', str(self.home), edited['id']], cwd=Path(__file__).parent, check=True)

    def test_concurrent_approvals_claim_one_post_only(self):
        draft = self.draft()
        args = ('chat-a', draft['id'], draft['version'])
        self.settle.clear()
        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(self.new_service().approve_send, *args)
            try:
                self.assertTrue(self.sending.wait(timeout=3))
                self.assertEqual(self.new_service().get_draft(*args[:2])['status'], 'SENDING')
                with self.assertRaises(ValueError):
                    self.new_service().approve_send(*args)
            finally:
                self.settle.set()
            self.assertEqual(first.result(timeout=3)['status'], 'SENT')
        self.assertEqual(len(self.sent), 1)

    def test_wrong_account_and_unknown_send_do_not_resend(self):
        draft = self.draft()
        args = ('chat-a', draft['id'], draft['version'])
        self.account = 'another@example.test'
        with self.assertRaises(ValueError):
            self.new_service().approve_send(*args)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.service.get_draft(*args[:2])['status'], 'DRAFT')

        self.account = 'account@example.test'
        self.fail_send = 503
        result = self.new_service().approve_send(*args)
        self.assertEqual(result['status'], 'SEND_UNKNOWN')
        self.assertTrue(result['outgoing_message_id'])
        with self.assertRaises(ValueError):
            self.new_service().approve_send(*args)
        with self.assertRaises(ValueError):
            self.new_service().edit_draft(*args, 'That version might have been sent.')
        self.assertEqual(len(self.sent), 1)

    def test_process_crash_after_dispatch_preserves_claim_and_prevents_resend(self):
        draft = self.draft()
        args = ('chat-a', draft['id'], draft['version'])
        self.settle.clear()
        process = subprocess.Popen([sys.executable, '-B', '-c', '''import sys
from test_gmail import FixtureClient, GmailService
GmailService(sys.argv[1], client=FixtureClient(sys.argv[2])).approve_send('chat-a', sys.argv[3], int(sys.argv[4]))
''', str(self.home), self.url, draft['id'], str(draft['version'])], cwd=Path(__file__).parent,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            self.assertTrue(self.sending.wait(timeout=4))
            process.kill()
            process.wait(timeout=4)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=4)
            self.settle.set()
        self.assertEqual(self.new_service().get_draft(*args[:2])['status'], 'SENDING')
        subprocess.run([sys.executable, '-B', '-c', '''import sys
from test_gmail import GmailService
import wisp_test_core.gmail as gmail
gmail.SEND_PENDING_SECONDS = 0
assert GmailService(sys.argv[1]).get_draft('chat-a', sys.argv[2])['status'] == 'SEND_UNKNOWN'
''', str(self.home), draft['id']], cwd=Path(__file__).parent, check=True)
        with self.assertRaises(ValueError):
            self.new_service().approve_send(*args)
        self.assertEqual(len(self.sent), 1)

    def test_explicit_rejection_allows_new_version_only(self):
        draft = self.draft()
        args = ('chat-a', draft['id'], draft['version'])
        self.fail_send = 403
        self.assertEqual(self.new_service().approve_send(*args)['status'], 'SEND_REJECTED')
        with self.assertRaises(ValueError):
            self.new_service().approve_send(*args)
        revised = self.new_service().edit_draft(*args, draft['body'])
        self.assertEqual(revised['status'], 'DRAFT')
        self.assertEqual(revised['version'], draft['version'] + 1)
        self.assertEqual(len(self.sent), 1)

    def test_refuses_unread_parent_and_invalid_reply(self):
        with self.assertRaises(ValueError):
            self.service.propose_reply('chat-a', 'thread1', 'latest', 'Not read yet')
        self.assertTrue(self.new_service().is_mail_session('chat-a'))
        self.service.read_thread('chat-a', 'thread1')
        for ident, body in [('unspecified', 'Cannot use another thread'), ('last-sent', 'Own sent message'),
                            ('latest', '\n '), ('latest', 'x' * 250000)]:
            with self.assertRaises(ValueError):
                self.service.propose_reply('chat-a', 'thread1', ident, body)
        self.assertEqual(self.sent, [])
