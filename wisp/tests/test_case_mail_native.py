"""Exercise native Gmail OAuth and HTTP request formation without a real provider."""
import base64
from contextlib import contextmanager
from hashlib import sha256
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
import struct
import zlib
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from test_core import load_core


load_core()

from wisp_test_core.case_lifecycle import CaseStore
from wisp_test_core.case_mail import CaseMailService
from wisp_test_core.gmail import GmailService
from wisp_test_core.gmail_oauth import GmailClient, GMAIL_URL, SCOPES, TOKEN_URL, save_token
from wisp_test_core.service import Service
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
CABLE_SUBJECT = '合成線材接頭故障詢問'
CABLE_INITIAL = '您好，合成測試的線材接頭無法固定，請問如何檢查？'
CABLE_INBOUND = '請問能提供線材接頭及外觀的照片嗎？'
CABLE_FINAL = '您好，附上合成測試的線材接頭及外觀照片。請協助確認，謝謝。\n\n'
JPEG = base64.b64decode(
    '/9j/4AAQSkZJRgABAQAAAAAAAAD/2wBDAA0JCgsKCA0LCgsODg0PEyAVExISEyccHhcgLikxMC4pLSwzOko+MzZGNywtQFdBRkxO'
    'UlNSMj5aYVpQYEpRUk//2wBDAQ4ODhMREyYVFSZPNS01T09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09P'
    'T09PT09PT0//wAARCAABAAEDAREAAhEBAxEB/8QAFAABAAAAAAAAAAAAAAAAAAAABv/EABQQAQAAAAAAAAAAAAAAAAAAAAD/xAAV'
    'AQEBAAAAAAAAAAAAAAAAAAADBv/EABQRAQAAAAAAAAAAAAAAAAAAAAD/2gAMAwEAAhEDEQA/ADJle//Z')


def cable_image(rgb=(40, 72, 120), size=None):
    """One synthetic pixel in a real PNG. No source photographs or metadata."""
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))

    image = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>2I5B', 1, 1, 8, 2, 0, 0, 0))
             + chunk(b'IDAT', zlib.compress(bytes((0, *rgb)))))
    if size is not None:
        image += chunk(b'prIV', bytes(size - len(image) - 24))
    return image + chunk(b'IEND', b'')


def image_upload(name, data, media='image/png'):
    return {'filename': name, 'mime_type': media, 'data': base64.b64encode(data).decode('ascii')}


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
        plain = base64.urlsafe_b64encode(msg.get_body(('plain',)).get_content().encode()).decode()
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


@contextmanager
def case_api_client(root):
    from fastapi import APIRouter, FastAPI
    from fastapi.testclient import TestClient
    from unittest.mock import patch
    from wisp_test_core import runtime
    from wisp_test_core.case_api import mount

    app = FastAPI()
    router = APIRouter()
    mount(router, lambda: Service(root / 'plugin-data' / 'wisp-core'))
    app.include_router(router)
    with (patch.object(runtime, 'get_case_mail_service', return_value=reopen(root)),
          patch.object(runtime, 'current_development_route', return_value=('hermes-openai-api', 'gpt-6.2-sol', 'high')),
          TestClient(app) as client):
        yield client


def get_receipt(root, draft_id, version, *, task_id=CASE, session_id=SESSION):
    with case_api_client(root) as client:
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

    def reply_draft(self, *, cable=False):
        subject, body, response, final = ((CABLE_SUBJECT, CABLE_INITIAL, CABLE_INBOUND, CABLE_FINAL) if cable
                                           else (SUBJECT, INITIAL, INBOUND, FINAL))
        initial = self.service.propose_initial(CASE, SESSION, SUPPORT, subject, body)['draft']
        self.assertEqual(self.authorize(initial)['lifecycle_state'], 'WAITING_EXTERNAL')
        state = self.opener.state()
        original = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(state['messages']['sent-1']['raw']))
        inbound = EmailMessage(policy=policy.SMTP)
        inbound['From'] = SUPPORT
        inbound['To'] = ACCOUNT
        inbound['Subject'] = f'Re: {subject}'
        inbound['Message-ID'] = '<support-original@example.test>'
        inbound['In-Reply-To'] = original['Message-ID']
        inbound['References'] = original['Message-ID']
        inbound.set_content(response)
        state['messages']['support-original'] = {'raw': base64.urlsafe_b64encode(inbound.as_bytes()).decode(),
                                                 'labels': ['INBOX']}
        self.opener.save(state)
        first = self.service.check_now(CASE, SESSION)['draft']
        self.assertEqual(first['version'], 1)
        self.assertIn('線材接頭' if cable else '主要使用情境', first['body'])
        self.assertIn('〔請補充〕', first['body'])
        revised = self.service.edit_draft(CASE, SESSION, first['id'], 1, final)['draft']
        self.assertEqual(revised['version'], 2)
        with self.assertRaisesRegex(ValueError, 'CASE_DRAFT_VERSION_CONFLICT'):
            self.authorize(first)
        return revised

    def edit_images(self, draft, images):
        return self.service.edit_draft(CASE, SESSION, draft['id'], draft['version'], draft['body'],
                                       attachments=images)['draft']

    def test_cable_replacement_requires_new_approval_and_sends_exact_images_in_original_thread(self):
        name, incorrect = '線材接頭.png', cable_image((90, 20, 2))
        correct, second = cable_image(), cable_image((3, 80, 33))
        draft = self.reply_draft(cable=True)
        first = self.edit_images(draft, [image_upload(name, incorrect)])
        revised = self.edit_images(first, [image_upload(name, correct), image_upload('線材外觀.png', second)])
        self.assertEqual(revised['version'], first['version'] + 1)
        self.assertEqual(revised['attachments'][0], {'filename': name, 'mime_type': 'image/png',
                                                    'size': len(correct), 'sha256': sha256(correct).hexdigest()})
        self.assertNotIn(base64.b64encode(correct).decode(), json.dumps(revised))
        self.service = reopen(self.root)
        for old in (draft, first):
            with self.assertRaisesRegex(ValueError, 'CASE_DRAFT_VERSION_CONFLICT'):
                self.authorize(old)
        self.assertEqual(self.opener.state()['send_count'], 1)
        self.assertEqual(self.authorize(revised)['lifecycle_state'], 'WAITING_EXTERNAL')
        state = self.opener.state()
        sent = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(state['messages']['sent-2']['raw']))
        self.assertEqual(sent.get_content_type(), 'multipart/mixed')
        self.assertEqual(sent['In-Reply-To'], '<support-original@example.test>')
        self.assertEqual(str(sent['References']).split()[-1], '<support-original@example.test>')
        self.assertEqual(sent.get_body(('plain',)).get_content(), CABLE_FINAL.replace('\n', '\r\n'))
        self.assertEqual([(part.get_filename(), part.get_content_type(), part.get_payload(decode=True))
                          for part in sent.iter_attachments()], [(name, 'image/png', correct), ('線材外觀.png', 'image/png', second)])
        self.assertEqual(state['send_count'], 2)
        completed = subprocess.run([sys.executable, '-B', __file__, 'readback', str(self.root), revised['id'],
                                    str(revised['version'])], check=True, capture_output=True, text=True, timeout=20)
        receipt = json.loads(completed.stdout)['receipt']
        self.assertEqual(receipt['checks']['approved_attachments'], True)
        self.assertEqual(receipt['draft_version'], revised['version'])

    def test_unknown_image_delivery_stays_locked_when_receipt_attachment_differs(self):
        draft = self.edit_images(self.reply_draft(cable=True), [image_upload('接頭.png', cable_image())])
        state = self.opener.state()
        state['lose_post'] = True
        self.opener.save(state)
        self.assertEqual(self.authorize(draft)['draft']['status'], 'SEND_UNKNOWN')
        delivered = self.opener.state()
        damaged = self.opener.state()
        saved = damaged['messages']['sent-2']
        sent = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(saved['raw']))
        next(sent.iter_attachments()).set_payload(base64.b64encode(cable_image((1, 2, 3))).decode())
        saved['raw'] = base64.urlsafe_b64encode(sent.as_bytes(policy=policy.SMTP)).decode()
        self.opener.save(damaged)
        self.service = reopen(self.root)
        self.assertEqual(get_receipt(self.root, draft['id'], draft['version']).json()['receipt']['status'], 'MISMATCH')
        self.assertEqual(self.authorize(draft)['draft']['status'], 'SEND_UNKNOWN')
        self.assertEqual(self.service.check_now(CASE, SESSION)['draft']['status'], 'SEND_UNKNOWN')
        self.assertEqual(self.opener.state()['send_count'], 2)
        # Restore the synthetic provider evidence while preserving its read counters.
        delivered['raw_reads'] = self.opener.state()['raw_reads']
        self.opener.save(delivered)
        self.assertEqual(self.service.check_now(CASE, SESSION)['lifecycle_state'], 'WAITING_EXTERNAL')
        self.assertEqual(self.opener.state()['send_count'], 2)

    def test_receipt_rejects_missing_extra_reordered_or_relabelled_mime_parts(self):
        draft = self.edit_images(self.reply_draft(cable=True), [
            image_upload('接頭.png', cable_image()), image_upload('外觀.jpg', JPEG, 'image/jpeg')])
        self.assertEqual(self.authorize(draft)['lifecycle_state'], 'WAITING_EXTERNAL')
        state = self.opener.state()
        raw = state['messages']['sent-2']['raw']
        for change in ('missing', 'extra', 'reordered', 'name', 'type', 'inline'):
            with self.subTest(change=change):
                mail = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(raw))
                body, first, second = mail.iter_parts()
                if change == 'missing':
                    mail.set_payload([body, first])
                elif change == 'extra':
                    mail.set_payload([body, first, second, second])
                elif change == 'reordered':
                    mail.set_payload([body, second, first])
                elif change == 'name':
                    first.set_param('filename', 'wrong.png', header='Content-Disposition', replace=True)
                elif change == 'type':
                    first.replace_header('Content-Type', 'image/jpeg')
                elif change == 'inline':
                    first.replace_header('Content-Disposition', 'inline; filename="接頭.png"')
                state['messages']['sent-2']['raw'] = base64.urlsafe_b64encode(mail.as_bytes()).decode()
                self.opener.save(state)
                receipt = get_receipt(self.root, draft['id'], draft['version']).json()['receipt']
                self.assertEqual(receipt['status'], 'MISMATCH')
        self.assertEqual(self.service.store.get(CASE, SESSION)['lifecycle_state'], 'WAITING_EXTERNAL')
        self.assertEqual(self.opener.state()['send_count'], 2)

    def test_attachment_validation_does_not_change_saved_draft(self):
        draft = self.edit_images(self.proposal(), [image_upload('接頭.png', cable_image())])
        bad = (
            [{'filename':'pic.png','mime_type':'image/png','data':'@@=='}],
            [image_upload('../pic.png', cable_image())],
            [image_upload('pic.png\r\nBcc: foo@example.test', cable_image())],
            [image_upload('pic.png', b'<svg onload="fail">')],
            [image_upload('pic.jpg', cable_image())],
            [image_upload('pic.png', cable_image()[:-5])],
            [image_upload('pic.png', cable_image()[:33] + cable_image()[-12:])],
            [image_upload('pic.jpg', b'\xff\xd8\xff\xe0\x00\x08header\xff\xd9', 'image/jpeg')],
            [image_upload('pic.png', b'a' * (4 * 1024 * 1024 + 1))],
            [image_upload('pic.png', cable_image())] * 5,
            [image_upload('PIC.png', cable_image()), image_upload('pic.png', cable_image())],
            [{'retain': 1}],
        )
        for uploads in bad:
            with self.subTest(attachment_count=len(uploads), filename=uploads[0].get('filename')):
                with self.assertRaisesRegex(ValueError, 'CASE_ATTACHMENT_'):
                    self.edit_images(draft, uploads)
                self.assertEqual(self.service.store.get(CASE, SESSION)['draft'], draft)
        self.assertEqual(self.opener.state()['send_count'], 0)

    def test_attachment_rest_preserves_retains_and_rejects_cross_session_preview(self):
        session = SESSION + '-api'
        name = '接頭近照.jpg'
        initial_images = [image_upload('外觀.png', cable_image()), image_upload(name, JPEG, 'image/jpeg')]
        with case_api_client(self.root) as client:
            created = client.post(f'/sessions/{session}/case', json={
                'recipient': SUPPORT, 'subject': CABLE_SUBJECT, 'body': CABLE_INITIAL, 'attachments': initial_images})
            self.assertEqual(created.status_code, 200, created.text[:200])
            case = created.json()['case']
            draft = case['draft']
            case_url = f"/cases/{case['task_id']}"
            args = dict(session_id=session, draft_id=draft['id'], version=draft['version'])
            before = client.get(case_url + '/draft-image', params={**args, 'position':1})
            self.assertEqual(before.status_code, 200)
            self.assertEqual(before.headers['cache-control'], 'no-store')
            self.assertEqual(before.json(), {'mime_type':'image/jpeg','data':initial_images[1]['data']})
            self.assertEqual(client.get(case_url + '/draft-image', params={**args, 'position':1,
                                                                            'session_id':'another-chat'}).status_code, 404)
            invalid = client.post(case_url + '/edit', json={**args, 'body':CABLE_INITIAL,
                                                           'attachments':{'data':'invalid-private-image'}})
            self.assertEqual(invalid.json(), {'detail':'CASE_ATTACHMENT_INVALID'})
            changed = client.post(case_url + '/edit', json={**args, 'body':CABLE_INITIAL,'attachments':[{'retain':1}]})
            draft = changed.json()['case']['draft']
            self.assertEqual([part['filename'] for part in draft['attachments']], [name])
            self.assertEqual(client.post(case_url + '/send', json=args).status_code,409)
            self.assertEqual(client.get(case_url + '/draft-image', params={**args, 'position':1}).status_code,409)
            args['version'] = draft['version']
            text_edit = client.post(case_url + '/edit', json={**args,'body':CABLE_FINAL}).json()['case']['draft']
            self.assertEqual(text_edit['attachments'], draft['attachments'])
            args['version'] = text_edit['version']
            result = client.post(case_url + '/send', json=args)
            self.assertEqual(result.json()['case']['lifecycle_state'], 'WAITING_EXTERNAL')
            receipt = client.get(case_url + '/send-receipt', params=args).json()['receipt']
            self.assertEqual(receipt['checks']['approved_attachments'], True)
            self.assertEqual(client.get(case_url + '/draft-image', params={**args,'position':0}).status_code,409)
        state = self.opener.state()
        self.assertEqual(state['send_count'], 1)
        sent = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(state['messages']['sent-1']['raw']))
        self.assertEqual([part.get_payload(decode=True) for part in sent.iter_attachments()], [JPEG])

    def test_image_edit_can_remove_every_attachment_and_send_as_plain_text(self):
        draft = self.edit_images(self.proposal(), [image_upload('接頭.png', cable_image())])
        clean = self.edit_images(draft, [])
        self.assertNotIn('attachments', clean)
        with self.assertRaisesRegex(ValueError,'CASE_DRAFT_VERSION_CONFLICT'):
            self.authorize(draft)
        self.assertEqual(self.authorize(clean)['lifecycle_state'],'WAITING_EXTERNAL')
        raw = self.opener.state()['messages']['sent-1']['raw']
        self.assertEqual(BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(raw)).get_content_type(),
                         'text/plain')

    def test_attachment_aggregate_limit_at_exact_boundary_includes_retained_bytes(self):
        mib = 1024 * 1024
        first = self.edit_images(self.proposal(), [image_upload('large.png', cable_image(size=4 * mib))])
        with self.assertRaisesRegex(ValueError,'CASE_ATTACHMENT_TOTAL_LIMIT'):
            self.edit_images(first,[{'retain':0},image_upload('extra.png', cable_image(size=mib + 1))])
        self.assertEqual(self.service.store.get(CASE, SESSION)['draft'], first)
        revised = self.edit_images(first,[{'retain':0},image_upload('extra.png', cable_image(size=mib))])
        self.assertEqual(sum(part['size'] for part in revised['attachments']),5 * mib)
        self.assertEqual(self.authorize(revised)['lifecycle_state'],'WAITING_EXTERNAL')
        self.assertLessEqual(len(self.opener.state()['messages']['sent-1']['raw']),10 * mib)

    def test_changed_blob_is_blocked_before_a_send_claim(self):
        signed = self.edit_images(self.proposal(), [image_upload('接頭.png', cable_image())])
        with self.service.store.store.connection() as conn:
            conn.execute('UPDATE case_draft_images SET content=? WHERE task_id=?', (cable_image((8, 8, 8)), CASE))
        with self.assertRaisesRegex(ValueError,'CASE_ATTACHMENT_CONTENT_MISMATCH'):
            self.authorize(signed)
        self.assertEqual(self.service.store.get(CASE, SESSION)['draft'], signed)
        self.assertEqual(self.opener.state()['send_count'],0)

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
                             ('body', 'unapproved replacement'), ('unexpected_attachment', None), ('duplicate', None),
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
                    elif field == 'unexpected_attachment':
                        message.add_attachment(cable_image(), maintype='image', subtype='png', filename='extra.png')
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
