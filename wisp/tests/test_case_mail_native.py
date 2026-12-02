"""Exercise native Gmail OAuth and HTTP request formation without a real provider."""
import base64
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from test_core import load_core


load_core()

from wisp_test_core.case_lifecycle import CaseStore
from wisp_test_core.case_mail import CaseMailService
from wisp_test_core.gmail import GmailService
from wisp_test_core.gmail_oauth import GmailClient, GMAIL_URL, SCOPES, TOKEN_URL, save_token
from wisp_test_core.store import Store


ACCOUNT = 'owner@example.test'
SUPPORT = 'repairs@example.test'
CASE = 'synthetic-repair'
SESSION = 'synthetic-support-chat'
THREAD = 'synthetic-original-thread'
SUBJECT = '桌上計時器顯示異常詢問'
INITIAL = '您好，計時器倒數結束後畫面仍閃爍。請問如何處理？'
INBOUND = '請問主要使用情境是什麼？\n\n請問是否已長按歸零鍵？'
FINAL = ('您好，這一台放在教室講桌上，用來安排每節課的練習時間。'
         '我已按說明長按歸零鍵，再次倒數後畫面仍持續閃爍。\n\n'
         '能否提供下一個檢查步驟？謝謝。\n\n')


class SyntheticOpener:
    """The only substituted boundary. Persist provider state for a second process."""
    def __init__(self, root):
        self.path = root / 'synthetic-mailbox.json'

    def state(self):
        return json.loads(self.path.read_text())

    def save(self, state):
        self.path.write_text(json.dumps(state))

    @staticmethod
    def metadata(message_id, row):
        msg = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(row['raw']))
        plain = base64.urlsafe_b64encode(msg.get_content().encode()).decode()
        return {'id': message_id, 'threadId': THREAD, 'internalDate': '1786000000000', 'labelIds': row['labels'],
                'payload': {'mimeType': 'text/plain', 'body': {'data': plain}, 'headers': [
                    {'name': key, 'value': str(value)} for key, value in msg.items()]}}

    def open(self, request, timeout):
        state = self.state()
        target = urlsplit(request.full_url)
        query = parse_qs(target.query)
        if request.full_url == TOKEN_URL and request.method == 'POST':
            params = parse_qs(request.data.decode())
            assert params == {'client_id': ['synthetic-client'], 'client_secret': ['synthetic-client-fixture'],
                              'refresh_token': ['synthetic-refresh'], 'grant_type': ['refresh_token']}
            state['refreshes'] += 1
            self.save(state)
            result = {'access_token': 'synthetic-access', 'expires_in': 3600, 'scope': ' '.join(SCOPES)}
            return BytesIO(json.dumps(result).encode())
        assert request.full_url.startswith(GMAIL_URL + '/users/me/'), request.full_url
        assert request.headers['Authorization'] == 'Bearer synthetic-access'
        path = target.path.removeprefix('/gmail/v1/users/me/')
        if request.method == 'POST' and path == 'messages/send':
            payload = json.loads(request.data)
            state['send_count'] += 1
            count = state['send_count']
            assert payload.get('threadId') == (THREAD if count > 1 else None)
            mid = f'sent-{count}'
            state['messages'][mid] = {'raw': payload['raw'], 'labels': ['SENT']}
            self.save(state)
            if state.get('lose_post'):
                raise URLError('synthetic POST response lost after delivery')
            result = {'id': mid, 'threadId': THREAD, 'labelIds': ['SENT']}
        elif request.method == 'GET' and path == 'profile':
            result = {'emailAddress': state.get('account', ACCOUNT), 'threadsTotal': 1}
        elif request.method == 'GET' and path == 'threads':
            sent_ids = [header['value'] for key, row in state['messages'].items() if 'SENT' in row['labels']
                        for header in self.metadata(key, row)['payload']['headers'] if header['name'] == 'Message-ID']
            assert query['q'][0].startswith('in:sent rfc822msgid:')
            matches = '<' + query['q'][0].split(':', 2)[2] + '>' in sent_ids
            result = {'threads': [{'id': THREAD}] if matches else []}
        elif request.method == 'GET' and path == f'threads/{THREAD}':
            assert query['format'] in (['metadata'], ['full'])
            result = {'id': THREAD, 'messages': [self.metadata(key, row) for key, row in state['messages'].items()]}
            if state.get('malformed_headers'):
                result['messages'][-1]['payload']['headers'] = [None]
        elif request.method == 'GET' and path.startswith('messages/') and query == {'format': ['raw']}:
            mid = path.removeprefix('messages/')
            state['raw_reads'] += 1
            self.save(state)
            if state.get('fail_raw_until', 0) >= state['raw_reads']:
                raise HTTPError(request.full_url, 503, 'Synthetic error', {}, BytesIO())
            row = state['messages'][mid]
            result = {'id': mid, 'threadId': state.get('raw_thread', THREAD), 'labelIds': row['labels'], 'raw': row['raw']}
        else:
            raise AssertionError(f'Unexpected synthetic Gmail operation {request.method} {path}')
        return BytesIO(json.dumps(result).encode())


def reopen(root):
    return CaseMailService(root, CaseStore(Store(root / 'plugin-data' / 'wisp-core').db),
                           GmailService(root, GmailClient(root, opener=SyntheticOpener(root))))


def get_receipt(root, draft_id, version, *, task_id=CASE, session_id=SESSION):
    from fastapi import APIRouter, FastAPI
    from fastapi.testclient import TestClient
    from unittest.mock import patch
    from wisp_test_core import runtime
    from wisp_test_core.case_api import mount

    app = FastAPI()
    router = APIRouter()
    mount(router, lambda: None)
    app.include_router(router)
    with patch.object(runtime, 'get_case_mail_service', return_value=reopen(root)), TestClient(app) as client:
        params = {'session_id': session_id}
        if draft_id is not None:
            params.update(draft_id=draft_id, version=version)
        return client.get(f'/cases/{task_id}/send-receipt', params=params)


class NativeCaseMailTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.opener = SyntheticOpener(self.root)
        self.opener.save({'messages': {}, 'send_count': 0, 'raw_reads': 0, 'refreshes': 0})
        client = GmailClient(self.root, opener=self.opener)
        save_token(client.client_path, {'installed': {'client_id': 'synthetic-client',
                                                       'client_secret': 'synthetic-client-fixture'}})
        save_token(client.token_path, {'client_id': 'synthetic-client', 'token': 'synthetic-expired',
                                      'expiry': '2000-01-01T00:00:00+00:00', 'scopes': list(SCOPES),
                                      'refresh_token': 'synthetic-refresh'})
        Store(self.root / 'plugin-data' / 'wisp-core').create(
            {'objective_id': CASE, 'session_id': SESSION, 'status': 'APPLIED'})
        self.service = reopen(self.root)

    def proposal(self):
        return self.service.propose_initial(CASE, SESSION, SUPPORT, SUBJECT, INITIAL)['draft']

    def authorize(self, draft):
        return self.service.approve_send(CASE, SESSION, draft['id'], draft['version'])

    def reply_draft(self):
        initial = self.proposal()
        self.assertEqual(self.authorize(initial)['lifecycle_state'], 'WAITING_EXTERNAL')
        state = self.opener.state()
        original = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(state['messages']['sent-1']['raw']))
        inbound = EmailMessage(policy=policy.SMTP)
        inbound['From'] = SUPPORT
        inbound['To'] = ACCOUNT
        inbound['Subject'] = f'Re: {SUBJECT}'
        inbound['Message-ID'] = '<support-original@example.test>'
        inbound['In-Reply-To'] = original['Message-ID']
        inbound['References'] = original['Message-ID']
        inbound.set_content(INBOUND)
        state['messages']['support-original'] = {'raw': base64.urlsafe_b64encode(inbound.as_bytes()).decode(),
                                                 'labels': ['INBOX']}
        self.opener.save(state)
        first = self.service.check_now(CASE, SESSION)['draft']
        self.assertEqual(first['version'], 1)
        self.assertIn('主要使用情境', first['body'])
        self.assertIn('〔請補充〕', first['body'])
        revised = self.service.edit_draft(CASE, SESSION, first['id'], 1, FINAL)['draft']
        self.assertEqual(revised['version'], 2)
        with self.assertRaisesRegex(ValueError, 'CASE_DRAFT_VERSION_CONFLICT'):
            self.authorize(first)
        return revised

    def test_native_repair_v2_readback_reopens_the_same_card_without_a_resend(self):
        revised = self.reply_draft()
        self.assertEqual(self.opener.state()['send_count'], 1)
        self.assertEqual(self.authorize(revised)['lifecycle_state'], 'WAITING_EXTERNAL')
        completed = subprocess.run([sys.executable, '-B', __file__, 'readback', str(self.root),
                                    revised['id'], '2'], check=True, capture_output=True, text=True, timeout=20)
        result = json.loads(completed.stdout)
        self.assertEqual(result['receipt']['status'], 'VERIFIED')
        self.assertEqual(result['receipt']['source'], 'gmail-oauth')
        self.assertEqual(result['receipt']['draft_version'], 2)
        self.assertEqual(result['receipt']['checks'], {
            'account': True, 'thread': True, 'unique_sent_message': True, 'recipient': True,
            'no_cc_or_bcc': True, 'in_reply_to': True, 'references': True, 'approved_plaintext': True,
            'subject': True,
        })
        self.assertEqual(get_receipt(self.root, None, None).json()['receipt'], result['receipt'])
        self.assertEqual(result['inbound_preserved'], True)
        self.assertEqual(result['card_waiting'], True)
        self.assertNotIn(ACCOUNT, completed.stdout)
        self.assertNotIn(SUPPORT, completed.stdout)
        self.assertNotIn(THREAD, completed.stdout)
        self.assertNotIn('主要在室內', completed.stdout)
        self.assertNotIn('wisp.local', completed.stdout)
        self.assertEqual(get_receipt(self.root, revised['id'], 2, session_id='another-session').status_code, 404)
        self.assertEqual(get_receipt(self.root, revised['id'], 1).status_code, 409)
        with self.assertRaisesRegex(ValueError, 'CASE_DRAFT_VERSION_CONFLICT'):
            self.authorize(revised)
        state = self.opener.state()
        self.assertEqual(state['send_count'], 2)
        self.assertEqual(state['refreshes'], 1)
        self.assertGreaterEqual(state['raw_reads'], 3)

    def test_unknown_post_is_only_reconciled_using_native_reads(self):
        draft = self.proposal()
        state = self.opener.state()
        state['lose_post'] = True
        self.opener.save(state)
        pending = self.authorize(draft)
        self.assertEqual((pending['draft'] or {}).get('status'), 'SEND_UNKNOWN')
        self.service = reopen(self.root)
        receipt = get_receipt(self.root, draft['id'], 1).json()['receipt']
        self.assertEqual(receipt['status'], 'VERIFIED')
        self.assertEqual(self.service.store.get(CASE, SESSION)['draft']['status'], 'SEND_UNKNOWN')
        self.assertEqual(self.service.check_now(CASE, SESSION)['lifecycle_state'], 'WAITING_EXTERNAL')
        self.assertEqual(self.opener.state()['send_count'], 1)

    def test_unknown_post_without_provider_evidence_stays_locked_after_repeated_checks(self):
        draft = self.proposal()
        state = self.opener.state()
        state['lose_post'] = True
        self.opener.save(state)
        self.assertEqual(self.authorize(draft)['draft']['status'], 'SEND_UNKNOWN')
        state = self.opener.state()
        state['messages'].clear()
        self.opener.save(state)
        self.service = reopen(self.root)
        receipt = get_receipt(self.root, draft['id'], 1).json()['receipt']
        self.assertEqual(receipt['status'], 'PENDING')
        self.assertEqual(self.service.check_now(CASE, SESSION)['draft']['status'], 'SEND_UNKNOWN')
        self.assertEqual(self.authorize(draft)['draft']['status'], 'SEND_UNKNOWN')
        self.assertEqual(self.opener.state()['send_count'], 1)

    def test_post_ack_without_readback_cannot_mark_native_case_sent(self):
        draft = self.proposal()
        state = self.opener.state()
        state['fail_raw_until'] = 3
        self.opener.save(state)
        pending = self.authorize(draft)
        self.assertEqual((pending['draft'] or {}).get('status'), 'SEND_UNKNOWN')
        self.assertEqual(self.opener.state()['raw_reads'], 3)
        self.assertEqual(reopen(self.root).check_now(CASE, SESSION)['lifecycle_state'], 'WAITING_EXTERNAL')
        self.assertEqual(self.opener.state()['send_count'], 1)

    def test_verification_rejects_changed_native_evidence(self):
        draft = self.reply_draft()
        self.assertEqual(self.authorize(draft)['lifecycle_state'], 'WAITING_EXTERNAL')
        original = self.opener.state()
        for field, value in (('From', 'another@example.test'), ('To', 'wrong@example.test'),
                             ('Cc', 'extra@example.test'), ('Bcc', ''),
                             ('Subject', 'Unapproved subject'), ('In-Reply-To', '<wrong@example.test>'),
                             ('References', '<support-original@example.test>'),
                             ('body', 'unapproved replacement'), ('duplicate', None),
                             ('account', 'wrong@example.test'), ('label', None),
                             ('raw_thread', 'another-thread'), ('malformed_headers', True)):
            with self.subTest(field=field):
                state = json.loads(json.dumps(original))
                saved = state['messages']['sent-2']
                message = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(saved['raw']))
                if field == 'duplicate':
                    state['messages']['duplicate'] = saved
                elif field in {'account', 'raw_thread', 'malformed_headers'}:
                    state[field] = value
                elif field == 'label':
                    saved['labels'] = ['INBOX']
                else:
                    if field == 'body':
                        message.set_content(value)
                    elif message[field] is not None:
                        message.replace_header(field, value)
                    else:
                        message[field] = value
                    saved['raw'] = base64.urlsafe_b64encode(message.as_bytes()).decode()
                self.opener.save(state)
                receipt = get_receipt(self.root, draft['id'], 2).json()['receipt']
                self.assertEqual(receipt['status'], 'MISMATCH')
                self.assertEqual(self.service.store.get(CASE, SESSION)['lifecycle_state'], 'WAITING_EXTERNAL')
                self.assertEqual(self.opener.state()['send_count'], 2)


if __name__ == '__main__' and sys.argv[1:2] == ['readback']:
    root, draft_id, version = Path(sys.argv[2]), sys.argv[3], int(sys.argv[4])
    service = reopen(root)
    response = get_receipt(root, draft_id, version)
    response.raise_for_status()
    case = service.store.get(CASE, SESSION)
    records = service.store.messages(CASE, SESSION)
    print(json.dumps({**response.json(),
                      'inbound_preserved': any(row['direction'] == 'inbound' and row['body'].replace('\r\n', '\n') == INBOUND + '\n' for row in records),
                      'card_waiting': case['lifecycle_state'] == 'WAITING_EXTERNAL' and case['thread_id'] == THREAD}))
