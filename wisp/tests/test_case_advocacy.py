"""Case-bound advocacy through the same ingestion and draft routes used in production."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_core import load_core

load_core()
from wisp_test_core import case_context, runtime
from wisp_test_core.case_lifecycle import CaseStore
from wisp_test_core.case_mail import suggest_reply
from wisp_test_core.store import Store


FACTS = dict(item='傳輸線', months='1–2', no_pull=True, separation=True,
             other_faults='耳機放回盒內仍持續耗電')
DENIAL = '這條傳輸線已超過保固期限，無法提供保固內的更換服務。'


class AdvocateTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Store(Path(folder.name))
        self.cases = CaseStore(self.db)
        self.bind('first')

    def bind(self, key):
        self.db.create(dict(objective_id=key, session_id='chat-' + key, status='STOPPED'))
        self.cases.bind_sent(key, 'chat-' + key, account='user@example.test', thread_id='thread-' + key,
                             message_id='sent', recipient='service@example.test', subject='售後申請')

    def receive(self, body, n=1, case='first'):
        draft, questions, alternate = suggest_reply(body)
        ident = 'incoming-' + str(n)
        return self.cases.note_inbound(case, 'chat-' + case, account='user@example.test',
            thread_id='thread-' + case, messages=[dict(id=ident, received_at=100+n,
            subject='Re: 售後申請', body=body, **{'from':'service@example.test'})], parent_message_id=ident,
            draft_body=draft, questions=questions, alternate_body=alternate)

    def confirm_facts(self, card, facts):
        d = card['draft']
        return self.cases.revise_advocacy(card['task_id'], card['session_id'], d['id'], d['version'], facts)

    def test_incoming_denial_proposes_free_review_without_supplying_unconfirmed_facts(self):
        card = self.receive(DENIAL + '\n你一定只用了一個月，也沒有拉扯。')
        draft = card['draft']
        self.assertEqual(draft['advocacy']['conflicts'], ['coverage_denied'])
        self.assertIn('免費', draft['body'])
        self.assertIn('工程', draft['body'])
        for invented in ('使用了', '我實際使用', '沒有拉扯', '接頭分離', '我同意自費'):
            self.assertNotIn(invented, draft['body'])
        self.assertEqual(card['next_action'], 'CONFIRM_DRAFT')

    def test_only_visible_current_reply_can_trigger_an_adverse_decision(self):
        neutral = [
            '雖然已過保，這次仍可免費更換。', '已同意免費更換。\nOn Tuesday, Service wrote:\n' + DENIAL,
            '耳機何時停止充電？\n> ' + DENIAL, '我們並未拒絕保固，請提供序號。',
            '我們會為您處理。\n-----Original Message-----\n' + DENIAL,
            '雖然不在保固範圍內，仍同意專案免費換新。',
            '傳輸線不在保固範圍。這次仍可專案免費更換。',
            'We can replace it free of charge although the warranty has expired.',
            '請問您的報價上限是多少？', '若未來超過保固期，屆時只能自費更換。目前請先送檢。',
            '感謝補件。\n寄件者：客服\n寄件日期：昨日\n' + DENIAL,
        ]
        for i, body in enumerate(neutral):
            with self.subTest(body=body):
                draft = self.receive(body, i)['draft']
                self.assertNotIn('advocacy', draft)

    def test_facts_convert_to_requests_and_survive_reopen_without_altering_thread(self):
        old = self.receive(DENIAL)
        before = self.cases.messages('first', 'chat-first')
        card = self.confirm_facts(old, FACTS)
        d = card['draft']
        self.assertEqual((d['id'], d['version'], d['parent_message_id'], d['status']),
                         (old['draft']['id'], 2, 'incoming-1', 'DRAFT'))
        for phrase in ('1–2 個月', '外力拉扯', '分離', FACTS['other_faults'], '品質', '工程', '免費'):
            self.assertIn(phrase, d['body'])
        self.assertNotIn('確定為製造瑕疵', d['body'])
        self.assertEqual(card['advocacy_evidence']['source'], 'user')
        self.assertEqual(CaseStore.read_session(self.db.db, 'chat-first'), card)
        self.assertEqual(self.cases.messages('first', 'chat-first'), before)
        self.assertIn('個案', case_context.describe(card, inline=False))
        self.assertEqual(self.confirm_facts(card, FACTS), card)
        self.assertEqual(self.receive(DENIAL), card)
        with self.assertRaisesRegex(ValueError, 'VERSION_CONFLICT'):
            self.confirm_facts(old, {})

    def test_facts_stay_with_the_item_and_case_and_offer_clears_strategy(self):
        card = self.confirm_facts(self.receive(DENIAL), FACTS)
        followup = self.receive('傳輸線不在保固範圍，我們無法免費更換。', 2)
        self.assertIn('1–2 個月', followup['draft']['body'])
        unrelated = self.receive('收音座不在保固範圍，無法免費更換。', 3)
        self.assertNotIn('1–2 個月', unrelated['draft']['body'])
        split = self.receive('傳輸線已同意免費換新。收音座不在保固範圍。', 4)
        self.assertNotIn('1–2 個月', split['draft']['body'])
        settled = self.receive('傳輸線已核准免費換新，請確認收件地址。', 5)
        self.assertNotIn('advocacy', settled['draft'])
        self.assertTrue(settled['questions'])
        self.bind('second')
        other = self.receive(DENIAL, case='second')
        self.assertNotIn('1–2 個月', other['draft']['body'])
        with self.assertRaisesRegex(ValueError, 'CASE_NOT_FOUND'):
            self.cases.revise_advocacy('first', 'chat-second', card['draft']['id'], 2, FACTS)

    def test_fee_needs_a_comparable_limit_and_does_not_accept_a_quote(self):
        quote = '傳輸線的維修報價為 NT$1,500。'
        first = self.receive(quote)
        self.assertNotIn('advocacy', first['draft'])
        card = self.confirm_facts(first, {'item':'傳輸線', 'fee_limit_twd':1000})
        self.assertIn('fee_disputed', card['draft']['advocacy']['conflicts'])
        self.assertIn('明細', card['draft']['body'])
        self.assertNotIn('1,000', card['draft']['body'])  # private ceiling
        for i, neutral in enumerate(('傳輸線維修報價 NT$500。','傳輸線維修報價 US$1500。',
                                     '傳輸線原價 NT$2300，維修費 NT$500。'), 2):
            self.assertNotIn('advocacy', self.receive(neutral, i)['draft'])

    def test_deflection_and_explicit_high_cost_each_get_a_specific_request(self):
        for n, (body, conflict, request) in enumerate([
            ('此事不歸我們負責，請自行聯絡經銷商。', 'responsibility_deflected', '窗口'),
            ('維修費高於新品價格，仍須由您負擔。', 'fee_disputed', '明細'),
            ('We cannot provide a warranty replacement for this adapter.', 'coverage_denied', 'inspection'),
            ('耳機可免費更換。傳輸線無法免費更換。', 'coverage_denied', '個案'),
            ('保險公司已拒賠，申請未能受理。', 'claim_denied', '複核'),
            ('這件配件已過保，因此不予更換。', 'coverage_denied', '個案'),
            ('這筆訂單的退款申請已遭拒絕。', 'refund_denied', '退款'),
        ]):
            with self.subTest(body=body):
                d = self.receive(body, n)['draft']
                self.assertIn(conflict, d['advocacy']['conflicts'])
                self.assertIn(request, d['body'])

    def test_refund_dispute_asks_for_contract_basis_without_claiming_a_defect(self):
        d = self.receive('我們拒絕退款，無法辦理退費。')['draft']
        self.assertIn('條款', d['body'])
        self.assertNotIn('工程', d['body'])
        self.assertNotIn('換新', d['body'])

    def test_explicit_free_remedy_does_not_trigger_refund_or_fee_dispute(self):
        for n, body in enumerate(['退款申請已核准。', '我們沒有拒絕退款，稍後將安排退款。',
                                  '若不在保固內，我們才會收費。', '已接受退費申請。']):
            self.assertNotIn('advocacy', self.receive(body, n)['draft'])

    def test_denial_does_not_drop_independent_questions_or_replace_a_claimed_send(self):
        card = self.receive(DENIAL + '請提供序號。')
        self.assertIn('請提供序號。', card['questions'])
        self.assertIn('〔請補充〕', card['draft']['body'])
        self.cases.claim_send('first', 'chat-first', card['draft']['id'], 1)
        with self.assertRaisesRegex(ValueError, 'NOT_EDITABLE'):
            self.confirm_facts(card, FACTS)

    def test_human_route_accepts_only_scoped_versioned_facts(self):
        from fastapi import APIRouter, FastAPI
        from fastapi.testclient import TestClient
        from wisp_test_core.case_api import mount
        d = self.receive(DENIAL)['draft']
        router = APIRouter()
        app = FastAPI()
        mount(router, lambda: None)
        app.include_router(router)
        packet = dict(session_id='chat-first', draft_id=d['id'], version=1, facts=FACTS)
        with patch.object(runtime, 'get_case_store', return_value=self.cases), TestClient(app) as client:
            post = lambda p: client.post('/cases/first/advocacy', json=p)
            self.assertEqual(post({**packet, 'session_id':'chat-second'}).status_code, 404)
            self.assertEqual(post({**packet, 'facts':{**FACTS, 'source':'vendor'}}).status_code, 422)
            self.assertEqual(post({**packet, 'facts':{**FACTS, 'months':'2–1'}}).status_code, 409)
            result = post(packet)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json()['case']['draft']['version'], 2)
            self.assertEqual(post(packet).status_code, 409)
