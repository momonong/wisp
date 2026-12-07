"""Case-bound advocacy through the same ingestion and draft routes used in production."""
import json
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
WAIVER = '案件 AB-739 可免費換新，但前提是您簽署和解書並放棄後續求償。'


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

    def test_conditional_remedy_puts_waiver_scope_up_for_review(self):
        card = self.receive(WAIVER + '\n請確認是否接受和解。')
        draft = card['draft']
        decision = draft['advocacy']['decision']
        self.assertEqual(decision['intent'], 'audit_terms')
        self.assertIn('no_commit', decision['protections'])
        self.assertEqual(decision['evidence'][0]['message_id'], 'incoming-1')
        self.assertIn('放棄後續求償', decision['evidence'][0]['excerpt'])
        self.assertIn('和解條款全文', draft['body'])
        self.assertIn('不附帶權利放棄', draft['body'])
        self.assertNotIn('請確認是否接受和解', draft['body'])
        self.assertEqual((draft['status'], card['next_action'], card['sent_message_id']),
                         ('DRAFT', 'CONFIRM_DRAFT', 'sent'))
        self.assertEqual(CaseStore.read_session(self.db.db, 'chat-first')['draft'], draft)

    def test_same_order_and_event_with_conflicting_documents_asks_to_reconcile(self):
        self.receive('物流簽收單顯示訂單 AB-739 的簽收日期為 2026/11/06。')
        card = self.receive('訂單 AB-739 的物流平台紀錄顯示簽收日期為 2026-11-09。', 2)
        draft = card['draft']
        decision = draft['advocacy']['decision']
        self.assertEqual(decision['intent'], 'reconcile')
        self.assertEqual([item['message_id'] for item in decision['evidence']], ['incoming-2', 'incoming-1'])
        self.assertIn('2026-11-09', draft['body'])
        self.assertIn('2026-11-06', draft['body'])
        self.assertIn('AB-739', draft['body'])
        self.assertIn('原始憑據', draft['body'])

    def test_missing_authority_and_terms_only_requests_confirmation(self):
        draft = self.receive('我們可先保留補償方案，但核准人尚未確認，和解條款尚未提供。')['draft']
        decision = draft['advocacy']['decision']
        self.assertEqual(decision['intent'], 'clarify')
        self.assertEqual(set(decision['gaps']), {'authority', 'terms'})
        self.assertIn('有權核准', draft['body'])
        self.assertIn('書面條款', draft['body'])

    def test_paid_conditions_get_a_counterproposal_for_review(self):
        for n, (proposal, action, amount) in enumerate([
            ('訂單 AB-739 可退款，但須先同意扣除 NT$420 的整新費。', '整新費', '420'),
            ('工單 AB-739 須先支付 NT$650 檢測費，才可安排維修。', '檢測費', '650'),
            ('We can refund order AB-739, but only if you agree to a USD 25 deduction.', 'deduction', '25'),
            ('訂單 AB-739 可先扣除 NT$420 整新費再退款。', '整新費', '420'),
        ], 1):
            with self.subTest(proposal=proposal):
                card = self.receive(proposal + '\n請確認同意扣款。', n)
                draft = card['draft']
                decision = draft['advocacy']['decision']
                self.assertEqual(decision['intent'], 'negotiate')
                self.assertIn('cost', decision['gaps'])
                self.assertIn('no_payment', decision['protections'])
                self.assertIn('no_commit', decision['protections'])
                self.assertIn(action, decision['evidence'][0]['excerpt'])
                self.assertIn(amount, draft['body'])
                self.assertNotIn('請確認同意扣款', draft['body'])
                self.assertEqual(card['next_action'], 'CONFIRM_DRAFT')

    def test_inactive_money_conditions_do_not_get_a_counterproposal(self):
        for n, body in enumerate([
            '訂單 AB-739 將退款，並不要求扣除 NT$420 的整新費。',
            '訂單 AB-739 無條件退款。',
            '訂單 AB-739 可退款，但須先扣除整新費。已取消扣款，可全額退款。',
            '工單 AB-739 須先支付檢測費才可維修。稍後更正，檢測費已免收。',
            '若以扣除 NT$420 整新費為前提安排退款，那是假設的測試流程。',
            'We can issue a refund without any deduction or charge.',
            '目前可全額退款。\n> 訂單 AB-739 可退款，但須先扣除整新費。',
        ], 1):
            with self.subTest(body=body):
                self.assertNotIn('decision', self.receive(body, n)['draft'].get('advocacy', {}))

    def test_matching_fee_and_currency_with_documented_amount_mismatch(self):
        self.receive('工單 AB-739 的維修報價單載明檢測費為 NT$420。')
        draft = self.receive('工單 AB-739 的發票載明檢測費為 TWD 650.00。', 2)['draft']
        decision = draft['advocacy']['decision']
        self.assertEqual(decision['intent'], 'reconcile')
        self.assertEqual(set(decision['gaps']), {'evidence', 'cost'})
        self.assertIn('no_payment', decision['protections'])
        self.assertEqual([source['message_id'] for source in decision['evidence']], ['incoming-2', 'incoming-1'])
        for text in ('檢測費', '發票', '維修報價單', '650', '420', '原始憑據'):
            self.assertIn(text, draft['body'])

    def test_unrelated_fee_amounts_or_corrections_do_not_produce_a_conflict(self):
        self.receive('工單 AB-739 的發票載明檢測費為 NT$420。')
        for n, body in enumerate([
            '工單 AB-739 的對帳單載明運費為 NT$650。',
            '工單 AB-739 的對帳單載明檢測費為 USD 650。',
            '工單 XY-731 的對帳單載明檢測費為 NT$650。',
            '假設工單 AB-739 的對帳單載明檢測費為 NT$650，屆時再核對。',
            '工單 AB-739 的發票已更正，檢測費為 NT$650，請以更正資料為準。',
            '工單 AB-739 的對帳單載明檢測費為 NT$650。',
        ], 2):
            with self.subTest(body=body):
                self.assertNotIn('decision', self.receive(body, n)['draft'].get('advocacy', {}))

    def test_current_user_confirmed_document_is_reviewed_without_mutating_case(self):
        card = self.receive('工單 AB-739 的對帳單載明檢測費為 NT$650。')
        turn = case_context.for_turn(card, '我已核對工單 AB-739 的收據，檢測費為 NT$420。')
        data = json.loads(turn['context'].partition('\n')[2])
        decision = data['user_evidence_review']['decision']
        self.assertEqual(decision['intent'], 'reconcile')
        self.assertEqual(decision['evidence'][1]['source'], 'user')
        self.assertEqual(CaseStore.read_session(self.db.db, 'chat-first')['draft'], card['draft'])
        tentative = case_context.for_turn(card, '假設我的工單 AB-739 收據列的檢測費是 NT$420。')
        self.assertNotIn('user_evidence_review', json.loads(tentative['context'].partition('\n')[2]))

    def test_same_confirmed_item_name_can_link_the_fee_records(self):
        first = self.receive('收據載明錄音介面的檢測費為 420 元。')
        self.confirm_facts(first, {'item':'錄音介面'})
        draft = self.receive('發票載明錄音介面的檢測費為 650 元。', 2)['draft']
        self.assertEqual(draft['advocacy']['decision']['intent'], 'reconcile')
        self.assertTrue(draft['advocacy']['uses_confirmed_facts'])
        self.assertIn('錄音介面', draft['body'])

    def test_waiver_indicators_in_inactive_or_unrelated_text_do_not_bind_an_offer(self):
        self.confirm_facts(self.receive(DENIAL), {'item':'AB-739'})
        for n, body in enumerate([
            '可以免費換新，不必簽署和解書或放棄求償。',
            WAIVER + ' 更正，原先的放棄求償要求已撤回，可以無條件換新。',
            '如果公司以免費換新換取放棄求償，那只是內部演練範例。',
            'We can replace it for free only if you waive further claims. The waiver is no longer required.',
            'We are not offering a refund in exchange for waiving your claims.',
            'We can offer a refund. We do not require you to waive any claims.',
            '客服並未提供退款以換取您放棄求償。',
            'If we could offer a refund in exchange for waiving claims, it would still be a hypothetical offer.',
            '我們仍在審核。\nOn Tuesday, Support wrote:\n' + WAIVER,
            '我們仍在審核。\n> ' + WAIVER,
            '案件 AB-739 可免費換新。另一筆案件 ZZ-241 須簽署和解書並放棄求償。',
            '本案 AB-739 可免費換新。案件 ZZ-241 可退款，但前提是簽署和解書並放棄求償。',
        ], 2):
            with self.subTest(body=body):
                draft = self.receive(body, n)['draft']
                self.assertNotIn('decision', draft.get('advocacy', {}))

    def test_different_subject_events_or_quoted_documents_do_not_conflict(self):
        self.receive('物流簽收單顯示訂單 AB-739 的簽收日期為 2026-11-06。')
        for n, body in enumerate([
            '訂單 ZZ-241 的物流平台紀錄顯示簽收日期為 2026-11-09。',
            '訂單 AB-739 的物流平台紀錄顯示出貨日期為 2026-11-09。',
            '訂單 AB-739 的物流平台紀錄顯示簽收日期為 2026/11/06。',
            '我們會查詢。\n> 訂單 AB-739 的物流平台紀錄顯示簽收日期為 2026-11-09。',
            '訂單 AB-739 的物流平台紀錄顯示簽收日期為 2026-11-09，前次資料有誤，已更正。',
        ], 2):
            with self.subTest(body=body):
                self.assertNotIn('decision', self.receive(body, n)['draft'].get('advocacy', {}))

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

    def test_revising_facts_keeps_the_reviewed_photo_and_invalidates_old_approval(self):
        from test_case_mail_native import cable_image, image_upload
        case = self.receive(DENIAL)
        original = case['draft']
        image = cable_image()
        identity = ('first', 'chat-first', original['id'])
        edited = self.cases.edit_draft(*identity, original['version'], original['body'],
                                       attachments=[image_upload('接頭.png', image)])
        revised = self.confirm_facts(edited, FACTS)
        reopened = CaseStore(self.db)
        draft = reopened.for_session('chat-first')['draft']
        self.assertEqual(draft, revised['draft'])
        self.assertEqual(draft['attachments'], edited['draft']['attachments'])
        self.assertEqual(reopened.draft_images(*identity, draft['version'])[0].data, image)
        with self.assertRaisesRegex(ValueError, 'CASE_DRAFT_VERSION_CONFLICT'):
            reopened.claim_send(*identity, edited['draft']['version'])
        self.assertEqual(draft['status'], 'DRAFT')
        self.assertEqual(revised['next_action'], 'CONFIRM_DRAFT')
        self.assertEqual(case['sent_message_id'], reopened.get('first', 'chat-first')['sent_message_id'])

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
