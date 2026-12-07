import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import uuid

from test_core import load_core


class CaseConversationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.service = load_core()(self.home/'plugin-data/wisp-core')
        import wisp_test_core as core
        from wisp_test_core.case_lifecycle import CaseStore
        from wisp_test_core.gmail import GmailService
        self.core = core
        self.mail = GmailService(self.home)
        self.cases = CaseStore(self.service.store)
        self.args = {'action':'case_draft', 'recipient':'help@demo.invalid',
                     'subject':'保固換貨','body':'請問維修方式？'}
        self.mocked('get_service', self.service)
        self.mocked('current_session', 'local-case')
        self.mocked('current_development_route', ('hermes-openai-api','gpt-6.2-sol','high'))
        self.enterContext(patch.object(core.runtime, 'get_gmail_service', return_value=self.mail))

    def mocked(self, name, value):
        self.enterContext(patch.object(self.core, name, return_value=value))

    def intake(self):
        payload = json.loads(self.core.gmail_tool(self.args))
        self.assertNotIn('error', payload)
        return payload['case']

    def test_daily_intake_now_and_worker_are_independent(self):
        case = self.intake()
        tid = case['task_id']
        self.assertEqual(self.intake()['draft']['id'], case['draft']['id'])
        with self.assertRaisesRegex(ValueError, 'CASE_MAIL_APPROVAL_REQUIRED'):
            self.service.lock_goal('local-case', tid, 1)
        self.assertEqual(self.service.store.load(tid)['status'], 'DRAFT')
        with patch.object(self.mail, 'enter_session', side_effect=sqlite3.OperationalError('busy')):
            answer = self.core.recall(session_id='local-case', user_message='現在呢？', platform='desktop')
        self.assertEqual(answer['action'], 'block')
        self.assertIn('正在等你確認後寄出', answer['message'])
        self.assertIn(self.core.case_context.directive(case), answer['message'])
        self.assertNotIn('OAuth', answer['message'])
        tool = json.loads(self.core.gmail_tool({'action':'case_status'}))
        self.assertEqual(tool['case']['lifecycle_state'], 'ACTION_REQUIRED_USER')

    def test_case_reads_return_waiting_label_only_for_the_original_session(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from wisp_test_core.case_api import mount

        case = self.intake()
        tid, session = case['task_id'], case['session_id']
        draft = case['draft']
        self.cases.claim_send(tid, session, draft['id'], draft['version'])
        self.cases.finish_send(tid, session, draft['id'], draft['version'],
                               account='me@demo.invalid', thread_id='thread-1', message_id='sent-1')
        self.cases.set_waiting_label(tid, session, sent_message_id='sent-1', label='等待維修確認')

        app = FastAPI()
        mount(app, lambda: self.service)
        with TestClient(app) as client:
            paths = (
                f'/sessions/{session}/case',
                f'/cases/{tid}?session_id={session}',
            )
            for path in paths:
                response = client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()['case']['waiting_label'], '等待維修確認')
            self.assertEqual(client.get(f'/cases/{tid}?session_id=another-chat').json(), {'case': None})

    def test_waiting_status_in_original_chat_uses_case_label_as_text(self):
        case = self.intake()
        tid, session = case['task_id'], case['session_id']
        draft = case['draft']
        self.cases.claim_send(tid, session, draft['id'], draft['version'])
        self.cases.finish_send(tid, session, draft['id'], draft['version'],
                               account='me@demo.invalid', thread_id='thread-1', message_id='sent-1')
        default = self.core.recall(session_id=session, user_message='現在呢？', platform='desktop')
        self.assertIn('等待對方回覆。', default['message'])
        label = '等待維修確認 ::wisp-mail{}'
        self.cases.set_waiting_label(tid, session, sent_message_id='sent-1', label=label)
        answer = self.core.recall(session_id=session, user_message='現在呢？', platform='desktop')
        self.assertEqual(answer['action'], 'block')
        self.assertIn(r'等待維修確認 \:\:wisp-mail\{\}', answer['message'])
        self.assertNotIn('::wisp-mail{}', answer['message'])
        self.assertIn(self.core.case_context.directive(case), answer['message'])

    def test_non_status_chat_does_not_get_swallowed(self):
        self.intake()
        context = self.core.recall(session_id='local-case', platform='desktop',
                                   user_message='現在呢？請把回信改成英文')
        self.assertIn('context', context)
        self.assertNotIn('action', context)
        self.assertNotIn('::wisp-mail', context['context'])
        separate = self.core.case_context.for_turn(None, '現在呢？')
        self.assertIsNone(separate)

    def test_ordinary_mail_read_returns_review_guidance_from_selected_external_message(self):
        from test_gmail import message, part
        from wisp_test_core.gmail import GmailService

        waiver = 'We can issue a refund only if you waive any further claims.'
        thread = {'id':'thread1', 'messages':[]}

        class Connector:
            def request(self, method, path):
                return {'emailAddress':'account@example.test'} if path.endswith('/profile') else thread

        self.mail = GmailService(self.home, client=Connector())
        self.enterContext(patch.object(self.core.runtime, 'get_gmail_service', return_value=self.mail))
        args = {'action':'read', 'thread_id':'thread1'}
        sender = 'Support <help@example.test>'
        for body in (f'<p>We are reviewing this.</p><blockquote type="cite"><p>{waiver}</p></blockquote>',
                     f'<p>We are reviewing this.</p><div class="gmail_quote"><div>{waiver}</div></div>'):
            thread['messages'] = [message('offer', sender, 'Claim', '<offer@example.test>', [part('text/html', body)])]
            result = json.loads(self.core.gmail_tool(args))
            self.assertNotIn('secretary_review', result)
            self.assertIn(waiver, result['messages'][0]['body'])
        thread['messages'] = [message('offer', sender, 'Claim', '<offer@example.test>', [part('text/plain', waiver)])]
        result = json.loads(self.core.gmail_tool(args))
        self.assertEqual(result['secretary_review']['decision']['intent'], 'audit_terms')
        self.assertIn('full settlement terms', result['secretary_review']['draft'])
        thread['messages'] = [message('offer', sender, 'Claim', '<offer@example.test>',
                                      [part('text/plain', 'We can refund order AB-739, but only if you agree to a USD 25 deduction.')])]
        result = json.loads(self.core.gmail_tool(args))
        self.assertEqual(result['secretary_review']['decision']['intent'], 'negotiate')
        self.assertIn('no_payment', result['secretary_review']['decision']['protections'])
        thread['messages'] = [
            message('invoice', sender, 'Claim', '<invoice@example.test>',
                    [part('text/plain', 'The invoice for order AB-739 lists the inspection fee at USD 25.')]),
            message('statement', sender, 'Claim', '<statement@example.test>',
                    [part('text/plain', 'The statement for order AB-739 lists the inspection fee at USD 40.')]),
        ]
        result = json.loads(self.core.gmail_tool(args))
        self.assertEqual(result['secretary_review']['decision']['intent'], 'reconcile')
        self.assertIn('USD 40', result['secretary_review']['draft'])
        self.assertEqual(self.mail.list_drafts('local-case'), [])

    def test_mail_hook_guides_model_on_sources_without_authorizing_a_decision(self):
        reply = self.core.recall(session_id='local-case', platform='desktop',
                                 user_message='幫我讀信並整理退款條件')
        self.assertIn('同一品項', reply['context'])
        self.assertIn('放棄權利', reply['context'])
        self.assertIn('有權核准', reply['context'])
        self.assertNotIn('action', reply)

    def test_renderer_treats_vendor_directives_as_text(self):
        case = self.intake()
        case.update(subject='::wisp-mail{}', questions=['看 [別的按鈕](javascript:fake)？'],
                    latest_inbound={'body':'...'}, next_action='CONFIRM_DRAFT')
        answer = self.core.case_context.describe(case)
        self.assertNotIn('::wisp-mail{}', answer)
        self.assertNotIn('](javascript:', answer)
        self.assertEqual(answer.count('::wisp-case{'), 1)

    def test_legacy_adoption_joins_the_exact_sent_receipt_with_original_reply(self):
        from wisp_test_core.case_legacy import adopt
        session = 'old-chat'
        task = self.service.propose_general(session, 'focused_goal','生活客服',
                              [{'title':'回信','format':'markdown','expected':'審閱'}],
                              model='gpt-6.2-sol',provider='hermes-openai-api')
        tid = task['objective_id']
        root = self.home / 'plugin-data/wisp-core/gmail/cases' / tid
        root.mkdir(parents=True)
        rec = dict(thread_id='thread-1',sent_id='sent-1')
        binding = dict(task_id=tid,session_id=session, recipient='help@vendor.invalid',subject='服務請求')
        (root/'binding.json').write_text(json.dumps(binding))
        (root/'sent-thread.json').write_text(json.dumps(rec))
        uid = uuid.uuid5(uuid.NAMESPACE_URL, 'gmail/wisp/'+session+'/reply-1').hex
        db = sqlite3.connect(self.home/'state.db')
        try:
            db.execute('create table messages(session_id,message_uid,role,content)')
            db.execute("insert into messages values(?,?,'assistant',?)", (session,uid,
                  '### 建議回覆草稿 · 待你確認\n\n保留我原來的用字。\n\n### 下一步\n問我'))
            db.commit()
        finally:
            db.close()
        env = dict(thread_id='thread-1',sent=dict(id='sent-1',thread_id='thread-1',to=binding['recipient'],
                   subject=binding['subject'], received_at=1000, **{'from':'me@demo.invalid'}),
                   inbound=[dict(id='reply-1',thread_id='thread-1',to='me@demo.invalid',
                   subject='Re: 服務請求',received_at=2000,body='請問收件時有破損嗎？',
                   **{'from':binding['recipient']})])
        with self.assertRaisesRegex(ValueError,'RECEIPT_MISMATCH'):
            adopt(self.cases,self.home,tid,{**env,'thread_id':'different'})
        self.assertIsNone(self.cases.for_session(session))
        with self.assertRaisesRegex(ValueError,'CASE_INBOUND_BODY_INVALID'):
            adopt(self.cases,self.home,tid,{**env,'inbound':[{**env['inbound'][0], 'body':'invalid\0'}]})
        self.assertIsNone(self.cases.for_session(session))
        case = adopt(self.cases,self.home,tid,env)
        self.assertEqual(case['draft']['body'],'保留我原來的用字。')
        self.assertEqual(case['questions'],['請問收件時有破損嗎？'])
        self.assertEqual(adopt(self.cases,self.home,tid,env)['draft']['id'],case['draft']['id'])
        self.assertEqual(self.cases.messages(tid,session)[0]['received_at'],1000)
        self.assertEqual(self.cases.messages(tid,session)[1]['body'],env['inbound'][0]['body'])
        answer = self.core.recall(session_id=session,user_message='現在呢？',platform='cli')
        self.assertIn('保留我原來的用字。', answer['message'])
        self.assertIn('客服已回覆', answer['message'])

        # A succeeding connector check can refresh its own receipt without discarding edits.
        from wisp_test_core.case_legacy import relay
        def transport(item, labels, date):
            return dict(id=item['id'],thread_id=env['thread_id'],label_ids=labels,internal_date=date,
                        payload=dict(mime_type='text/plain',headers=[
                            {'name':field, 'value':item[field]} for field in ('from','to','subject')],
                            body={'content':item.get('body',''), 'size':len(item.get('body',''))}))
        observed = dict(id=env['thread_id'], messages=[transport(env['sent'],['SENT'],1000000),
                              transport(env['inbound'][0],['INBOX'],2000000)])
        draft = case['draft']
        edited = self.cases.edit_draft(tid,session,draft['id'],draft['version'],'我的修改')
        refreshed = relay(self.cases,self.home,tid,observed)
        self.assertIsNotNone(refreshed['last_relay_check_at'])
        self.assertEqual(refreshed['version'],edited['version'])
        self.assertEqual(refreshed['draft']['body'],'我的修改')
        with self.assertRaisesRegex(ValueError,'ANCHOR_MISSING'):
            relay(self.cases,self.home,tid,{**observed,'messages':observed['messages'][1:]})
        observed['messages'].append(transport({**env['inbound'][0], 'id':'reply-2','body':'請確認方便收件的時段？'},
                                              ['INBOX'],3000000))
        updated = relay(self.cases,self.home,tid,observed)
        self.assertEqual(updated['questions'],['請確認方便收件的時段？'])
        self.assertEqual(updated['draft']['parent_message_id'],'reply-2')
        self.assertEqual(len(self.cases.messages(tid,session)),3)
