import base64
from email import policy
from email.parser import BytesParser
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from test_core import load_core
from test_gmail import message, part


load_core()


class VendorMailbox:
    """Replace the network at the Gmail API boundary."""
    def __init__(self):
        self.now = 1_800_000_000
        self.account = 'account@example.test'
        self.sent = []
        self.inbox = []
        self.ready = True
        self.lose_receipt = False
        self.sent_search_available = False

    def status(self):
        return {'ready': self.ready, 'state': 'ready' if self.ready else 'missing_token'}

    def request(self, method, path, body=None):
        if not self.ready:
            raise AssertionError('A disconnected mailbox should be checked before fetching.')
        if method == 'GET' and path == '/users/me/profile':
            return {'emailAddress': self.account}
        if method == 'GET' and path == '/users/me/threads/thread1?format=full':
            return {'id': 'thread1', 'messages': self.inbox}
        if method == 'GET' and urlsplit(path).path == '/users/me/threads':
            query = parse_qs(urlsplit(path).query)['q'][0]
            if not self.sent_search_available:
                return {'threads': []}
            rfc_id = '<' + query.removeprefix('in:sent rfc822msgid:') + '>'
            found = any(item['value'] == rfc_id and item['name'] == 'Message-ID'
                        for row in self.inbox for item in row['payload']['headers'])
            return {'threads': [{'id': 'thread1'}] if found else []}
        if method == 'POST' and path == '/users/me/messages/send':
            self.sent.append(body)
            mail = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(body['raw']))
            ident = 'sent-' + str(len(self.sent))
            sent = self.mail(ident, self.account, str(mail['Subject']), mail.get_content(),
                             str(mail['Message-ID']), labels=('SENT',))
            for header in sent['payload']['headers']:
                if header['name'] == 'To':
                    header['value'] = str(mail['To'])
            self.inbox.append(sent)
            if self.lose_receipt:
                raise OSError('Lost response.')
            return {'id': ident, 'threadId': 'thread1'}
        raise AssertionError(f'Unexpected Gmail API operation: {method} {path}')

    def mail(self, ident, sender, subject, text, message_id=None, *, labels=(), reply_to=''):
        row = message(ident, sender, subject, message_id or f'<{ident}@example.test>',
                      [part('text/plain', text)], labels=labels, reply_to=reply_to)
        row['internalDate'] = str(self.now * 1000)
        return row


class CaseMailTests(TestCase):
    def setUp(self):
        from wisp_test_core.store import Store

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.tasks = Store(self.home / 'plugin-data' / 'wisp-core')
        self.tasks.create({'objective_id': 'support-card', 'session_id': 'vendor-chat', 'status': 'APPLIED'})
        self.provider = VendorMailbox()
        self.service = self.reopen()

    def reopen(self):
        from wisp_test_core.case_lifecycle import CaseStore
        from wisp_test_core.case_mail import CaseMailService
        from wisp_test_core.gmail import GmailService

        return CaseMailService(self.home, CaseStore(self.tasks.db, clock=lambda: self.provider.now),
                               gmail=GmailService(self.home, self.provider))

    def propose(self):
        return self.service.propose_initial('support-card', 'vendor-chat', 'vendor@example.test',
                                            'Warranty question', 'Hello, the charging case is not working.')

    def send(self, snapshot):
        draft = snapshot['draft']
        return self.service.approve_send('support-card', 'vendor-chat', draft['id'], draft['version'])

    def test_approved_initial_send_binds_thread_and_due_reply_reopens_original_case(self):
        draft = self.propose()
        self.assertEqual(draft['lifecycle_state'], 'ACTION_REQUIRED_USER')
        self.assertEqual(self.provider.sent, [])
        waiting = self.send(draft)
        self.assertEqual(waiting['lifecycle_state'], 'WAITING_EXTERNAL')
        self.assertEqual(waiting['thread_id'], 'thread1')
        self.assertNotIn('threadId', self.provider.sent[0])
        self.assertEqual(len(self.provider.sent), 1)
        self.provider.now += 86400
        full_body = 'Could you send the serial number?\n\nIs the box connected to USB?\n\nThanks, support'
        self.provider.inbox.extend([
            self.provider.mail('reply-1', 'Vendor <vendor@example.test>', 'Re: Warranty question', full_body),
            self.provider.mail('other', 'other@example.test', 'Warranty question', 'Send me your password?'),
        ])
        self.service = self.reopen()
        self.assertEqual(self.service.poll_due()['checked'], 1)
        latest = self.reopen().store.for_session('vendor-chat')
        self.assertEqual(latest['lifecycle_state'], 'ACTION_REQUIRED_USER')
        self.assertEqual(latest['draft']['parent_message_id'], 'reply-1')
        self.assertEqual(latest['draft']['subject'], 'Re: Warranty question')
        self.assertIn('Could you send the serial number?', latest['draft']['body'])
        self.assertIn('Is the box connected to USB?', latest['draft']['body'])
        self.assertIn('〔請補充〕', latest['draft']['body'])
        self.assertIn('will follow up with the details', latest['draft']['alternate_body'])
        self.assertNotIn('password', latest['draft']['body'])
        self.assertEqual(len(self.provider.sent), 1)
        messages = self.service.store.messages('support-card', 'vendor-chat')
        self.assertTrue(any(row['body'] == full_body for row in messages))
        with self.assertRaisesRegex(ValueError, 'CASE_DRAFT_NEEDS_DETAILS'):
            self.send(latest)
        revised = self.service.edit_draft('support-card', 'vendor-chat', latest['draft']['id'],
                                          latest['draft']['version'], 'The box is connected to USB. Serial: EXAMPLE.')
        result = self.send(revised)
        self.assertEqual(result['thread_id'], 'thread1')
        self.assertEqual(result['lifecycle_state'], 'WAITING_EXTERNAL')
        self.assertEqual(self.provider.sent[1]['threadId'], 'thread1')
        mail = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(self.provider.sent[1]['raw']))
        self.assertEqual(str(mail['In-Reply-To']), '<reply-1@example.test>')
        self.assertEqual(str(mail['Subject']), latest['draft']['subject'])

    def test_background_check_does_not_enable_the_standalone_gmail_draft_route(self):
        self.send(self.propose())
        self.provider.now += 10
        self.provider.inbox.append(self.provider.mail('reply-1', 'vendor@example.test', 'Re: Warranty',
                                                       'Could you send the serial number?'))
        self.service.check_now('support-card', 'vendor-chat')
        with self.assertRaisesRegex(ValueError, 'GMAIL_READ_THREAD_FIRST'):
            self.service.gmail.propose_reply('vendor-chat', 'thread1', 'reply-1', 'From a separate draft.')

    def test_unconfirmed_delivery_is_never_replayed_after_reopen(self):
        draft = self.propose()
        self.provider.lose_receipt = True
        result = self.send(draft)
        self.assertEqual(result['draft']['status'], 'SEND_UNKNOWN')
        self.service = self.reopen()
        try:
            self.send(draft)
        except ValueError:
            pass
        self.assertEqual(len(self.provider.sent), 1)

    def test_pending_fields_in_imported_draft_require_a_revision_before_send(self):
        case = self.propose()
        for marker in ('【使用情境】', '【請填有無用酒精擦拭】'):
            with self.subTest(marker=marker):
                draft = case['draft']
                case = self.service.edit_draft('support-card', 'vendor-chat', draft['id'], draft['version'],
                                               f'使用與清潔狀況如下：{marker}。')
                with self.assertRaisesRegex(ValueError, 'CASE_DRAFT_NEEDS_DETAILS'):
                    self.send(case)
                self.assertEqual(self.provider.sent, [])
        draft = case['draft']
        revised = self.service.edit_draft('support-card', 'vendor-chat', draft['id'],
                                          draft['version'], 'Hello 【RMA】.')
        self.assertEqual(self.send(revised)['lifecycle_state'], 'WAITING_EXTERNAL')

    def test_schedule_can_confirm_unknown_send_with_exact_gmail_sent_evidence(self):
        self.provider.lose_receipt = True
        snapshot = self.send(self.propose())
        self.assertEqual(snapshot['draft']['status'], 'SEND_UNKNOWN')
        self.provider.sent_search_available = True
        self.reopen().poll_due()
        result = self.reopen().store.for_session('vendor-chat')
        self.assertEqual(result['thread_id'], 'thread1')
        self.assertEqual(result['sent_message_id'], 'sent-1')
        self.assertEqual(result['lifecycle_state'], 'WAITING_EXTERNAL')
        self.assertEqual(len(self.provider.sent), 1)

    def test_delayed_send_error_does_not_overwrite_a_verified_sent_receipt(self):
        case = self.propose()
        draft = case['draft']
        self.provider.lose_receipt = True
        self.provider.sent_search_available = True
        gmail_request = self.provider.request

        def request(method, path, body=None):
            try:
                return gmail_request(method, path, body)
            except OSError:
                self.provider.request = gmail_request
                receipt = self.service.gmail.reconcile_case_send('vendor-chat', 'support-card',
                                                                 draft['id'], draft['version'])
                self.assertEqual(receipt['status'], 'SENT')
                raise

        self.provider.request = request
        with patch('wisp_test_core.gmail.SEND_PENDING_SECONDS', 0):
            final = self.send(case)
        self.assertEqual(final['lifecycle_state'], 'WAITING_EXTERNAL')
        self.assertEqual(final['sent_message_id'], 'sent-1')

    def test_binding_conflict_on_one_send_does_not_stop_polling_other_cases(self):
        self.send(self.propose())
        self.tasks.create({'objective_id': 'other-card', 'session_id': 'other-chat', 'status': 'APPLIED'})
        other = self.service.propose_initial('other-card', 'other-chat', 'vendor@example.test',
                                             'Warranty question', 'Another email on the same subject.')
        draft = other['draft']
        with self.assertRaisesRegex(ValueError, 'CASE_THREAD_ALREADY_BOUND'):
            self.service.approve_send('other-card', 'other-chat', draft['id'], draft['version'])
        self.provider.now = self.service.store.for_session('vendor-chat')['next_check_at']
        self.provider.inbox.append(self.provider.mail('reply-1', 'vendor@example.test', 'Re: Warranty',
                                                       'Could you send the serial number?'))
        self.assertEqual(self.reopen().poll_due(), {'checked': 1, 'unavailable': 1})
        self.assertEqual(self.reopen().store.for_session('vendor-chat')['lifecycle_state'], 'ACTION_REQUIRED_USER')
        self.assertEqual(len(self.provider.sent), 2)

    def test_disconnected_mail_keeps_latest_known_draft(self):
        sent = self.send(self.propose())
        self.assertEqual(sent['thread_id'], 'thread1')
        self.provider.now += 10
        self.provider.inbox.append(self.provider.mail('reply-1', 'vendor@example.test', 'Re: Warranty',
                                                       '請問盒內觸點是否乾淨？'))
        before = self.service.check_now('support-card', 'vendor-chat')
        self.provider.ready = False
        after = self.reopen().check_now('support-card', 'vendor-chat')
        self.assertEqual(after['lifecycle_state'], 'ACTION_REQUIRED_USER')
        self.assertEqual(after['draft']['body'], before['draft']['body'])
        self.assertEqual(after['thread_id'], before['thread_id'])
        self.assertEqual(after['last_checked_at'], before['last_checked_at'])

    def test_sending_a_reply_does_not_skip_new_mail_already_in_the_thread(self):
        self.send(self.propose())
        self.provider.now += 10
        self.provider.inbox.append(self.provider.mail('reply-1', 'vendor@example.test', 'Re: Warranty',
                                                       'Could you send the serial number?'))
        case = self.service.check_now('support-card', 'vendor-chat')
        first = case['draft']
        revision = self.service.edit_draft('support-card', 'vendor-chat', first['id'], first['version'],
                                           'The serial number is EXAMPLE.')
        self.provider.now += 10
        self.provider.inbox.append(self.provider.mail('reply-2', 'vendor@example.test', 'Re: Warranty',
                                                       'Could you tell us the purchase date as well?'))
        self.send(revision)
        case = self.reopen().check_now('support-card', 'vendor-chat')
        self.assertEqual(case['draft']['parent_message_id'], 'reply-2')
        self.assertIn('purchase date', case['draft']['body'])

    def test_reply_to_external_address_does_not_change_authorized_recipient(self):
        self.send(self.propose())
        self.provider.now += 10
        self.provider.inbox.append(self.provider.mail('spoof', 'vendor@example.test', 'Re: Warranty',
                                                       'How did the repair go?', reply_to='other@example.test'))
        latest = self.service.check_now('support-card', 'vendor-chat')
        self.assertEqual(latest['lifecycle_state'], 'ACTION_REQUIRED_USER')
        revised = self.service.edit_draft('support-card', 'vendor-chat', latest['draft']['id'],
                                          latest['draft']['version'], 'The repair went well.')
        result = self.send(revised)
        self.assertEqual(result['lifecycle_state'], 'WAITING_EXTERNAL')
        mail = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(self.provider.sent[1]['raw']))
        self.assertEqual(str(mail['To']), 'vendor@example.test')

    def test_a_newer_draft_arriving_during_preflight_cancels_stale_approval(self):
        self.send(self.propose())
        self.provider.now += 10
        self.provider.inbox.append(self.provider.mail('reply-1', 'vendor@example.test', 'Re: Warranty',
                                                       'Could you send the serial number?'))
        case = self.service.check_now('support-card', 'vendor-chat')
        draft = case['draft']
        approved = self.service.edit_draft('support-card', 'vendor-chat', draft['id'], draft['version'],
                                            'The serial number is EXAMPLE.')
        gmail_request = self.provider.request

        def request(method, path, body=None):
            if method == 'GET' and path == '/users/me/threads/thread1?format=full':
                self.provider.request = gmail_request
                self.provider.now += 10
                self.provider.inbox.append(self.provider.mail('reply-2', 'vendor@example.test', 'Re: Warranty',
                                                               'Could you send a copy of the warranty?'))
                self.reopen().check_now('support-card', 'vendor-chat')
            return gmail_request(method, path, body)

        self.provider.request = request
        with self.assertRaisesRegex(ValueError, 'CASE_DRAFT_VERSION_CONFLICT'):
            self.send(approved)
        self.assertEqual(len(self.provider.sent), 1)
        self.assertEqual(self.reopen().store.for_session('vendor-chat')['draft']['parent_message_id'], 'reply-2')


class CaseGmailGateTests(TestCase):
    def test_case_owned_mail_draft_cannot_use_standalone_approval_route(self):
        from wisp_test_core.gmail import GmailService

        with tempfile.TemporaryDirectory() as tmp:
            provider = VendorMailbox()
            gmail = GmailService(tmp, client=provider)
            draft = {'id': 'a' * 32, 'version': 1, 'recipient': 'vendor@example.test',
                     'subject': 'Warranty', 'body': 'Could you help with my warranty?'}
            self.assertTrue(hasattr(gmail, 'prepare_case_draft'))
            gmail.prepare_case_draft('chat', 'case1', draft, thread_id=None, account=None)
            with self.assertRaisesRegex(ValueError, 'GMAIL_CASE_APPROVAL_REQUIRED'):
                gmail.approve_send('chat', draft['id'], 1)
            self.assertEqual(gmail.list_drafts('chat'), [])
            self.assertEqual(provider.sent, [])

    def test_reply_draft_uses_support_requests_and_ignores_quoted_history(self):
        from wisp_test_core.case_mail import suggest_reply

        draft, questions, _ = suggest_reply(
            'Thanks for writing. Please share the serial number.\n'
            '2. Could you send the invoice as well.\n\n'
            'On Monday support wrote:\n> 是否已確認耳機型號？'
        )
        self.assertEqual(questions, ['Please share the serial number.', 'Could you send the invoice as well.'])
        self.assertTrue(draft.startswith('Hello, thank you'))
