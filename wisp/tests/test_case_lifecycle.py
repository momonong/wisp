from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import tempfile
import unittest

from test_core import load_core

load_core()
from wisp_test_core import case_lifecycle
from wisp_test_core.store import Store


ACCOUNT = 'owner@example.test'
VENDOR = 'support@example.test'
SESSION = 'local-case-a'
TASK = 'customer-case'


class CaseLifecycleTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tasks = Store(Path(folder.name))
        self.tasks.create({'objective_id': TASK, 'session_id': SESSION, 'status': 'TERMINATION_UNKNOWN'})
        self.current = 200000.0
        self.cases = case_lifecycle.CaseStore(self.tasks.db, clock=lambda: self.current)

    def start(self):
        return self.cases.start(TASK, SESSION, VENDOR, 'Coverage question', 'May I request a replacement?')

    def bind(self):
        return self.cases.bind_sent(TASK, SESSION, account=ACCOUNT, thread_id='vendor-thread',
                                    message_id='sent1', recipient=VENDOR, subject='Coverage question')

    def inbound(self, ident='inbox1', date=200200.0, *, claim=None, alternate_body=None, sender=VENDOR):
        return self.cases.note_inbound(
            TASK, SESSION, thread_id='vendor-thread', account=ACCOUNT,
            messages=[dict(id=ident, **{'from': sender}, body='Can you tell us when it stopped?', received_at=date,
                           subject='Re: Coverage question')],
            draft_body='It stopped yesterday.', questions=['When did it stop?'],
            parent_message_id=ident, claim=claim, alternate_body=alternate_body)

    def test_keeps_case_independent_of_worker_and_scopes_reads(self):
        expected = self.start()
        self.assertEqual(expected['lifecycle_state'], 'ACTION_REQUIRED_USER')
        self.assertEqual(expected['draft']['body'], 'May I request a replacement?')
        reopened = case_lifecycle.CaseStore(self.tasks.db)
        self.assertEqual(reopened.for_session(SESSION), expected)
        self.assertIsNone(reopened.for_session('local-unrelated'))
        self.assertIsNone(reopened.get(TASK, 'local-unrelated'))
        with self.assertRaisesRegex(ValueError, 'SESSION_MISMATCH'):
            self.cases.start(TASK, 'local-unrelated', VENDOR, 'Wrong chat', 'Wrong scope')
        self.assertEqual(self.tasks.load(TASK, SESSION)['status'], 'TERMINATION_UNKNOWN')

    def test_waiting_label_is_scoped_to_the_latest_receipt_and_is_idempotent(self):
        waiting = self.bind()
        label = '等待維修窗口確認'
        self.current += 100
        with self.assertRaisesRegex(ValueError, 'CASE_NOT_FOUND'):
            self.cases.set_waiting_label(TASK, 'other-chat', sent_message_id='sent1', label=label)
        with self.assertRaisesRegex(ValueError, 'CASE_WAITING_LABEL_CONFLICT'):
            self.cases.set_waiting_label(TASK, SESSION, sent_message_id='sent0', label=label)
        self.assertEqual(self.cases.get(TASK, SESSION), waiting)

        claim = self.cases.claim_check(TASK, SESSION, force=True)

        def label_current_receipt(_):
            return self.cases.set_waiting_label(TASK, SESSION, sent_message_id='sent1', label=label)

        with ThreadPoolExecutor(max_workers=2) as executor:
            first, repeated = executor.map(label_current_receipt, range(2))
        self.assertEqual(first, repeated)
        self.assertEqual(first['version'], waiting['version'] + 1)
        self.assertEqual(first['waiting_label'], label)
        self.assertEqual(first['updated_at'], waiting['updated_at'])
        self.assertEqual(first['next_check_at'], waiting['next_check_at'])
        self.assertEqual(case_lifecycle.CaseStore.read_session(self.tasks.db, SESSION), first)

        checked = self.cases.finish_check(TASK, SESSION, claim)
        self.assertEqual(checked['waiting_label'], label)
        self.assertEqual(checked['version'], first['version'])

    def test_waiting_label_does_not_carry_over_to_new_mail_or_the_next_send(self):
        self.bind()
        label = '等待維修窗口確認'
        self.cases.set_waiting_label(TASK, SESSION, sent_message_id='sent1', label=label)
        replied = self.inbound()
        self.assertEqual(replied['lifecycle_state'], 'ACTION_REQUIRED_USER')
        self.assertNotIn('waiting_label', replied)
        with self.assertRaisesRegex(ValueError, 'CASE_WAITING_LABEL_CONFLICT'):
            self.cases.set_waiting_label(TASK, SESSION, sent_message_id='sent1', label=label)

        draft = replied['draft']
        self.cases.claim_send(TASK, SESSION, draft['id'], draft['version'])
        sent = self.cases.finish_send(TASK, SESSION, draft['id'], draft['version'],
                                      account=ACCOUNT, thread_id='vendor-thread', message_id='sent2')
        self.assertEqual(sent['lifecycle_state'], 'WAITING_EXTERNAL')
        self.assertNotIn('waiting_label', sent)
        with self.assertRaisesRegex(ValueError, 'CASE_WAITING_LABEL_CONFLICT'):
            self.cases.set_waiting_label(TASK, SESSION, sent_message_id='sent1', label=label)
        self.assertEqual(self.cases.get(TASK, SESSION), sent)

    def test_waiting_label_is_removed_on_resolution(self):
        self.bind()
        waiting = self.cases.set_waiting_label(TASK, SESSION, sent_message_id='sent1', label='等候處理')
        resolved = self.cases.resolve(TASK, SESSION, expected_version=waiting['version'])
        self.assertEqual(resolved['lifecycle_state'], 'RESOLVED')
        self.assertNotIn('waiting_label', resolved)
        with self.assertRaisesRegex(ValueError, 'CASE_WAITING_LABEL_CONFLICT'):
            self.cases.set_waiting_label(TASK, SESSION, sent_message_id='sent1', label='等候處理')

    def test_waiting_label_accepts_only_short_printable_single_line_text(self):
        waiting = self.bind()
        for value in (None, '', '  ', '等' * 121, '第一行\n第二行', '帶有\u2028段落', '控制\0字元'):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'CASE_WAITING_LABEL_INVALID'):
                self.cases.set_waiting_label(TASK, SESSION, sent_message_id='sent1', label=value)
        self.assertEqual(self.cases.get(TASK, SESSION), waiting)

    def test_original_conversation_cannot_ambiguously_point_to_two_cases(self):
        self.bind()
        self.tasks.create({'objective_id': 'another', 'session_id': SESSION, 'status': 'APPLIED'})
        with self.assertRaisesRegex(ValueError, 'CASE_SESSION_ALREADY_BOUND'):
            self.cases.start('another', SESSION, VENDOR, 'Another case', 'Hello')
        self.assertEqual(self.cases.for_session(SESSION)['task_id'], TASK)

    def test_read_session_handles_missing_case_schema_without_writing(self):
        db = self.tasks.db.parent / 'other' / 'tasks.sqlite3'
        self.assertIsNone(case_lifecycle.CaseStore.read_session(db, SESSION))
        self.assertFalse(db.parent.exists())
        Store(db.parent)
        self.assertIsNone(case_lifecycle.CaseStore.read_session(db, SESSION))
        with sqlite3.connect(db) as conn:
            self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name='case_lifecycles'").fetchone())
        expected = self.bind()
        self.assertEqual(case_lifecycle.CaseStore.read_session(self.tasks.db, SESSION), expected)
        link = self.tasks.db.parent / 'link'
        link.symlink_to(self.tasks.db.parent, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'STATE_SYMLINK_REJECTED'):
            case_lifecycle.CaseStore.read_session(link / self.tasks.db.name, SESSION)

    def test_create_task_and_draft_together_and_roll_back_invalid_intake(self):
        session, task = 'local-fresh-case', 'new-case'
        card = dict(objective_id=task, session_id=session, status='DRAFT', workspace_mode='general',
                    repo=None, allowed_commands=[], read_paths=[], mode='focused_goal', spec={'fields': {}},
                    source={'kind': 'hermes-conversation', 'session_id': session})
        with self.assertRaisesRegex(ValueError, 'CASE_ADDRESS_INVALID'):
            self.cases.start(task, session, 'invalid', 'Pencil replacement', 'Please help.', new_task=card)
        self.assertEqual(self.tasks.list(session), [])
        with self.assertRaisesRegex(ValueError, 'CASE_TASK_INVALID'):
            self.cases.start(task, session, VENDOR, 'Pencil replacement', 'Please help.',
                             new_task={**card, 'workspace_mode': 'repo'})
        self.assertEqual(self.tasks.list(session), [])
        result = self.cases.start(task, session, VENDOR, 'Pencil replacement', 'Please help.', new_task=card)
        self.assertEqual(result['lifecycle_state'], 'ACTION_REQUIRED_USER')
        self.assertEqual(self.tasks.load(task, session), card)
        self.assertEqual(self.tasks.events(task, session)[0]['kind'], 'draft-created')

    def test_requires_current_version_and_claims_only_once(self):
        first = self.start()['draft']
        edited = self.cases.edit_draft(TASK, SESSION, first['id'], first['version'], 'Edited draft')['draft']
        with self.assertRaisesRegex(ValueError, 'CASE_DRAFT_VERSION_CONFLICT'):
            self.cases.claim_send(TASK, SESSION, first['id'], first['version'])
        claimed, is_first = self.cases.claim_send(TASK, SESSION, edited['id'], edited['version'])
        self.assertTrue(is_first)
        self.assertEqual(claimed['lifecycle_state'], 'ACTION_REQUIRED_ASSISTANT')
        self.assertFalse(self.cases.claim_send(TASK, SESSION, edited['id'], edited['version'])[1])
        with self.assertRaisesRegex(ValueError, 'CASE_DRAFT_NOT_EDITABLE'):
            self.cases.edit_draft(TASK, SESSION, edited['id'], edited['version'], 'Unreviewed change')
        sent = self.cases.finish_send(TASK, SESSION, edited['id'], edited['version'],
                                      account=ACCOUNT, thread_id='vendor-thread', message_id='sent1')
        self.assertEqual(sent['lifecycle_state'], 'WAITING_EXTERNAL')
        self.assertEqual(sent['thread_id'], 'vendor-thread')
        self.assertEqual(sent['sent_message_id'], 'sent1')
        self.assertGreater(sent['next_check_at'], self.current)
        self.assertIsNone(sent['draft'])
        self.assertEqual(self.cases.messages(TASK, SESSION)[0]['body'], 'Edited draft')
        self.assertFalse(self.cases.claim_send(TASK, SESSION, edited['id'], edited['version'])[1])

    def test_action_events_are_durable_and_only_the_latest_pending_action_is_listed(self):
        self.assertEqual(self.cases.notifications(), {'count': 0, 'pending': []})
        first = self.start()
        self.assertEqual(self.cases.notifications()['pending'], [{
            'task_id': TASK, 'session_id': SESSION, 'case_version': first['version'],
            'kind': 'DRAFT_READY', 'occurred_at': self.current,
        }])
        draft = first['draft']
        revised = self.cases.edit_draft(TASK, SESSION, draft['id'], draft['version'], 'private draft text')
        self.assertEqual(self.cases.notifications()['pending'][0]['case_version'], first['version'])
        draft = revised['draft']
        self.cases.claim_send(TASK, SESSION, draft['id'], draft['version'])
        self.assertEqual(self.cases.notifications()['count'], 0)
        self.cases.finish_send(TASK, SESSION, draft['id'], draft['version'], error='GMAIL_SEND_REJECTED')
        self.assertEqual(self.cases.notifications()['pending'][0]['kind'], 'SEND_REJECTED')
        draft = self.cases.edit_draft(TASK, SESSION, draft['id'], draft['version'], 'safe draft')['draft']
        self.cases.claim_send(TASK, SESSION, draft['id'], draft['version'])
        self.cases.finish_send(TASK, SESSION, draft['id'], draft['version'],
                               account=ACCOUNT, thread_id='vendor-thread', message_id='sent1')
        self.assertEqual(self.cases.notifications()['count'], 0)
        self.current += 500
        a = self.inbound()
        self.inbound()
        self.current += 500
        b = self.inbound('inbox2', date=200800.0)
        reopened = case_lifecycle.CaseStore(self.tasks.db, clock=lambda: self.current)
        notices = reopened.notifications()
        self.assertEqual(notices['count'], 1)
        self.assertEqual(notices['pending'][0]['kind'], 'REPLY_RECEIVED')
        self.assertEqual(notices['pending'][0]['case_version'], b['version'])
        self.assertEqual(notices['pending'][0]['occurred_at'], self.current)
        self.assertNotIn(VENDOR, repr(notices))
        self.assertNotIn('Coverage question', repr(notices))
        with self.tasks.connection(immediate=False) as conn:
            history = conn.execute('SELECT case_version,kind FROM case_notice_events ORDER BY case_version').fetchall()
        self.assertEqual([kind for _, kind in history], ['DRAFT_READY','SEND_REJECTED','REPLY_RECEIVED','REPLY_RECEIVED'])
        self.assertEqual(history[-2][0], a['version'])
        self.cases.resolve(TASK, SESSION, expected_version=b['version'])
        self.assertEqual(reopened.notifications()['count'], 0)
        with self.tasks.connection(immediate=False) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM case_notice_events').fetchone()[0], 4)

    def test_notification_backfill_keeps_existing_pending_case_without_duplicates(self):
        self.bind()
        existing = self.inbound()
        with self.tasks.connection() as conn:
            conn.execute('DROP TABLE IF EXISTS case_notice_events')
        for _ in range(2):
            reopened = case_lifecycle.CaseStore(self.tasks.db, clock=lambda: self.current + 3000)
            self.assertEqual(reopened.notifications(), {'count': 1, 'pending': [{
                'task_id': TASK, 'session_id': SESSION, 'case_version': existing['version'],
                'kind':'REPLY_RECEIVED', 'occurred_at': existing['updated_at'],
            }]})

    def test_unknown_send_stays_locked_until_proven_receipt(self):
        draft = self.start()['draft']
        self.cases.claim_send(TASK, SESSION, draft['id'], draft['version'])
        unknown = self.cases.finish_send(TASK, SESSION, draft['id'], draft['version'],
                                         error='GMAIL_SEND_RECEIPT_UNKNOWN', unknown=True)
        self.assertEqual(unknown['next_action'], 'CHECK_SEND_RECEIPT')
        self.assertEqual(self.cases.pending_sends(), [unknown])
        self.assertFalse(self.cases.claim_send(TASK, SESSION, draft['id'], draft['version'])[1])
        sent = self.cases.finish_send(TASK, SESSION, draft['id'], draft['version'],
                                      account=ACCOUNT, thread_id='vendor-thread', message_id='sent1')
        self.assertEqual(sent['lifecycle_state'], 'WAITING_EXTERNAL')
        self.assertEqual(self.cases.pending_sends(), [])
        self.assertEqual(self.cases.finish_send(TASK, SESSION, draft['id'], draft['version'],
                                                account=ACCOUNT, thread_id='vendor-thread', message_id='sent1'), sent)

    def test_provider_rejection_settles_unknown_without_automatic_retry(self):
        draft = self.start()['draft']
        self.cases.claim_send(TASK, SESSION, draft['id'], draft['version'])
        self.cases.finish_send(TASK, SESSION, draft['id'], draft['version'],
                               error='GMAIL_SEND_RECEIPT_UNKNOWN', unknown=True)
        rejected = self.cases.finish_send(TASK, SESSION, draft['id'], draft['version'],
                                         error='GMAIL_SEND_PROVIDER_REJECTED')
        self.assertEqual(rejected['lifecycle_state'], 'ACTION_REQUIRED_USER')
        self.assertEqual(rejected['draft']['status'], 'SEND_REJECTED')
        self.assertEqual(self.cases.pending_sends(), [])
        with self.assertRaisesRegex(ValueError, 'CASE_DRAFT_NOT_SENDABLE'):
            self.cases.claim_send(TASK, SESSION, draft['id'], draft['version'])

    def test_concurrent_approvals_allow_a_single_dispatch(self):
        draft = self.start()['draft']
        def claim(_):
            return self.cases.claim_send(TASK, SESSION, draft['id'], draft['version'])[1]
        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(claim, range(16))), 1)

    def test_confirmed_sent_import_deduplicates_mailbox_and_thread(self):
        self.assertEqual(self.bind(), self.bind())
        self.tasks.create({'objective_id': 'another', 'session_id': 'local-another', 'status': 'APPLIED'})
        with self.assertRaisesRegex(ValueError, 'CASE_THREAD_ALREADY_BOUND'):
            self.cases.bind_sent('another', 'local-another', account=ACCOUNT, thread_id='vendor-thread',
                                 message_id='sent1', recipient=VENDOR, subject='Coverage question')

    def test_confirmed_sent_import_preserves_original_timestamp(self):
        with self.assertRaisesRegex(ValueError, 'CASE_RECEIVED_AT_INVALID'):
            self.cases.bind_sent(TASK, SESSION, account=ACCOUNT, thread_id='vendor-thread',
                                 message_id='sent1', recipient=VENDOR, subject='Coverage question',
                                 received_at=float('inf'))
        self.assertIsNone(self.cases.for_session(SESSION))
        state = self.cases.bind_sent(TASK, SESSION, account=ACCOUNT, thread_id='vendor-thread',
                                     message_id='sent1', recipient=VENDOR, subject='Coverage question',
                                     received_at=100.5)
        self.assertEqual(self.cases.messages(TASK, SESSION)[0]['received_at'], 100.5)
        self.assertGreater(state['next_check_at'], self.current)

    def test_repeated_and_older_inbound_do_not_replace_edited_draft(self):
        self.bind()
        first = self.inbound()
        self.assertEqual(first['lifecycle_state'], 'ACTION_REQUIRED_USER')
        self.assertEqual(first['draft']['subject'], 'Re: Coverage question')
        self.assertEqual(first['subject'], 'Coverage question')
        self.assertEqual(first['latest_inbound']['body'], 'Can you tell us when it stopped?')
        self.assertEqual(first['questions'], ['When did it stop?'])
        draft = first['draft']
        edited = self.cases.edit_draft(TASK, SESSION, draft['id'], draft['version'], 'My own wording')
        self.assertEqual(self.inbound()['draft'], edited['draft'])
        self.assertEqual(self.inbound('older', 200190.0)['draft'], edited['draft'])
        self.assertEqual(len(self.cases.messages(TASK, SESSION)), 3)
        newer = self.inbound('inbox2', 200300.0)
        self.assertNotEqual(newer['draft']['id'], draft['id'])
        self.assertEqual(newer['latest_inbound']['id'], 'inbox2')
        [saved] = self.cases.draft_history(TASK, SESSION)
        self.assertEqual(saved['id'], draft['id'])
        self.assertEqual(saved['version'], draft['version'] + 1)
        self.assertEqual(saved['body'], 'My own wording')
        self.assertEqual(saved['superseded_by_message_id'], 'inbox2')

    def test_thread_binding_keeps_unrelated_correspondent_out_of_case(self):
        before = self.bind()
        with self.assertRaisesRegex(ValueError, 'CASE_INBOUND_SENDER_INVALID'):
            self.inbound(sender='someone-else@example.test')
        self.assertEqual(self.cases.get(TASK, SESSION), before)
        self.assertEqual(len(self.cases.messages(TASK, SESSION)), 1)

    def test_review_prior_wording_is_tied_to_draft_version_and_session(self):
        first = self.start()['draft']
        review = case_lifecycle.CaseStore.read_review
        self.assertEqual(review(self.tasks.db, TASK, SESSION, first['id'], 1),
                         {'previous': None, 'evidence': []})
        second = self.cases.edit_draft(TASK, SESSION, first['id'], 1, 'Second wording')['draft']
        self.assertEqual(review(self.tasks.db, TASK, SESSION, second['id'], 2)['previous'],
                         {'version': 1, 'body': first['body']})
        with self.assertRaisesRegex(ValueError, 'CASE_DRAFT_VERSION_CONFLICT'):
            review(self.tasks.db, TASK, SESSION, first['id'], 1)
        with self.assertRaisesRegex(ValueError, 'CASE_NOT_FOUND'):
            review(self.tasks.db, TASK, 'unrelated-session', second['id'], 2)

    def test_review_compares_only_active_user_messages_in_the_bound_conversation(self):
        from hermes_state import SessionDB

        profile = Path(tempfile.mkdtemp(dir=self.tasks.root))
        tasks = Store(profile / 'plugin-data/wisp-core')
        tasks.create({'objective_id': TASK, 'session_id': SESSION, 'status': 'DRAFT'})
        cases = case_lifecycle.CaseStore(tasks.db)
        draft = cases.start(TASK, SESSION, VENDOR, '保固詢問', '我同意自動續約。')['draft']
        with SessionDB(profile / 'state.db') as chats:
            chats.create_session(SESSION, 'desktop')
            chats.create_session('unrelated', 'desktop')
            chats.append_message(SESSION, 'user', '請勿接受自動續約。')
            chats.append_message(SESSION, 'assistant', '我不接受聯盟教材。')
            chats.append_message('unrelated', 'user', '不要簽兩年合約。')
        original = cases.get(TASK, SESSION)
        check = case_lifecycle.CaseStore.read_review(tasks.db, TASK, SESSION, draft['id'], 1)['constraint_check']
        self.assertEqual(check['status'], 'review_required')
        self.assertEqual([(item['kind'], item['source'], item['status']) for item in check['items']],
                         [('commitment', '請勿接受自動續約', 'conflict')])
        self.assertEqual(cases.get(TASK, SESSION), original)

    def test_review_keeps_case_send_approval_out_of_outbound_copy(self):
        from hermes_state import SessionDB

        profile = Path(tempfile.mkdtemp(dir=self.tasks.root))
        tasks = Store(profile / 'plugin-data/wisp-core')
        tasks.create({'objective_id': TASK, 'session_id': SESSION, 'status': 'DRAFT'})
        cases = case_lifecycle.CaseStore(tasks.db)
        draft = cases.start(TASK, SESSION, VENDOR, '報價詢問', '請提供書面依據。')['draft']
        with SessionDB(profile / 'state.db') as chats:
            chats.create_session(SESSION, 'desktop')
            chats.append_message(SESSION, 'user', '不接受兩年綁約，預算上限 600 元。回覆我看過再寄。')
            review = case_lifecycle.CaseStore.read_review
            check = review(tasks.db, TASK, SESSION, draft['id'], 1)['constraint_check']
            self.assertEqual([item['source'] for item in check['items']], ['不接受兩年綁約', '預算上限 600 元'])

            chats.append_message(SESSION, 'user', '回覆我看過再寄給房東。回信要等法務簽核後再寄出。')
            chats.append_message(SESSION, 'user', '回覆我看過再寄。這封回信等我確認後再寄出。')
            check = review(tasks.db, TASK, SESSION, draft['id'], 1)['constraint_check']
            self.assertEqual(check['status'], 'review_required')
            self.assertEqual([(item['source'], item['status']) for item in check['items']], [
                ('不接受兩年綁約', 'missing'), ('預算上限 600 元', 'missing'),
                ('回覆我看過再寄給房東', 'missing'), ('回信要等法務簽核後再寄出', 'missing'),
            ])
        self.assertEqual(cases.get(TASK, SESSION)['draft'], draft)

    def test_alternate_reply_requires_edit_before_it_can_be_sent(self):
        self.bind()
        alternate = 'Thanks. I will confirm the date and get back to you.'
        draft = self.inbound(alternate_body=alternate)['draft']
        self.assertEqual(draft['alternate_body'], alternate)
        self.assertEqual(draft['body'], 'It stopped yesterday.')
        reviewed = self.cases.edit_draft(TASK, SESSION, draft['id'], draft['version'], alternate)['draft']
        self.assertEqual(reviewed['body'], alternate)
        self.assertGreater(reviewed['version'], draft['version'])

    def test_due_checks_remain_durable_and_failed_check_preserves_draft(self):
        self.bind()
        expected = self.inbound()
        token = self.cases.claim_check(TASK, SESSION, force=True)
        self.assertTrue(token)
        reopened = case_lifecycle.CaseStore(self.tasks.db, clock=lambda: self.current)
        self.assertIsNone(reopened.claim_check(TASK, SESSION, force=True))
        failed = reopened.finish_check(TASK, SESSION, token, error='GMAIL_NEEDS_SETUP')
        self.assertEqual(failed['last_check_error'], 'GMAIL_NEEDS_SETUP')
        self.assertEqual(failed['lifecycle_state'], 'ACTION_REQUIRED_USER')
        self.assertEqual(failed['draft'], expected['draft'])
        self.assertEqual(failed['version'], expected['version'])
        self.assertEqual(reopened.due(), [])
        self.current = failed['next_check_at'] + 1
        self.assertEqual([row['task_id'] for row in reopened.due()], [TASK])
        second = reopened.claim_check(TASK, SESSION)
        self.assertTrue(second)
        self.assertNotEqual(second, token)
        with self.assertRaisesRegex(ValueError, 'CASE_CHECK_STALE'):
            self.inbound('inbox2', 200300.0, claim=token)
        recovered = reopened.finish_check(TASK, SESSION, second)
        self.assertIsNone(recovered['last_check_error'])
        self.assertEqual(recovered['last_checked_at'], self.current)
        completed_at = self.current
        self.current += 60
        third = reopened.claim_check(TASK, SESSION, force=True)
        later_failure = reopened.finish_check(TASK, SESSION, third, error='GMAIL_NEEDS_SETUP')
        self.assertEqual(later_failure['last_checked_at'], completed_at)
        self.assertEqual(later_failure['last_check_attempt_at'], self.current)

    def test_lost_poller_releases_its_lease_and_cannot_write_after_expiry(self):
        self.bind()
        expired = self.cases.claim_check(TASK, SESSION, force=True)
        self.current += 600
        newest = self.cases.claim_check(TASK, SESSION, force=True)
        self.assertTrue(newest)
        with self.assertRaisesRegex(ValueError, 'CASE_CHECK_STALE'):
            self.cases.finish_check(TASK, SESSION, expired)
        self.assertEqual(self.inbound(claim=newest)['lifecycle_state'], 'ACTION_REQUIRED_USER')

    def test_resolve_stops_checking_and_ends_case_action(self):
        outdated = self.bind()['version']
        waiting_for_user = self.inbound()
        with self.assertRaisesRegex(ValueError, 'CASE_VERSION_CONFLICT'):
            self.cases.resolve(TASK, SESSION, expected_version=outdated)
        self.assertEqual(self.cases.get(TASK, SESSION), waiting_for_user)
        closed = self.cases.resolve(TASK, SESSION, expected_version=waiting_for_user['version'])
        self.assertEqual(closed['lifecycle_state'], 'RESOLVED')
        self.assertIsNone(self.cases.claim_check(TASK, SESSION, force=True))
        self.assertEqual(self.cases.due(), [])
        with self.assertRaisesRegex(ValueError, 'CASE_CLOSED'):
            self.inbound()
