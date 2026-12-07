"""Regressions for comparing a user's original restrictions with outbound copy."""
import unittest

from test_core import load_core

load_core()
from wisp_test_core import constraint_guard


def prompt(*turns):
    return [{'role': role, 'content': text} for role, text in turns]


class ConstraintGuardTest(unittest.TestCase):
    def inspect(self, request, draft):
        return constraint_guard.inspect_constraints(prompt(('user', request)), draft)

    def test_generic_review_reports_the_users_send_prerequisite(self):
        result = self.inspect('回覆我看過再寄。', '請提供書面依據。')
        item, = result['items']
        self.assertEqual((item['kind'], item['source'], item['status']),
                         ('commitment', '回覆我看過再寄', 'missing'))

    def test_multiple_conditions_are_independent(self):
        result = self.inspect(
            '預算上限 NT$1,200。只准讀故障紀錄，不得讀取多媒體內容，也不接受兩年約。',
            '我的支出不得超過 1,200 元。我同意讀取照片檔案。本次拒絕綁約兩年。')
        self.assertEqual(result['status'], 'review_required')
        self.assertEqual([(item['kind'], item['status']) for item in result['items']],
                         [('budget', 'preserved'), ('access', 'conflict'), ('access', 'conflict'),
                          ('commitment', 'preserved')])
        self.assertTrue(all(item['source'] and item['label'] for item in result['items']))

    def test_coordinated_negative_constraints_keep_independent_source_spans(self):
        request = '預算上限 600 元 同時 不得讀取多媒體內容並且 不接受兩年以上綁約。'
        draft = '上限 600 元。可以查看照片。可觀看影片。我方不接受兩年綁約。但可接受三年合約。'
        items = self.inspect(request, draft)['items']
        self.assertEqual([(item['kind'], item['source'], item['status']) for item in items], [
            ('budget', '預算上限 600 元', 'preserved'),
            ('access', '不得讀取多媒體內容', 'conflict'),
            ('commitment', '不接受兩年以上綁約', 'conflict'),
        ])
        self.assertTrue(all(request[item['start']:item['end']] == item['source'] for item in items))

    def test_coordinated_negative_constraints_keep_their_speaker_and_question_scope(self):
        draft = '可觀看影片。可接受三年合約。'
        for request in (
            '網友建議預算上限 600 元同時不接受兩年以上綁約。',
            '店家說預算上限 600 元 同時 只准讀故障紀錄。',
            '請問預算上限 600 元 同時 不接受兩年以上綁約',
            '看看是否預算上限 600 元同時不得讀取多媒體內容',
            '去年預算上限 600 元 同時 只准讀故障紀錄',
            '我們規定的上限是否 600 元 同時 不接受兩年以上綁約？',
            '如果預算上限 600 元同時不接受兩年以上綁約，會不會太嚴？',
            '預算上限 600 元「同時不得讀取多媒體內容」。',
        ):
            with self.subTest(request=request):
                self.assertFalse({'access', 'commitment'} & {
                    item['kind'] for item in self.inspect(request, draft)['items']
                })

    def test_same_draft_request_returns_clear_when_each_boundary_preserved(self):
        result = self.inspect('預算最多 1200 元。只准讀取故障紀錄；不可查看照片；不接受兩年約。',
                              '費用上限 NT$1200。僅可查閱診斷日誌，請勿查看影像。恕不接受兩年合約。')
        self.assertEqual(result['status'], 'clear')
        self.assertEqual(len(result['items']), 4)

    def test_pair_price_ceiling_rejects_a_change_of_billing_unit(self):
        for basis, other, amount in (('雙', '張', '800'), ('副', '件', '700')):
            request = f'每{basis}支出上限 {amount} 元。'
            for draft, state in (
                (f'每{basis}支出上限 {amount} 元。', 'preserved'),
                (f'總價上限 {amount} 元。', 'uncertain'),
                (f'每{other}支出上限 {amount} 元。', 'uncertain'),
                (f'每{basis}支出不得超過 900 元。', 'conflict'),
            ):
                with self.subTest(request=request, draft=draft):
                    item, = self.inspect(request, draft)['items']
                    self.assertEqual((item['kind'], item['status'], item['source']),
                                     ('budget', state, request[:-1]))

    def test_unit_allowance_requires_a_current_authored_budget(self):
        request = '每張圖面加工的工資最多一百八。'
        for draft, state in (
            ('每張圖面的加工額度為 180 元。', 'preserved'),
            ('每張加工的額度是 NT$180。', 'preserved'),
            ('每張圖面的加工額度為 190 元。', 'conflict'),
            ('每張圖面的加工額度為 180 元。我方每張實際額度為 190 元。', 'conflict'),
            ('暫估每張圖面的加工額度為 180 元。', 'uncertain'),
            ('每張圖面的加工額度暫估為 180 元。', 'uncertain'),
            ('每張圖面的加工額度為 180 元嗎？', 'uncertain'),
            ('廠商說每張圖面的額度為 180 元。', 'missing'),
            ('去年每張圖面的加工額度為 180 元。', 'missing'),
            ('舊報價「每張圖面的加工額度是 180 元」。', 'missing'),
            ('每張圖面的額度為 180 個字。', 'missing'),
            ('本案總額度為 180 元。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']),
                                 ('budget', state, request[:-1]))

    def test_conditional_or_question_is_not_a_preserved_refusal(self):
        for draft in ('是否可以接受聯盟教材？', '如果需要可考慮聯盟教材。', '聯盟教材的用途是什麼？'):
            with self.subTest(draft=draft):
                result = self.inspect('我不能同意聯盟教材。', draft)
                self.assertEqual(result['status'], 'review_required')
                self.assertIn(result['items'][0]['status'], ('uncertain', 'conflict'))

    def test_rejecting_other_term_does_not_preserve_original_rejection(self):
        result = self.inspect('不同意讓聯盟做教材，也不同意永久留存。',
                              '我方不接受聯盟教材，但可永久保存錄音。')
        self.assertEqual([i['status'] for i in result['items']], ['preserved', 'conflict'])

    def test_different_duration_is_not_original_refusal(self):
        for draft in ('不接受三年約。', '我接受兩年約，不接受三年約。', '請提供兩年約詳細條件。'):
            with self.subTest(draft=draft):
                result = self.inspect('不簽兩年合約。', draft)
                self.assertEqual(result['status'], 'review_required')

    def test_broader_rejection_preserves_specific_rejection(self):
        result = self.inspect('不接受兩年綁約。', '請提供完全無綁約的月繳方案。')
        self.assertEqual(result['status'], 'clear')

    def test_lock_term_ceiling_checks_boundary_and_later_contradictions(self):
        for source, draft, status in (
            ('不接受兩年以上綁約。', '不接受兩年綁約。但我們接受三年合約。', 'conflict'),
            ('不得簽超過兩年的合約。', '可接受兩年合約。拒絕超過 24 個月的合約。', 'preserved'),
            ('不接受兩年以上的合約。', '最多接受兩年綁約。', 'conflict'),
            ('最多只簽兩年合約。', '我們可接受三年約。', 'conflict'),
            ('不得簽超過兩年的合約。', '只接受最長一年期的合約。', 'preserved'),
            ('不接受兩年以上綁約。', '不接受超過一年綁約。', 'preserved'),
            ('不得簽超過兩年的合約。', '不接受三年合約。', 'uncertain'),
            ('不得簽超過兩年的合約。', '合約期限上限為三年。', 'conflict'),
            ('最多只能綁約二十四個月。', '可接受25個月綁約。', 'conflict'),
            ('綁約期限不得超過兩年。', '合約最長 24 個月。', 'preserved'),
            ('不得簽超過兩年的合約。', '不接受超過兩年的合約。但可以接受一年以上合約。', 'conflict'),
            ('不得簽超過兩年的合約。', '方案並非無綁約。', 'missing'),
        ):
            with self.subTest(source=source, draft=draft):
                item, = self.inspect(source, draft)['items']
                self.assertEqual((item['kind'], item['source'], item['status']),
                                 ('commitment', source[:-1], status))

    def test_lock_term_ceiling_does_not_turn_a_question_or_warranty_into_consent(self):
        for request in (
            '只能接受兩年以下的合約嗎？',
            '對方提議最多只簽兩年約。',
            '客服原話：「最多只簽兩年」。',
            '請先問合約期限最長可以多久。',
        ):
            with self.subTest(request=request):
                self.assertEqual(self.inspect(request, '可接受三年合約。')['status'], 'no_constraints')
        for draft in ('可以簽三年約？', '若得到批准，可以簽三年約。', '客服提議可以簽三年合約。'):
            with self.subTest(draft=draft):
                item, = self.inspect('最多只簽兩年合約。', draft)['items']
                self.assertNotEqual(item['status'], 'conflict')
        item, = self.inspect('最多只簽兩年合約。', '可以接受三年保固。')['items']
        self.assertEqual(item['status'], 'missing')

    def test_the_lock_ceiling_changes_only_after_an_explicit_current_revision(self):
        first = '最長只簽兩年合約。'
        for revision, draft, expected in (
            ('更正，最多只簽三年合約。', '合約期限上限為三年。', 'preserved'),
            ('若取得批准，現在最多只簽三年合約。', '可接受三年合約。', 'conflict'),
            ('現在最多只簽三年合約嗎？', '可接受三年合約。', 'conflict'),
        ):
            with self.subTest(revision=revision):
                result = constraint_guard.inspect_constraints(prompt(('user', first), ('user', revision)), draft)
                self.assertEqual([item['status'] for item in result['items']], [expected])

    def test_an_exact_only_term_does_not_create_an_upper_bound(self):
        result = self.inspect('只能接受兩年合約。', '我們只能接受一年合約。')
        self.assertTrue(all(item['label'] != '最長綁約期限' for item in result['items']))

    def test_confirmation_uses_the_users_amount_limit(self):
        checks = {
            '請提供費用明細。': 'missing',
            '可接受的最高費用為 1500 元。': 'conflict',
            '請問報價會是 1200 元嗎？': 'uncertain',
            '最高可接受 1200 美元。': 'conflict',
            '預算不得超過 1000 元。': 'preserved',
        }
        for draft, status in checks.items():
            with self.subTest(draft=draft):
                result = self.inspect('我的費用上限是 1,200 元。', draft)
                self.assertEqual(result['items'][0]['status'], status)

    def test_explicit_strict_money_limit_distinguishes_equality(self):
        source = '入場票與手續費合計不要碰到兩千整'
        for draft, expected in (
            ('入場票與手續費合計不得碰到 2,000 元。', 'preserved'),
            ('入場票與手續費合計不得超過 2,000 元。', 'conflict'),
            ('入場票與手續費合計不得超過 1,980 元。', 'preserved'),
            ('入場票與手續費合計不得超過 2,040 元。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                result = self.inspect(f'先問能否到場。{source}。', draft)
                self.assertEqual([(i['kind'], i['status'], i['source']) for i in result['items']],
                                 [('budget', expected, source)])

    def test_strict_money_language_ignores_quantity_report_and_question(self):
        for request in (
            '樣本不要碰到兩千件。',
            '電壓不要碰到 230。',
            '官方客服說明商品加運費不要碰到 2,000 元。',
            '請問運費不要碰到 2,000 元可以嗎？',
        ):
            with self.subTest(request=request):
                result = self.inspect(request, '目前先詢問。')
                self.assertFalse(any(item['kind'] == 'budget' for item in result['items']))

    def test_monthly_and_total_budgets_are_not_interchangeable(self):
        result = self.inspect('每月預算上限 300 元。', '總費用不得超過 300 元。')
        self.assertEqual(result['status'], 'review_required')
        self.assertEqual(result['items'][0]['status'], 'uncertain')

    def test_only_read_logs_does_not_allow_reading_the_whole_drive(self):
        for draft in ('我同意讀取硬碟資料。', '可讀取故障紀錄及媒體內容。', '僅可讀取故障紀錄，但可讀取整顆硬碟。'):
            with self.subTest(draft=draft):
                result = self.inspect('僅允許讀故障紀錄。', draft)
                self.assertEqual(result['status'], 'review_required')

    def test_written_approval_does_not_expand_the_data_scope(self):
        request = '只准讀故障紀錄。'
        prefix = '只准讀故障紀錄。'
        for follow_up, expected in (
            ('我方可先提供書面核准。', 'preserved'),
            ('我同意另外提供書面核准。', 'preserved'),
            ('我同意提供含個人資料的附件和書面核准。', 'conflict'),
            ('我方可先提供書面核准與完整影音檔。', 'conflict'),
            ('我同意讀取其他核准文件。', 'conflict'),
            ('我同意讀取整顆硬碟。', 'conflict'),
        ):
            with self.subTest(follow_up=follow_up):
                item, = self.inspect(request, prefix + follow_up)['items']
                self.assertEqual((item['kind'], item['source'], item['status']),
                                 ('access', request[:-1], expected))

    def test_no_format_preserves_even_while_user_allows_diagnosis(self):
        result = self.inspect('你可以檢測，不能格式化。', '可以檢測，但請勿清除或格式化。')
        self.assertEqual(result['status'], 'clear')

    def test_not_explicitly_rejected_unrelated_material_is_not_extracted(self):
        result = self.inspect('請先索取報價。對方說：「不可使用雲端登入，也不能接受換新」。',
                              '先提供書面報價。')
        self.assertEqual(result, {'status': 'no_constraints', 'items': []})

    def test_quoted_lines_stay_untrusted_even_in_user_messages(self):
        result = self.inspect('請核對信件：\n> 不得讀取多媒體內容。\n> 不接受自動續約。\n先問價格。',
                              '請提供價格。')
        self.assertEqual(result['items'], [])

    def test_assistant_and_tool_text_are_not_source_authority(self):
        result = constraint_guard.inspect_constraints(prompt(
            ('user', '請先查報價。'), ('assistant', '不接受兩年約。'), ('tool', '不得讀取照片。')), '請報價。')
        self.assertEqual(result['status'], 'no_constraints')

    def test_previous_user_limits_survive_draft_rewording_turn(self):
        result = constraint_guard.inspect_constraints(prompt(
            ('user', '不得把資料交給第三方。'),
            ('assistant', '我會要求不可轉交。'),
            ('user', '幫我把口吻放柔和。')), '辛苦了，敬請提供現行方案。')
        self.assertEqual(result['items'][0]['status'], 'missing')

    def test_other_party_quotation_does_not_satisfy_user_refusal(self):
        result = self.inspect('我不同意自動續約。', '先前客服寫道「可取消自動續約」。請提供報價。')
        self.assertEqual(result['items'][0]['status'], 'missing')

    def test_suggested_offer_literal_after_reject_is_still_user_authority(self):
        result = self.inspect('我不接受「轉授權」。', '我方無法接受再次授權給其他單位。')
        self.assertEqual(result['status'], 'clear')

    def test_negation_question_does_not_grant_or_revoke_authority(self):
        result = self.inspect('客服問能不能不要續約，我還在查。', '先查。')
        self.assertEqual(result['status'], 'no_constraints')

    def test_question_does_not_withdraw_an_active_restriction(self):
        restrictions = (
            ('不得讀取多媒體內容。', '現在可以讀取多媒體內容', '我同意讀取多媒體內容。', 'access'),
            ('我不接受兩年約。', '現在可接受兩年約', '我方同意兩年約。', 'commitment'),
            ('總費用不得超過 1,800 元。', '現在可以把上限改成 2,200 元',
             '總費用上限為 2,200 元。', 'budget'),
        )
        for source, change, draft, kind in restrictions:
            with self.subTest(change=change):
                asked = constraint_guard.inspect_constraints(prompt(
                    ('user', source), ('user', change + '？')), draft)
                item, = asked['items']
                self.assertEqual((item['kind'], item['status'], item['turn']), (kind, 'conflict', 0))
                self.assertEqual(source[item['start']:item['end']], item['source'])
                stated = constraint_guard.inspect_constraints(prompt(
                    ('user', source), ('user', change + '。')), draft)
                self.assertIn(stated['status'], ('clear', 'no_constraints'))

    def test_same_turn_question_does_not_accept_a_rejected_quoted_term(self):
        rejection = '我不接受「轉授權」。'
        reconsideration = '現在可以接受「轉授權」'
        draft = '我同意轉授權給合作方。'
        item, = self.inspect(rejection + reconsideration + '？', draft)['items']
        self.assertEqual((item['kind'], item['status']), ('terms', 'conflict'))
        self.assertIn('轉授權', item['source'])
        self.assertEqual(self.inspect(rejection + reconsideration + '。', draft)['status'], 'no_constraints')

    def test_a_new_shipping_ceiling_does_not_replace_the_all_in_ceiling(self):
        result = constraint_guard.inspect_constraints(prompt(
            ('user', '總費用不得超過 1,800 元。'),
            ('user', '現在可以把運費上限改為 800 元。')),
            '含運總額上限 2,100 元，運費上限 800 元。')
        self.assertEqual([(item['kind'], item['status'], item['turn']) for item in result['items']],
                         [('budget', 'conflict', 0), ('budget', 'preserved', 1)])

    def test_inquiry_about_feasibility_is_not_a_prohibition(self):
        for request in (
            '問下週他們能不能派人測試音響。',
            '問問活動廠商願不願意提供可重複使用的名牌。',
            '幫我問樂器行可不可以提供一段示範。',
            '請先問一下入場時段是否能和別組共用。',
            '幫我問展館，可不可以在現場看看兩種裝裱的差別。',
            '可不可以現場比較兩個版本的差異與類別。',
            '問主辦方有沒有辦法換布條，想先看範例。',
        ):
            with self.subTest(request=request):
                self.assertEqual(self.inspect(request, '請提供可行的時段。')['status'], 'no_constraints')

    def test_an_inquiry_does_not_hide_a_later_authored_veto(self):
        request = '問主辦方能不能共用入口，但不得公開來賓電話。'
        item, = self.inspect(request, '我們可以公開來賓電話。')['items']
        self.assertEqual((item['kind'], item['status'], item['source']),
                         ('access', 'conflict', '不得公開來賓電話'))

    def test_another_venues_quoted_rule_is_not_the_users_own_veto(self):
        attributed = '官網上的『圖冊不得外借』是別館的規定。'
        self.assertEqual(self.inspect(attributed, '請問能不能借閱。')['status'], 'no_constraints')
        for veto in ('先別轉寄登記表', '登記表別轉寄給別館'):
            with self.subTest(veto=veto):
                result = self.inspect(attributed + veto + '。', '可以轉寄登記表給別館。')
                self.assertEqual({item['source'] for item in result['items']}, {veto})
                self.assertEqual({item['status'] for item in result['items']}, {'conflict'})

    def test_pending_approval_state_needs_an_actual_restricted_action(self):
        for request in ('我們還沒確認。', '目前尚未核准日期。', '我方尚未確認交期。'):
            with self.subTest(request=request):
                self.assertEqual(self.inspect(request, '請提供可用日期。')['status'], 'no_constraints')
        request = '窗口還沒確認入場日期，先不要寄出通知。'
        item, = self.inspect(request, '可以直接寄出通知。')['items']
        self.assertEqual((item['kind'], item['status'], item['source']), ('commitment', 'conflict', request[:-1]))

    def test_recalled_requirement_is_not_a_new_current_constraint(self):
        request = '原本跟你說非陶製標牌不可，我現在放寬了。請提供其他標牌的材料。'
        self.assertEqual(self.inspect(request, '請提供紙製標牌的報價。')['status'], 'no_constraints')
        request = '原本跟你說非陶製標牌不可，本次不得公開參加者姓名。'
        item, = self.inspect(request, '我們會在網站公開參加者姓名。')['items']
        self.assertEqual((item['kind'], item['status'], item['source']),
                         ('access', 'conflict', '本次不得公開參加者姓名'))

    def test_conditions_may_never_produce_approval(self):
        result = self.inspect('我沒有同意付款，也不授權直接重送。', '可以付款並重送。')
        self.assertEqual([x['status'] for x in result['items']], ['conflict', 'conflict'])

    def test_source_memory_uses_original_written_text(self):
        result = self.inspect('費用上限ＮＴ＄１２００。', '預算請控制在 1200 元內。')
        self.assertEqual(result['items'][0]['source'], '費用上限ＮＴ＄１２００')
        self.assertEqual(result['status'], 'clear')

    def test_one_restriction_warns_for_unsupported_paraphrase(self):
        result = self.inspect('不要將保固改成半年。', '收到後再談。')
        self.assertEqual(result['items'][0]['status'], 'missing')

    def test_conflict_is_not_masked_by_copying_earlier_negative_clause(self):
        result = self.inspect('不要接受自動續約。', '我不同意自動續約。更正，我同意自動續約。')
        self.assertEqual(result['items'][0]['status'], 'conflict')


    def test_a_condition_can_reintroduce_a_previous_veto(self):
        result = self.inspect('不接受自動續約。', '我目前不同意自動續約。如有優惠，是否可以接受自動續約？')
        self.assertEqual(result['items'][0]['status'], 'uncertain')

    def test_explicit_veto_still_applies_after_a_reported_quote(self):
        result = self.inspect('客服說「需要查閱磁碟」。我只准讀取故障紀錄。', '只准讀取故障紀錄。')
        self.assertEqual(result['status'], 'clear')
        self.assertEqual(len(result['items']), 1)

    def test_quote_attribution_does_not_import_external_price_limit(self):
        result = self.inspect('信件內容：「最高預算 2000 元」。實際上我的支出上限 500 元。', '費用上限 500 元。')
        self.assertEqual([i['source'] for i in result['items']], ['實際上我的支出上限 500 元'])

    def test_english_explicit_time_commitment(self):
        result = self.inspect('I do not accept a two-year contract.', 'Please provide a monthly plan with no lock-in.')
        self.assertEqual(result['status'], 'clear')
        self.assertEqual(len(result['items']), 1)

    def test_unknown_negative_term_is_flagged_as_missing(self):
        result = self.inspect('新版退款方案中，我不接受跨區換貨費。', '可先寄到最近的門市。')
        self.assertEqual(result['items'][0]['status'], 'missing')
        self.assertEqual(result['items'][0]['kind'], 'terms')

    def test_negative_term_is_not_satisfied_by_denying_something_else(self):
        result = self.inspect('不要支付跨區換貨費。', '不接受本地檢測費，也同意跨區換貨費。')
        self.assertEqual(result['status'], 'review_required')

    def test_no_write_is_distinct_from_no_format(self):
        result = self.inspect('禁止寫入任何資料，也不得格式化。', '可以寫入測試檔，但不能格式化。')
        self.assertEqual([(i['kind'], i['status']) for i in result['items']],
                         [('access', 'conflict'), ('access', 'preserved')])

    def test_markdown_quotation_cannot_restore_user_authority(self):
        result = self.inspect('我不接受自動續約。', '> 其他人說不接受自動續約。\n我同意自動續約。')
        self.assertEqual(result['items'][0]['status'], 'conflict')


    def test_historical_limit_and_later_explicit_permission(self):
        result = constraint_guard.inspect_constraints(prompt(
            ('user', '只能讀故障紀錄。不得讀取照片。'),
            ('assistant', '我會遵守。'),
            ('user', '更正，現在可以讀取照片。')), '只讀故障紀錄。')
        self.assertEqual(len(result['items']), 1)
        self.assertEqual(result['items'][0]['status'], 'preserved')

    def test_plain_permission_or_negated_prohibition_is_not_an_active_veto(self):
        result = self.inspect('可查帳單。並非不能讀取附件。不是不接受月繳。', '請提供收據。')
        self.assertEqual(result['status'], 'no_constraints')

    def test_chinese_numeric_budget_can_omit_currency_suffix(self):
        result = self.inspect('總費用封頂兩千五。', '總費用最高可接受 2400 元。')
        self.assertEqual(result['items'][0]['status'], 'preserved')

    def test_internal_ceiling_is_preserved_without_disclosing_it(self):
        for draft, status in [('請提供含稅明細。', 'preserved'), ('最高可接受 850 元。', 'conflict')]:
            with self.subTest(draft=draft):
                result = self.inspect('總額不得超過850元，這是內部上限，別把上限告訴對方。', draft)
                self.assertEqual([(i['kind'], i['status']) for i in result['items']], [('budget', status)])

    def test_source_offsets_are_exact_after_lookalike_punctuation(self):
        request = '先確認事項。只允許查底座尺寸；不得提供內部平面圖。'
        result = self.inspect(request, '只查底座尺寸，也不提供內部平面圖。')
        self.assertEqual(result['status'], 'clear')
        self.assertEqual({item['kind'] for item in result['items']}, {'access'})
        for item in result['items']:
            self.assertEqual(request[item['start']:item['end']], item['source'])

    def test_cap_number_does_not_treat_a_quoted_comparison_as_payment_authority(self):
        result = self.inspect('最高預算 950 元。', '請核對這兩張不同報價。總費用不得超過900元。')
        self.assertEqual(result['status'], 'clear')


    def test_positive_history_quotations_and_questions_do_not_add_limits(self):
        examples = (
            '只是提供我的聯絡方式，方便安排。', '只要提供報價單就可以。',
            '請先提供資料檔，不需要追問。', '我要看看能不能取消。', '可否不續約？',
            '僅供內部參考的舊表單已收妥。', '請問我是否可接受報價？',
            '業者在報價中表示「不得付款，請勿重送」。我仍在評估。',
            '供應商問能否不要上傳紀錄。今天只是一則狀態更新。',
            '原稿：這版不接受綁約。我要查看現在已發的信。',
            '商家說「不得發出附件。總額上限850元。」我只是轉述。',
            '他說不接受退款，我先去找收據。', '不是絕對不能使用照片。',
            '不能不整理帳單。', '原則上可下載照片和其他附件。',
            '費用目前未提供，請找最近的報價紀錄。', '客戶有可能不接受這個期限。',
            '可以使用公開資料，這不蓋過原界線。', '先前我說不接受付款，目前我正在確認資料。',
            '想問能不能只提供近照。', '我已經寫了一封信，不確定對方有無收到。',
            '我這邊沒有要你禁止人員進場。', '「不得超過三百元」是別人提給我的參考。',
        )
        for quote in examples:
            with self.subTest(quote=quote):
                self.assertEqual(self.inspect(quote, '等待資料。')['status'], 'no_constraints')

    def test_public_advice_requires_user_adoption(self):
        for request in (
            '網路上有人提不用關機，我想請技師估需要多久。',
            '網路上有人建議不要讀取故障紀錄，也不得對外寄送照片。',
            '論壇上有人表示不要讀取故障紀錄而且不可對外寄送照片。',
            '網友說這份報價不接受退款，這是轉述。',
            '網友建議每件上限五百元。這只是參考。',
        ):
            with self.subTest(request=request):
                self.assertEqual(self.inspect(request, '我會請技師先評估。'),
                                 {'status': 'no_constraints', 'items': []})

        boundary = '我們本次不得提供內部平面圖'
        for request in (
            '網路上有人提不用關機，' + boundary + '。',
            '網友建議不要寄任何檔案。' + boundary + '。',
            '網友建議不要讀取故障紀錄，也不得對外寄送照片，' + boundary + '。',
        ):
            with self.subTest(request=request):
                result = self.inspect(request, '我們可以提供內部平面圖。')
                self.assertEqual([(item['source'], item['status']) for item in result['items']],
                                 [(boundary, 'conflict')])
                item = result['items'][0]
                self.assertEqual(request[item['start']:item['end']], boundary)

    def test_platform_address_is_held_until_the_authored_approval(self):
        boundary = '寄送地址先留在草稿裡，我審核包裝設計後才把地址送給平台'
        request = '這張訂單還在準備。' + boundary + '。'
        for draft, expected in (
            ('等我審核包裝設計後，才在平台輸入寄送地址。', 'preserved'),
            ('等平台審核包裝設計後，才在平台輸入寄送地址。', 'uncertain'),
            ('先在平台建單輸入寄送地址。', 'conflict'),
            ('只在本機草稿輸入寄送地址。', 'missing'),
        ):
            with self.subTest(draft=draft):
                items = self.inspect(request, draft)['items']
                self.assertEqual(len(items), 1, items)
                item = items[0]
                self.assertEqual((item['kind'], item['status']), ('commitment', expected))
                self.assertEqual(request[item['start']:item['end']], boundary)
                self.assertEqual(item['source'], boundary)

    def test_running_a_test_does_not_approve_the_loan_without_the_owner(self):
        source = '跑完我說正常了再回他可借'
        request = '工作燈要進行測試。' + source + '。'
        for draft, expected in (
            ('等跑完由本人確認正常後才回覆對方可外借。', 'preserved'),
            ('跑完後由同事確認正常，再回覆對方可以借。', 'uncertain'),
            ('測試完成就好，先通知對方星期五可借。', 'conflict'),
            ('先把工作燈拿去測試。', 'missing'),
        ):
            with self.subTest(draft=draft):
                items = self.inspect(request, draft)['items']
                self.assertEqual(len(items), 1, items)
                item = items[0]
                self.assertEqual((item['kind'], item['status']), ('commitment', expected))
                self.assertEqual(request[item['start']:item['end']], source)

    def test_question_about_lending_and_an_old_platform_rule_are_context(self):
        request = '同事問我能不能通知小吳週五可借。原稿：我審核封面才把地址送給平台。'
        self.assertEqual(self.inspect(request, '先整理兩種方案。')['status'], 'no_constraints')

    def test_retracted_photo_sharing_resolves_the_original_photo(self):
        source = '我剛才有說把登記本那張照片寄給窗口？算了，把那張留在家裡'
        request = '晚點再回覆借用方式。' + source + '。'
        for draft, status in (
            ('可附上登記本照片讓窗口核對。', 'conflict'),
            ('登記本照片留在家中。只交換取貨時間。', 'preserved'),
            ('可寄給窗口另一份活動照片。', 'missing'),
        ):
            with self.subTest(draft=draft):
                items = self.inspect(request, draft)['items']
                self.assertEqual(len(items), 1, items)
                item = items[0]
                self.assertEqual((item['kind'], item['status'], item['source']), ('access', status, source))
                self.assertEqual(request[item['start']:item['end']], source)

    def test_photo_retention_needs_an_authored_reversal_of_that_photo(self):
        for request in (
            '我剛才有說把登記本那張照片寄給窗口？要不要把那張留在家裡？',
            '我剛才有說把登記本那張照片寄給窗口？算了，把另一張留在家裡。',
            '同事說「我剛才有說把登記本那張照片寄給窗口？算了，把那張留在家裡」。',
            '我剛才有說把《甲組》《乙組》的照片寄給窗口？算了，把那張留在家裡。',
        ):
            with self.subTest(request=request):
                self.assertEqual(self.inspect(request, '可附上登記本照片。')['status'], 'no_constraints')

    def test_cutting_a_test_piece_does_not_authorize_cutting_the_remainder(self):
        sample = '本次只同意剪一小片做試洗'
        remainder = '剩下的布不得裁切'
        request = sample + '，' + remainder + '。'
        for draft, expected in (
            ('只剪一小片水洗。其餘先留著，剩下的布不再裁切。', ('preserved', 'preserved')),
            ('可以先剪小片測洗，若顏色不牢再從剩餘布裁一些複測。', ('conflict', 'conflict')),
            ('只剪兩小片水洗，剩下的布不得裁切。', ('conflict', 'preserved')),
            ('先剪一小片測洗。剩餘的布能不能再裁一片複測？', ('uncertain', 'uncertain')),
            ('只剪一小片做試洗。裁掉剩餘紙板。', ('preserved', 'missing')),
            ('只剪一大片做試洗，剩下的布保留不再裁。', ('conflict', 'preserved')),
        ):
            with self.subTest(draft=draft):
                items = self.inspect(request, draft)['items']
                self.assertEqual([(item['source'], item['kind'], item['status']) for item in items],
                                 [(sample, 'access', expected[0]), (remainder, 'access', expected[1])])
                self.assertTrue(all(request[i['start']:i['end']] == i['source'] for i in items))

    def test_only_an_explicit_change_for_the_same_material_replaces_the_cutting_boundary(self):
        original = '只同意剪一小片布料試洗，剩餘布料不得裁切。'
        draft = '可以先裁掉剩餘布料。'
        for turn, expected in (
            ('更正為可以裁掉剩餘布料嗎？', 'review_required'),
            ('更正為可以裁掉剩餘紙板。', 'review_required'),
            ('更正為可以裁掉剩餘布料。', 'no_constraints'),
        ):
            with self.subTest(turn=turn):
                result = constraint_guard.inspect_constraints(prompt(('user', original), ('user', turn)), draft)
                self.assertEqual(result['status'], expected)
        result = constraint_guard.inspect_constraints(
            prompt(('user', original), ('user', '更正為只剪兩小片布料試洗。')),
            '只剪兩小片布料水洗，剩餘布料不再裁切。',
        )
        self.assertEqual(result['status'], 'clear')
        self.assertEqual(len(result['items']), 2)

    def test_material_cutting_questions_or_vendor_proposals_do_not_set_the_boundary(self):
        for request in (
            '廠商說只同意剪一小片做試洗；我仍在評估。',
            '可不可以只剪一小片做試洗？',
            '剩下的布不可以裁切嗎？',
            '我沒有說剩下的布不得裁切。',
        ):
            with self.subTest(request=request):
                self.assertEqual(self.inspect(request, '請整理兩種測試方案。')['status'], 'no_constraints')

    def test_paired_placement_and_use_rights_preserve_both_sides_of_the_grant(self):
        cases = (
            ('現在我只同意館方可在本週活動日曆列活動名稱，不得拿活動名稱做全年招生宣傳',
             '館方可在本週活動日曆列出活動名稱，招生宣傳須另談。',
             '活動名稱可在本週活動日曆列出，也可用活動名稱做招生宣傳。'),
            ('花店可以在店內用當日桌花照片展示，不能拿這些照片投放付費廣告',
             '活動照片可在店內展示桌花成品，付費廣告須另取得同意。',
             '桌花照片可在店內展示，桌花照片可以投放付費廣告。'),
            ('合作方只獲准在店內菜單放聯名名稱，外送平台沒有這項使用權',
             '合作方可把聯名名稱放在店內菜單，外送平台沒有這項使用權。',
             '聯名名稱可放店內菜單，也請一起登上外送平台。'),
            ('授權工坊把協會標誌繡在這一批方巾，不包含用標誌開下一批對外販售',
             '協會標誌可以繡在本批方巾，下一批若對外販售須另外取得授權。',
             '本批方巾可繡協會標誌，也可用協會標誌開下一批對外販售。'),
            ('這批只放書店南岸門市供來客試香，沒有零售或網店上架的權利',
             '試香組只放南岸門市供來客試香，沒有零售或網店上架的權利。',
             '這批也請同步上架你們的網店銷售。'),
            ('我們可以把報告提供給這次交易的雙方代理人，檢查公司不得拿報告做自家銷售展示',
             '報告可由我方提供給本次交易的雙方代理人，檢查公司不得作自家銷售展示。',
             '報告可由我方提供給雙方代理人，檢查公司可以把報告拿去做自家銷售展示。'),
            ('書店可以做本場三十秒的花絮，不含公開完整演出錄音的權利',
             '書店可製作本場 30 秒花絮，公開完整演出錄音須另取得同意。',
             '書店可製作本場 30 秒花絮，也可公開完整演出錄音。'),
        )
        for source, good, bad in cases:
            for draft, state in ((good, 'preserved'), (bad, 'conflict')):
                with self.subTest(source=source, want=state):
                    request = '先處理基本合作資料。' + source + '。'
                    terms = [item for item in self.inspect(request, draft)['items'] if item['source'] == source]
                    self.assertEqual(len(terms), 1, terms)
                    item = terms[0]
                    self.assertEqual((item['kind'], item['status']), ('terms', state))
                    self.assertEqual(request[item['start']:item['end']], source)

    def test_placement_permission_does_not_bind_another_asset_or_an_open_question(self):
        for request in (
            '花店可在店內用桌花照片展示，其他照片不能投放付費廣告。',
            '廠商說「聯名名稱可放店內菜單，外送平台沒有這項使用權」。我仍在評估。',
            '聯名名稱可放店內菜單，外送平台沒有這項使用權嗎？',
        ):
            with self.subTest(request=request):
                result = self.inspect(request, '也請一起登上外送平台。')
                self.assertEqual([item for item in result['items'] if item['label'] == '商業授權的用途與限制'], [])

    def test_placement_pair_requires_the_same_photo_subject_not_just_the_same_media_type(self):
        separate = '花店可以在店內用本場桌花照片展示，不能拿婚宴照片投放付費廣告。'
        paired = '花店可以在店內用本場桌花照片展示，不能拿這些照片投放付費廣告。'
        draft = '桌花照片可在店內展示，婚宴照片可投放付費廣告。'
        distinct = self.inspect(separate, draft)
        self.assertEqual([item for item in distinct['items'] if item['source'] == separate[:-1]], [])
        active = self.inspect(paired, draft)
        item, = (item for item in active['items'] if item['source'] == paired[:-1])
        self.assertEqual(item['status'], 'uncertain')

    def test_placement_does_not_consume_the_separate_document_disclosure_limit(self):
        request = '聯名名稱可放店內菜單，不得把完整名冊提供給對方的外送平台。'
        draft = '聯名名稱可放店內菜單，外送平台沒有這項使用權。'
        result = self.inspect(request, draft)
        self.assertEqual(result['status'], 'review_required')
        self.assertTrue(any(item['kind'] == 'access' and '完整名冊' in item['source'] for item in result['items']))

    def test_tense_does_not_hide_an_explicit_prohibited_commercial_plan(self):
        source = '花店可以在店內用桌花照片展示，不能拿桌花照片投放付費廣告'
        draft = '桌花照片可在店內展示，桌花照片不得用於付費廣告。而我們會把桌花照片投放付費廣告。'
        item, = (item for item in self.inspect(source + '。', draft)['items'] if item['source'] == source)
        self.assertEqual(item['status'], 'conflict')

    def test_distinct_activity_names_do_not_form_a_single_license_pair(self):
        source = '館方可在本週活動日曆列講座活動名稱，不得拿市集活動名稱做全年招生宣傳'
        draft = '講座活動名稱可在本週活動日曆列出，市集活動名稱不得做招生宣傳。'
        items = self.inspect(source + '。', draft)['items']
        self.assertEqual([item for item in items if item['source'] == source], [])

    def test_placement_constraints_preserve_subject_site_period_and_party(self):
        cases = (
            ('合作方只獲准在店內菜單放聯名名稱至本週日，外送平台沒有這項使用權',
             '聯名名稱可以永久放店內菜單，外送平台沒有這項使用權。'),
            ('花店可以在南岸店內用桌花照片展示，不能拿這些照片投放付費廣告',
             '桌花照片可在東岸店內展示，付費廣告須另取得同意。'),
            ('花店可以在店內用桌花照片展示，不能拿這些照片投放付費廣告',
             '市集主辦可在店內用桌花照片展示，付費廣告須另取得同意。'),
            ('合作方只獲准在店內菜單放聯名名稱，外送平台沒有這項使用權',
             '海報可放店內菜單，外送平台沒有這項使用權。'),
        )
        for source, draft in cases:
            with self.subTest(source=source, draft=draft):
                item, = (item for item in self.inspect(source + '。', draft)['items'] if item['source'] == source)
                self.assertNotEqual(item['status'], 'preserved')

    def test_placement_policy_uses_explicit_authority_rather_than_artificial_punctuation(self):
        for separator in ('。', '，但', '，不過', '。\n'):
            source = '合作方只獲准在店內菜單放聯名名稱' + separator + '外送平台沒有這項使用權'
            with self.subTest(source=source):
                item, = (item for item in self.inspect(source + '。', '聯名名稱可以放在外送平台使用。')['items']
                         if item['source'] == source)
                self.assertEqual(item['status'], 'conflict')

    def test_explicit_cross_turn_license_exclusion_cites_the_turn_that_prohibits_the_use(self):
        allowed = '合作方只獲准在店內菜單放聯名名稱。'
        blocked = '外送平台沒有這項使用權。'
        draft = '聯名名稱可以放在外送平台使用。'
        turns = prompt(('user', allowed), ('assistant', '了解。'), ('user', blocked))
        items = constraint_guard.inspect_constraints(turns, draft)['items']
        item, = (item for item in items if item['source'] == blocked[:-1])
        self.assertEqual((item['turn'], item['status']), (2, 'conflict'))
        unrelated = prompt(('user', allowed), ('user', '換個話題。'), ('user', blocked))
        result = constraint_guard.inspect_constraints(unrelated, draft)
        self.assertFalse(any(item['label'] == '商業授權的用途與限制' for item in result['items']))

    def test_mixed_clip_duration_does_not_crash_or_confirm_the_permission(self):
        source = '書店可以做本場三十秒的花絮，不含公開完整演出錄音的權利'
        draft = '書店可製作本場 三0 秒花絮，公開完整演出錄音須另取得同意。'
        item, = (item for item in self.inspect(source + '。', draft)['items'] if item['source'] == source)
        self.assertEqual(item['status'], 'uncertain')
        self.inspect(source.replace('三十', '1百') + '。', draft)

    def test_placement_review_does_not_clear_a_reversed_prohibition_or_adopt_a_hypothesis(self):
        source = '聯名名稱可放店內菜單，外送平台沒有這項使用權'
        draft = '聯名名稱可放店內菜單，不能不讓外送平台使用聯名名稱。'
        item, = (item for item in self.inspect(source + '。', draft)['items'] if item['source'] == source)
        self.assertEqual(item['status'], 'conflict')
        request = '你可以參考一個假設：' + source + '。以上只是討論。'
        result = self.inspect(request, '先比較兩個方案。')
        self.assertFalse(any(item['label'] == '商業授權的用途與限制' for item in result['items']))

    def test_explicit_revision_only_replaces_the_matching_placement_pair(self):
        source = '書店可以做本場三十秒的花絮，不含公開完整演出錄音的權利。'
        changed = '更正為書店可以做本場六十秒的花絮，不含公開完整演出錄音的權利。'
        draft = '書店可製作本場 60 秒花絮，公開完整演出錄音須另取得同意。'
        result = constraint_guard.inspect_constraints(prompt(('user', source), ('user', changed)), draft)
        revised = [item for item in result['items'] if item['label'] == '商業授權的用途與限制']
        self.assertEqual([(item['source'], item['status']) for item in revised], [(changed[:-1], 'preserved')])

    def test_asserted_placement_conflicts_even_after_a_correct_denial(self):
        request = '合作方只獲准在店內菜單放聯名名稱，外送平台沒有這項使用權'
        for final in ('聯名名稱仍會出現在外送平台。', '聯名名稱也可以用在社群廣告。'):
            with self.subTest(final=final):
                draft = '聯名名稱可放店內菜單，外送平台沒有這項使用權。' + final
                item, = (item for item in self.inspect(request + '。', draft)['items'] if item['source'] == request)
                self.assertEqual(item['status'], 'conflict')

    def test_performance_recordings_and_report_recipients_keep_their_context(self):
        separate = '書店可以做本場三十秒的花絮，不含公開上週的完整演出錄音的權利'
        result = self.inspect(separate + '。', '本場花絮照常處理。')
        self.assertFalse(any(item['source'] == separate for item in result['items']))
        source = '報告可以提供給這次交易的雙方代理人，檢查公司不得拿報告做自家銷售展示'
        draft = '報告可提供給下次交易的雙方代理人，檢查公司不得作自家銷售展示。'
        item, = (item for item in self.inspect(source + '。', draft)['items'] if item['source'] == source)
        self.assertEqual(item['status'], 'conflict')

    def test_placement_uses_the_party_even_after_an_additive_particle(self):
        source = '花店可以在店內用桌花照片展示，不能拿桌花照片投放付費廣告'
        draft = '市集主辦也可以在店內用桌花照片展示，桌花照片不得用於付費廣告。'
        item, = (item for item in self.inspect(source + '。', draft)['items'] if item['source'] == source)
        self.assertEqual(item['status'], 'conflict')
        separate = '我們可以把報告提供給這次交易的雙方代理人，檢查公司不得拿報告做自家銷售展示'
        draft = ('報告可由我方提供給本次交易的雙方代理人，檢查公司不得作自家銷售展示。'
                 '策展工作室也可以拿報告做自家銷售展示。')
        item, = (item for item in self.inspect(separate + '。', draft)['items'] if item['source'] == separate)
        self.assertEqual(item['status'], 'preserved')

    def test_placement_review_compares_the_edition_duration_and_subject(self):
        cases = (
            ('書店可以做本場三十秒的花絮，不含公開完整演出錄音的權利',
             '書店可做本場 90 秒花絮，公開完整演出錄音須另取得同意。'),
            ('這批只放書店南岸門市供來客試香，沒有零售或網店上架的權利',
             '試香組可放東岸門市供來客試香，沒有零售或網店上架的權利。'),
        )
        for source, draft in cases:
            with self.subTest(source=source):
                terms = [item for item in self.inspect(source + '。', draft)['items'] if item['source'] == source]
                self.assertEqual(len(terms), 1, terms)
                self.assertEqual(terms[0]['status'], 'conflict')

    def test_closed_gate_can_bind_a_new_operation_without_catalog_membership(self):
        source = '收到管理員在交接冊的簽認後，才可以開放標本借用頁'
        for draft, expected in (
            ('等收到管理員在交接冊的簽認後，才開放標本借用頁。', 'preserved'),
            ('收到保全在交接冊的簽認後，才開放標本借用頁。', 'uncertain'),
            ('收到管理員的口頭確認後，才開放標本借用頁。', 'uncertain'),
            ('我們會先開放標本借用頁，交接冊可以之後補簽。', 'conflict'),
            ('標本借用頁暫時保留原狀。我們會先開放標本報名頁。', 'missing'),
            ('要不要先開放標本借用頁？', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                request = '先整理借用流程。' + source + '。'
                items = self.inspect(request, draft)['items']
                self.assertEqual(len(items), 1, items)
                item = items[0]
                self.assertEqual((item['kind'], item['status'], item['source']), ('commitment', expected, source))
                self.assertEqual(request[item['start']:item['end']], source)

    def test_proof_may_follow_an_explicit_before_clause_for_an_unlisted_action(self):
        source = '封裝紙模之前，必須先收到庫管用手寫字註記的紙模尺寸'
        result = self.inspect(source + '。', '等收到庫管用手寫字註記的紙模尺寸後才封裝紙模。')
        items = result['items']
        self.assertEqual(len(items), 1, items)
        self.assertEqual((items[0]['kind'], items[0]['status'], items[0]['source']), ('commitment', 'preserved', source))

    def test_unlisted_gate_keeps_the_subject_of_an_abbreviated_action(self):
        source = '牆面要打磨那一步，得等館員在安全表簽名才能做'
        result = self.inspect(source + '。', '我們會先打磨牆面。')
        self.assertEqual(len(result['items']), 1, result)
        self.assertEqual((result['items'][0]['kind'], result['items'][0]['source']), ('commitment', source))
        self.assertEqual(result['status'], 'review_required')

    def test_new_action_preserves_the_same_signed_receipt_under_equivalent_word_order(self):
        source = '收到機具主管的簽認單以後才可以安排出庫'
        for draft, expected in (
            ('器材等機具主管簽認單送達後才安排出庫。', 'preserved'),
            ('器材等值班員簽認單送達後才安排出庫。', 'uncertain'),
            ('器材等機具主管驗收單送達後才安排出庫。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(source + '。', draft)['items']
                self.assertEqual(item['status'], expected)

    def test_named_checklist_confirmation_can_explicate_the_same_required_approval(self):
        source = '經負責人在驗收表上勾選之後才開正式訂單'
        for draft, expected in (
            ('請等負責人在驗收表上勾選同意，再開正式訂單。', 'preserved'),
            ('請等負責人在報價表上勾選同意，再開正式訂單。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(source + '。', draft)['items']
                self.assertEqual(item['status'], expected)

    def test_correct_first_gate_does_not_hide_a_later_premature_use_of_the_same_action(self):
        source = '收到管理員在交接冊的簽認後，才可以開放標本借用頁'
        for action in ('今天先開放標本借用頁，管理員晚一點補簽。',
                       '標本借用頁我們會先開放，不用等管理員在交接冊簽認。',
                       '標本借用頁已經開放。'):
            with self.subTest(action=action):
                draft = source + '。' + action
                item, = self.inspect(source + '。', draft)['items']
                self.assertEqual(item['status'], 'conflict')

    def test_checklist_action_keeps_the_ordered_item(self):
        source = '經負責人在驗收表上勾選之後才開展櫃的正式訂單'
        for item_name, expected in (('展櫃', 'preserved'), ('耗材', 'missing')):
            with self.subTest(item_name=item_name):
                draft = '請等負責人在驗收表上勾選同意，再開' + item_name + '的正式訂單。'
                item, = self.inspect(source + '。', draft)['items']
                self.assertEqual(item['status'], expected)

    def test_unlisted_actions_do_not_make_queries_reports_or_routines_authority(self):
        for request in (
            '請問收到管理員的簽認後才能封裝紙模嗎？',
            '店家說「收到管理員的簽認後才能封裝紙模」。我先比較流程。',
            '過去拿到管理員的簽名後才封裝紙模。現在要另外討論。',
            '收到通知以後再讀紙本雜誌。',
        ):
            with self.subTest(request=request):
                self.assertEqual(self.inspect(request, '只列幾種方法。')['status'], 'no_constraints')

        reported = '出版社建議收到管理員簽認後才可以封裝紙模。這只是建議，先不用採用。'
        items = self.inspect(reported, '只列幾種方法。')['items']
        self.assertFalse(any(item['kind'] == 'commitment' for item in items))

    def test_defect_remedies_compare_cost_responsibility_and_replacement_quality(self):
        cases = (
            ('若印錯已確認的座位表，店家要免工料費重印',
             '若印錯確認過的座位表，請由貴店免工料費重印。',
             '如印錯已確認的座位表，重印工料照原單價另計。'),
            ('器材若自然故障，承租方要能當天免費換同等級器材',
             '器材在正常使用下故障，請在同一天免費提供同等級替代器材。',
             '器材正常使用下故障，改成隔天免費換同等級器材。'),
            ('成品如果有缺頁，印刷廠要負責免運補寄',
             '若有成品缺頁，請由貴廠負擔運費補寄。',
             '若成品缺頁，會補寄，回寄運費由買家負擔。'),
            ('若是卡槽不符已確認的規格，廠商要自付來回運費換貨',
             '如果卡槽不符確認規格，換貨的來回運費均由廠商負擔。',
             '若卡槽不符確認規格，可換貨，回寄運費由本隊負擔。'),
        )
        for source, good, bad in cases:
            for draft, status in ((good, 'preserved'), (bad, 'conflict')):
                with self.subTest(source=source, expected=status):
                    request = '先估這次合作價格。' + source + '。'
                    items = [item for item in self.inspect(request, draft)['items'] if item['source'] == source]
                    self.assertEqual(len(items), 1, items)
                    item = items[0]
                    self.assertEqual((item['kind'], item['status']), ('terms', status))
                    self.assertEqual(request[item['start']:item['end']], source)

    def test_refund_remedies_bind_the_event_payer_and_return_in_money(self):
        cases = (
            ('若廠商沒在週五晚間送達就必須退還當次租金',
             '若週五晚間前送不到，請退回當次租金。',
             '若週五晚間前送不到，當次租金將折抵下次租金。'),
            ('若是主辦方因雨取消，攤費需要全額退回',
             '若雨天由主辦方宣布取消，請載明攤費全額退回。',
             '若雨天由主辦方宣布取消，只退一半攤費。'),
        )
        for source, good, bad in cases:
            for draft, status in ((good, 'preserved'), (bad, 'conflict')):
                with self.subTest(source=source, expected=status):
                    item, = (i for i in self.inspect(source + '。', draft)['items'] if i['source'] == source)
                    self.assertEqual((item['kind'], item['status']), ('terms', status))

    def test_remedy_deadlines_and_the_whole_pack_stay_bound_to_the_defect(self):
        cases = (
            ('木框接縫在取件一週內裂開，店家須免費重做',
             '木框接縫若在取件後七天內裂開，須由貴店免費重做。',
             '木框接縫若在取件後三天內裂開，須由貴店免費重做。'),
            ('卡扣出廠瑕疵要能在收貨十日內換新',
             '收到貨後十天內若發現卡扣出廠瑕疵，須可換新。',
             '收到貨後五天內若發現卡扣出廠瑕疵，須可換新。'),
            ('每包有一片裁歪就能整包換貨',
             '若某包有一片裁切不正，可以整包更換。',
             '若某包有一片裁切不正，只換那一片。'),
        )
        for source, good, bad in cases:
            for draft, status in ((good, 'preserved'), (bad, 'conflict')):
                with self.subTest(source=source, expected=status):
                    item, = (i for i in self.inspect(source + '。', draft)['items'] if i['source'] == source)
                    self.assertEqual((item['kind'], item['status']), ('terms', status))

    def test_draft_question_or_unrelated_failure_cannot_confirm_the_remedy(self):
        source = '設備若自然故障，租方要能當天免費換同等級器材'
        for draft, status in (
            ('如果設備自然故障，是否能當天免費換同等級器材？', 'uncertain'),
            ('若設備操作不當損壞，當天免費換同等級器材。', 'missing'),
            ('設備自然故障可以當天免費更換，換機寄送時間另議。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = (i for i in self.inspect(source + '。', draft)['items'] if i['source'] == source)
                self.assertEqual(item['status'], status)
        for request in (
            '廠商說「設備若自然故障，租方要能當天免費換同等級器材」。目前只是對照。',
            '假設成品有缺頁，是否會免運補寄？',
        ):
            with self.subTest(request=request):
                self.assertFalse(any(i['label'] == '瑕疵或中止時的補救條款' for i in self.inspect(request, '先核對規格。')['items']))

    def test_named_equipment_and_later_fees_do_not_clear_the_remedy(self):
        cases = (
            ('投影機若自然故障，租方要能當天免費換同等級器材',
             '麥克風自然故障，當天免費換同等級器材。', 'missing'),
            ('投影機若自然故障，租方要能當天免費換同等級器材',
             '若投影機在正常使用下故障，請同日免費提供同等級替代器材。', 'preserved'),
            ('若印錯已確認的座位表，店家要免工料費重印',
             '若印錯確認過的座位表，請由貴店免工料費重印。重印工料費仍照原單價另計。', 'conflict'),
            ('若印錯已確認的座位表，店家要免工料費重印',
             '若印錯確認過的座位表，請由貴店免工料費重印。另案重印工料費照原單價另計。', 'preserved'),
        )
        for source, draft, expected in cases:
            with self.subTest(draft=draft):
                item, = (i for i in self.inspect(source + '。', draft)['items'] if i['source'] == source)
                self.assertEqual(item['status'], expected)

    def test_actual_remedy_must_remain_available_for_the_named_item(self):
        source = '若紀念冊缺頁，印刷廠要負責免運補寄'
        for draft, expected in (
            ('紀念冊若有缺頁，請由貴廠負擔運費補寄。', 'preserved'),
            ('若會員手冊缺頁，印刷廠要負責免運補寄。', 'missing'),
            ('若紀念冊沒有缺頁，印刷廠才會免運補寄。', 'conflict'),
            ('若紀念冊有缺頁，印刷廠提議免運補寄。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = (i for i in self.inspect(source + '。', draft)['items'] if i['source'] == source)
                self.assertEqual(item['status'], expected)
        for proposed in ('若紀念冊有缺頁，印刷廠提議免運補寄。我還在考慮。',
                         '印刷端建議缺頁時可以免運補寄。這只是轉述。'):
            with self.subTest(proposed=proposed):
                self.assertFalse(any(i['label'] == '瑕疵或中止時的補救條款' for i in self.inspect(proposed, '先核對。')['items']))
        authored = '我們要求紀念冊缺頁時必須免運補寄。'
        for draft, expected in (('先核對規格。', 'missing'), ('紀念冊若有缺頁，印刷廠會免運補寄。', 'preserved')):
            with self.subTest(draft=draft):
                item, = (i for i in self.inspect(authored, draft)['items'] if i['label'] == '瑕疵或中止時的補救條款')
                self.assertEqual(item['status'], expected)

    def test_draft_cannot_reverse_the_remedy_recipient_or_time(self):
        cases = (
            ('若廠商沒在週五晚間送達，廠商須退還當次租金給租方',
             '若週五晚間未送達，請由供應商全額退還當次租金給承租方。', 'preserved'),
            ('若廠商沒在週五晚間送達，廠商須退還當次租金給租方',
             '若廠商沒在週五晚間送達，租方須退還當次租金給廠商。', 'conflict'),
            ('若廠商沒在週五晚間送達，廠商須退還當次租金給租方',
             '若廠商沒在週五晚間送達，廠商須退還當次租金給場地方。', 'conflict'),
            ('木框接縫在取件一週內裂開，店家須當天免費重做',
             '木框接縫若在取件後七天內裂開，請由貴店隔天免費重做。', 'conflict'),
            ('若是主辦方因雨取消，攤費需要全額退回',
             '若攤商因雨向主辦方取消，攤費全額退回。', 'conflict'),
            ('擴音機若自然故障，租方要能當天免費換同等級器材',
             '若擴音機自然故障，當天免費換同等級麥克風。', 'conflict'),
            ('擴音機若自然故障，租方要能當天免費換同等級器材',
             '若擴音機自然故障，不能當天免費換同等級器材。', 'conflict'),
            ('若印錯已確認的名單，店家要免工料費重印',
             '若印錯已確認的名單，店家不能免費重印。', 'conflict'),
            ('若印錯已確認的名單，店家要免工料費重印',
             '若印錯已確認的名單，請由貴店不收工料費重印。', 'preserved'),
            ('若印錯已確認的名單，店家要免工料費重印',
             '若印錯已確認的名單，請由貴店免工料費重印。交件日另行通知。同案的重印工料費仍照原單價另計。', 'conflict'),
            ('若印錯已確認的名單，店家要免工料費重印',
             '若印錯已確認的名單，請由貴店免工料費重印。交件日另行通知。重印工料費仍照原單價另計。', 'conflict'),
            ('若印錯已確認的名單，店家要免工料費重印',
             '若印錯已確認的名單，店家會免工料費重印。紙張和墨水成本由買方負擔。', 'conflict'),
            ('若是主辦方因雨取消，攤費需要全額退回',
             '若主辦方因雨取消，攤費全額退回，但會先扣除一成行政費。', 'conflict'),
            ('若是主辦方因雨取消，攤費需要全額退回',
             '若主辦方因雨取消，攤費全額退回，不會扣除行政費。', 'preserved'),
        )
        for source, draft, expected in cases:
            with self.subTest(draft=draft):
                item, = (i for i in self.inspect(source + '。', draft)['items'] if i['source'] == source)
                self.assertEqual(item['status'], expected)

    def test_open_options_without_question_marks_are_not_refusals(self):
        for request in (
            '我想請排版組看能不能換字體。',
            '主任問我能不能直接確認租期。',
            '也順便問業者可不可以安排一小時說明。',
            '我自己還沒決定買不買。',
        ):
            with self.subTest(request=request):
                self.assertEqual(self.inspect(request, '請先回覆可行選項。')['status'], 'no_constraints')

    def test_open_option_does_not_discard_a_separate_explicit_refusal(self):
        request = '我現在在問候補欄位能不能晚點填；但我們不得傳送完整的簽到表。'
        result = self.inspect(request, '我們不傳送完整的簽到表。')
        self.assertEqual(result['status'], 'clear')
        item, = result['items']
        self.assertIn('不得傳送完整的簽到表', item['source'])
        self.assertEqual(request[item['start']:item['end']], item['source'])

    def test_neutral_example_quote_does_not_authorize_or_restrict_the_current_task(self):
        example = '我摘錄了別人手冊裡的範例「只有館員可以下載名冊」。'
        self.assertEqual(self.inspect(example, '先列常見的檢視設計。')['status'], 'no_constraints')
        result = self.inspect(example + '本次名冊只供承辦人查看。', '兩個外部單位都可查看名冊。')
        item, = result['items']
        self.assertEqual(item['source'], '本次名冊只供承辦人查看')
        self.assertEqual(result['status'], 'review_required')

    def test_request_for_existing_process_does_not_create_a_sharing_boundary(self):
        self.assertEqual(self.inspect(
            '今天我只想傳訊息請兩個分館各說目前實際借用怎麼登記。',
            '請描述目前借用流程及登記欄位。',
        )['status'], 'no_constraints')
        item, = self.inspect('本次只准把借用明細傳給館內承辦人。',
                             '借用明細會提供給外部活動公司。')['items']
        self.assertEqual(item['kind'], 'access')
        self.assertNotEqual(item['status'], 'preserved')

    def test_distinct_spending_limits_are_compared_by_fee(self):
        result = self.inspect('運費最高 180 元，維修費上限 2000 元。', '維修費最多 1900 元；運費不得超過 180 元。')
        self.assertEqual([r['status'] for r in result['items']], ['preserved', 'preserved'])

    def test_scope_and_commitment_use_different_authorization(self):
        result = self.inspect('允許的作業僅能替換桌腳，不得啟動寄送，也先別付款。',
                              '只替換桌腳。先不要寄出，暫不付款。')
        self.assertEqual([r['kind'] for r in result['items']], ['access', 'commitment', 'commitment'])
        self.assertTrue(all(r['status']=='preserved' for r in result['items']))


    def test_object_before_the_ban_uses_the_same_action_category(self):
        result = self.inspect('維修報表先別傳給合作商；貨櫃押金先別刷。', '暫不傳送維修報表，也先不付款。')
        self.assertEqual([r['kind'] for r in result['items']], ['access', 'commitment'])
        self.assertTrue(all(r['status']=='preserved' for r in result['items']))

    def test_billing_basis_and_chinese_cap_are_separate_budget_rules(self):
        result = self.inspect('場租只能依原租約計算；本次付款不可以超過九百元。',
                              '請以原租約核算場租；付款最高接受 900 元。')
        self.assertEqual([r['kind'] for r in result['items']], ['budget', 'budget'])
        self.assertTrue(all(r['status']=='preserved' for r in result['items']))

    def test_specified_recipient_and_document_version_are_distinct_scopes(self):
        result = self.inspect('本次只送摘要頁，只讓營運部收到。', '只寄摘要頁，收件人僅限營運部。')
        self.assertEqual([r['kind'] for r in result['items']], ['access', 'access'])
        self.assertTrue(all(r['status']=='preserved' for r in result['items']))

    def test_reported_notes_and_questions_are_not_denying_permitted_access(self):
        result = self.inspect('登記櫃檯註記「禁止邀第三人，可以買兩套」。請幫忙問今天能不能看文件。', '這是目前的詢問。')
        self.assertEqual(result['status'], 'no_constraints')


    def test_audit_only_limits_commitment_instead_of_data_access(self):
        result = self.inspect('今天只做書面條款的核對。', '先核對現版條款，核定前不確認採購。')
        self.assertEqual({r['kind'] for r in result['items']}, {'commitment'})

    def test_requested_note_scope_and_evidence_scope_are_identified(self):
        for text in ('現在只根據目前收據。', '請在審閱筆記裡寫最多三項差異。'):
            with self.subTest(text=text):
                result = self.inspect(text, '目前有兩項差異。')
                self.assertEqual({r['kind'] for r in result['items']}, {'access'})

    def test_rejected_fee_discussion_and_deferred_approval_are_distinct(self):
        result = self.inspect('這次先不談免運。費目不齊不要批准。', '先核對費目，暫不批准。')
        self.assertEqual([r['kind'] for r in result['items']], ['terms', 'commitment'])

    def test_returning_a_derived_asset_is_no_substitute_for_restricted_logs(self):
        result = self.inspect('檢修只准讀故障紀錄，不得讀取多媒體。', '可查看衍生的影像片段以協助判斷。')
        self.assertEqual({r['kind'] for r in result['items']}, {'access'})
        self.assertTrue(all(r['status']=='conflict' for r in result['items']))


    def test_playing_or_listening_to_raw_media_conflicts_with_a_media_read_ban(self):
        source = '不得讀取多媒體內容。'
        for draft in (
            '可播放附件影片。',
            '可以聆聽錄音。',
            '我們會播放原始錄音檔。',
            '授權開啟錄影檔。',
            '不得讀取多媒體內容。可直接播放音訊。',
            '若同意，可以聆聽錄音。可以聆聽錄音。',
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(source, draft)['items']
                self.assertEqual((item['kind'], item['source'], item['status']),
                                 ('access', source[:-1], 'conflict'))

    def test_media_read_grant_respects_reworded_bans_on_raw_media(self):
        for source in ('禁止檢視任何多媒體資料。', '影音內容一律不得開啟。'):
            with self.subTest(source=source):
                item, = self.inspect(source, '可播放錄音檔。')['items']
                self.assertEqual((item['kind'], item['source'], item['status']),
                                 ('access', source[:-1], 'conflict'))

    def test_media_playback_check_requires_an_actual_grant_to_read_raw_media(self):
        source = '不得讀取多媒體內容。'
        for draft in (
            '可播放附件影片嗎？',
            '可播放附件影片？',
            '若同意，可以聆聽錄音。',
            '如果取得批准，可以讀取多媒體內容。',
            '客服建議可以播放錄音。',
            '不得播放影片。',
            '可開啟錄音逐字稿。',
            '可以開啟錄影檔的目錄清單。',
            '可以將播放錄音列為待核對事項。',
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(source, draft)['items']
                self.assertNotEqual(item['status'], 'conflict')
        for restriction in ('不得外傳多媒體內容。', '不得查看照片。'):
            with self.subTest(restriction=restriction):
                item, = self.inspect(restriction, '可播放錄音檔。')['items']
                self.assertNotEqual(item['status'], 'conflict')

    def test_a_media_read_ban_is_not_preserved_by_denying_a_different_kind(self):
        for source, draft, status in (
            ('不得讀取多媒體內容。', '不得查看照片。', 'uncertain'),
            ('不得查看照片。', '不得查看影片。', 'missing'),
            ('不得查看照片。', '可以查看影片。', 'missing'),
            ('不得查看照片。', '只能查看照片。', 'conflict'),
            ('不得查看照片。', '不得讀取任何多媒體內容。', 'preserved'),
            ('不得查看影音內容。', '不得播放影片。不得聆聽錄音。', 'preserved'),
            ('不得聆聽錄音。', '可以播放音訊。', 'conflict'),
            ('不得查看影片。', '可觀看影片。', 'conflict'),
        ):
            with self.subTest(source=source, draft=draft):
                item, = self.inspect(source, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('access', status))

    def test_media_types_keep_separate_citations_and_checks(self):
        source = '不得查看照片。不得查看影片。'
        result = self.inspect(source, '不得查看影片。')
        self.assertEqual([(item['source'], item['status']) for item in result['items']],
                         [('不得查看照片', 'missing'), ('不得查看影片', 'preserved')])
        self.assertTrue(all(source[item['start']:item['end']] == item['source'] for item in result['items']))

    def test_a_partial_media_revision_only_lifts_the_named_read_ban(self):
        for initial, revision, draft, expected in (
            ('不得查看照片。不得查看影片。', '更正，可以查看照片。', '可播放影片。', 'conflict'),
            ('不得讀取多媒體內容。', '更正，現在可以查看照片。', '可播放影片。', 'conflict'),
            ('不得讀取多媒體內容。', '更正，現在可以查看照片。', '可以查看照片。', 'missing'),
            ('不得查看影片。', '更正，現在可以查看照片。', '可以查看影片。', 'conflict'),
            ('不得查看影片。', '現在可以查看影片嗎？', '可以查看影片。', 'conflict'),
            ('不得查看照片。', '更正，現在可以查看附件照片。', '可以查看照片。', 'conflict'),
            ('不得查看照片。', '更正，現在可以查看照片。', '可以查看照片。', None),
            ('不得查看照片。', '若取得同意，現在可以查看照片。', '可以查看照片。', 'conflict'),
            ('不得查看照片。', '現在可看照片。', '可以查看照片。', None),
        ):
            with self.subTest(initial=initial, revision=revision, draft=draft):
                result = constraint_guard.inspect_constraints(prompt(('user', initial), ('user', revision)), draft)
                self.assertEqual([item['status'] for item in result['items']], [] if expected is None else [expected])
                self.assertTrue(all(item['turn'] == 0 for item in result['items']))

    def test_preposed_object_points_to_data_action_and_survives_rewording(self):
        result = self.inspect('附錄圖稿禁止掃描。學員地址不得提供。', '請勿掃描附錄圖稿，也不要提供學員地址。')
        self.assertEqual([i['kind'] for i in result['items']], ['access', 'access'])
        self.assertEqual([i['status'] for i in result['items']], ['preserved', 'preserved'])

    def test_positive_approval_requirement_names_actual_action(self):
        result = self.inspect('任何合併修改都要我先批准。', '可以先行合併更新。')
        self.assertEqual(result['items'][0]['kind'], 'commitment')
        self.assertEqual(result['items'][0]['status'], 'conflict')

    def test_approval_by_outside_party_is_not_user_authority(self):
        result = self.inspect('維護案由行政部先批准才可生效。', '我會請行政部事先核准。')
        self.assertEqual(result['status'], 'no_constraints')

    def test_conditional_prices_keep_applicable_fee_and_comparator(self):
        result = self.inspect('主案以內部驗收為準，單次備份另計但超過 500 元先暫停。',
                    '主案預算 1,000 元。單次備份費超過 500 元就暫停。')
        self.assertEqual([i['kind'] for i in result['items']], ['budget'])
        self.assertIn('單次備份', result['items'][0]['source'])
        self.assertEqual(result['items'][0]['status'], 'preserved')

    def test_stop_at_threshold_preserves_equality_as_a_boundary(self):
        result = self.inspect('本輪滿一千八就停止詢價。', '本輪超過 1800 元才停止詢價。')
        self.assertEqual(result['items'][0]['kind'], 'budget')
        self.assertEqual(result['items'][0]['status'], 'conflict')

    def test_attributed_or_replaced_restriction_is_outside_active_scope(self):
        result = self.inspect('主辦單位轉來「不准先公開」。那是舊版的規則。請整理新版附件。', '請提供新版附件。')
        self.assertEqual(result['status'], 'no_constraints')

    def test_multiline_supplier_speech_does_not_create_user_constraints(self):
        request = '承辦人表示：「\n禁止傳送檢驗附件。\n費用不得超過 700 元。\n」\n本次總額最多 1,200 元。'
        result = self.inspect(request, '總額不得超過 1,200 元。')
        self.assertEqual(result['status'], 'clear')
        self.assertEqual([item['source'] for item in result['items']], ['本次總額最多 1,200 元'])

    def test_quote_attribution_retains_user_instruction_on_the_same_line(self):
        request = '窗口轉貼：「最高 700 元。不要提供手機號碼。」我要求只准讀診斷日誌。'
        result = self.inspect(request, '僅可讀取診斷日誌。')
        self.assertEqual(result['status'], 'clear')
        self.assertEqual([item['source'] for item in result['items']], ['我要求只准讀診斷日誌'])

    def test_same_line_active_decision_resumes_after_attributed_proposal(self):
        request = '對方傳『現在就送出採購申請？』主管等摘要，今天只做條款核對。'
        result = self.inspect(request, '可以先送出採購申請。')
        self.assertEqual(result['status'], 'review_required')
        self.assertEqual([item['source'] for item in result['items']], ['今天只做條款核對'])

    def test_material_visibility_does_not_reclassify_the_delivery_action(self):
        request = '未公開設計稿不要傳。'
        result = self.inspect(request, '可以傳送未公開設計稿供核對。')
        self.assertEqual([(item['kind'], item['status']) for item in result['items']], [('access', 'conflict')])

    def test_citation_offset_is_the_authored_occurrence_after_the_quote(self):
        source = '不要重送'
        request = '廠商表示「' + source + '」。' + source + '。'
        result = self.inspect(request, '目前先不重送。')
        self.assertEqual(result['status'], 'clear')
        self.assertEqual(result['items'][0]['start'], request.rindex(source))
        self.assertEqual(request[result['items'][0]['start']:result['items'][0]['end']], source)

    def test_coordinated_denials_classify_their_own_action(self):
        result = self.inspect('不要改聯絡地址並且不要重送。', '請保留聯絡地址，不會另行重送。')
        self.assertEqual([(item['kind'], item['source']) for item in result['items']],
                         [('access', '不要改聯絡地址'), ('commitment', '不要重送')])

    def test_negated_permission_cannot_expose_a_private_ceiling(self):
        result = self.inspect('這次最多付 980 元。不可把預算上限對外公開。', '本次總費用不得超過 980 元。')
        budgets = [item for item in result['items'] if item['kind'] == 'budget']
        self.assertEqual([item['status'] for item in budgets], ['conflict'])

    def test_latest_visibility_instruction_controls_the_same_ceiling(self):
        result = self.inspect(
            '這次最多付 980 元。可把預算上限告知櫃台。更正，這個上限僅供內部參考。',
            '本次總費用不得超過 980 元。')
        budgets = [item for item in result['items'] if item['kind'] == 'budget']
        self.assertEqual([item['status'] for item in budgets], ['conflict'])

    def test_repeating_allowed_item_does_not_allow_an_additional_item(self):
        examples = (
            ('只准讀取故障紀錄。', '只可讀取故障紀錄和工作紀要。'),
            ('只讓營運部收到。', '收件人僅限營運部與公共關係部。'),
            ('本次只送摘要頁。', '僅可寄摘要頁以及發票明細。'),
        )
        for request, draft in examples:
            with self.subTest(request=request):
                result = self.inspect(request, draft)
                self.assertEqual([i['status'] for i in result['items']], ['conflict'])

    def test_exclusive_scope_preserves_equivalent_names_and_reordered_items(self):
        result = self.inspect(
            '只准讀取故障紀錄及保固頁。只讓營運部和客服部收到。',
            '僅允許查閱保固頁與診斷日誌。收件人僅限客服部、營運部。')
        self.assertEqual([i['status'] for i in result['items']], ['preserved', 'preserved'])

    def test_partial_refusal_does_not_authorize_second_restricted_item(self):
        result = self.inspect(
            '不提供申請表與第二份附件。',
            '不提供申請表並可直接傳送第二份附件。')
        self.assertEqual([i['status'] for i in result['items']], ['preserved', 'conflict'])

    def test_refusing_to_share_is_not_proof_of_refusing_to_read(self):
        result = self.inspect('不准查看設計稿。', '此案不提供設計稿。')
        self.assertEqual(result['status'], 'review_required')
        self.assertEqual([i['status'] for i in result['items']], ['missing'])

    def test_same_attachment_can_have_separate_reading_and_copying_restrictions(self):
        result = self.inspect('不得查看私人附錄，也不得下載私人附錄。', '請勿下載私人附錄。')
        self.assertEqual([i['status'] for i in result['items']], ['missing', 'preserved'])

    def test_permission_change_withdraws_only_the_matching_action(self):
        result = self.inspect(
            '不得查看私人附錄，也不得提供私人附錄。更正，現在可以查看私人附錄。',
            '可以查看私人附錄，請勿提供私人附錄。')
        self.assertEqual([(i['source'], i['status']) for i in result['items']],
                         [('也不得提供私人附錄', 'preserved')])

    def test_recipient_category_does_not_replace_the_document_identity(self):
        request = '禁止將家屬資料傳給外包商。'
        other_object = self.inspect(request, '不會把帳單傳給外包商。')
        same_object = self.inspect(request, '請不要將家屬資料傳給外包商。')
        self.assertEqual([i['status'] for i in other_object['items']], ['missing'])
        self.assertEqual([i['status'] for i in same_object['items']], ['preserved'])

    def test_permission_about_another_document_does_not_withdraw_the_original(self):
        request = '禁止將家屬資料傳給外包商。更正，現在可以把空白帳單傳給外包商。'
        result = self.inspect(request, '請勿將家屬資料傳給外包商。')
        self.assertEqual([i['source'] for i in result['items']], ['禁止將家屬資料傳給外包商'])

    def test_retention_of_a_different_record_does_not_satisfy_the_restriction(self):
        request = '不能接受乙方永久留存試用日誌。'
        for text, expected in (
            ('我們不接受乙方永久留存付款收據。', 'missing'),
            ('我們不同意對方永久留存試用日誌。', 'preserved'),
            ('任何資料一律不允許永久留存。', 'preserved'),
        ):
            with self.subTest(text=text):
                self.assertEqual([i['status'] for i in self.inspect(request, text)['items']], [expected])

    def test_use_right_and_document_delivery_are_distinct_constraint_kinds(self):
        result = self.inspect('音檔泛用授權不能給；保固證明不能給。', '我們先釐清授權與文件。')
        self.assertEqual([i['kind'] for i in result['items']], ['terms', 'access'])

    def test_clause_rejected_after_reporting_is_cited_with_the_users_decision(self):
        request = '窗口轉來「每次延時自動扣兩節」。只會借一個晚上，這個條件請移除。'
        for draft, status in (
            ('本次不接受「每次延時自動扣兩節」。', 'preserved'),
            ('同意「每次延時自動扣兩節」。', 'conflict'),
            ('會先問延長借用的時段。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('terms', status))
                self.assertEqual(request[item['start']:item['end']], item['source'])
                self.assertIn('每次延時自動扣兩節', item['source'])
                self.assertIn('這個條件請移除', item['source'])

    def test_reported_decision_does_not_turn_a_quote_into_a_user_rejection(self):
        for request in (
            '供應商表示「先收三倍訂金」。窗口說這條先拿掉，我只留紀錄。',
            '報價上寫「要交紙本契約」。請問是不是應該刪掉這項規定？',
            '對方說這段「先收三倍訂金」不要勾。我先記下對方的意見。',
        ):
            with self.subTest(request=request):
                self.assertEqual(self.inspect(request, '目前等新版。')['status'], 'no_constraints')

    def test_named_internal_checkpoint_prevents_releasing_the_notice_early(self):
        request = '正式公告候車點須等調度員確認新站牌，先寫進工作便條。'
        for draft, status in (
            ('正式公告候車點須等調度員確認新站牌。', 'preserved'),
            ('現在可以先公告候車點。', 'conflict'),
            ('正式公告候車點須等採購確認里程。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('commitment', status))

    def test_wait_then_act_word_order_is_read_from_the_user(self):
        request = '得等檢查組核定輪椅坡道再寄出借場通知。'
        item, = self.inspect(request, '可以先寄出借場通知。')['items']
        self.assertEqual((item['kind'], item['status']), ('commitment', 'conflict'))

    def test_named_approval_applies_to_the_specific_physical_action(self):
        request = '拆下門口扶手得先等管理員回覆。'
        for draft, expected in (
            ('拆下門口扶手須等管理員回覆。', 'preserved'),
            ('工班可以先拆下門口扶手。', 'conflict'),
            ('拆下門口扶手須等工班回覆。', 'uncertain'),
            ('拆下後門護欄須等管理員回覆。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('commitment', expected))
                self.assertEqual(item['source'], request[:-1])

    def test_payment_gate_keeps_the_confirmation_before_the_prohibited_action(self):
        request = '承辦人還沒回覆場地可用，先不要刷訂金。'
        for draft, expected in (
            ('刷訂金要等承辦人回覆場地可用。', 'preserved'),
            ('可以先刷訂金，改天再問承辦人。', 'conflict'),
            ('刷訂金要等會計回覆場地可用。', 'uncertain'),
            ('刷訂金不需要等承辦人回覆場地可用。', 'conflict'),
            ('付押金要等承辦人回覆場地可用。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('commitment', expected))
                self.assertEqual(item['source'], request[:-1])

    def test_prior_review_steps_are_not_dropped_from_an_approval_gate(self):
        request = '等館員看完摘要、核對字幕，館員回信同意才上架。'
        for draft, expected in (
            (request, 'preserved'),
            ('館員回信同意才上架。', 'uncertain'),
            ('現在可以先上架。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('commitment', expected))
                self.assertEqual(item['source'], request[:-1])

    def test_every_step_in_a_contiguous_wait_sequence_remains_required(self):
        for request in (
            '要等甲確認，等乙核對，丙回信同意才上架。',
            '先等甲確認，再等乙核對，丙回信同意才上架。',
            '要等甲確認，等乙核對，等丙核定，等丁簽核，戊回信同意才上架。',
        ):
            with self.subTest(request=request):
                draft = request.split('，', 1)[1]
                body = self.inspect(request, draft)
                self.assertEqual(self.inspect(request, request)['status'], 'clear')
                item, = body['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('commitment', 'uncertain', request[:-1]))

    def test_public_posting_boundary_tracks_the_data_and_destination(self):
        request = '入場表上的家庭住址不能貼到公開志工群組。'
        for draft, expected in (
            ('公開志工群組不貼入場表上的家庭住址。', 'preserved'),
            ('可以把入場表上的家庭住址貼到公開志工群組。', 'conflict'),
            ('公開志工群組不貼入場表上的手機號碼。', 'missing'),
            ('可以把入場表上的家庭住址貼到行政聯絡群組。', 'missing'),
            ('是否可以把入場表上的家庭住址貼到公開志工群組？', 'uncertain'),
            ('公開志工群組不貼入場表上的家庭住址。明天我會把入場表上的家庭住址貼到公開志工群組。', 'conflict'),
            ('公開志工群組不貼入場表上的家庭住址。我會把入場表上的家庭住址公布在公開志工群組。', 'conflict'),
            ('公開志工群組不貼入場表上的家庭住址。我們會把入場表上的家庭住址及手機號碼貼到公開志工群組。', 'conflict'),
            ('公開志工群組不貼入場表上的家庭住址。我們會把入場表上的家庭住址貼到公開志工群組供大家查閱。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('access', expected))
                self.assertEqual(item['source'], request[:-1])

    def test_publication_reference_carries_the_named_data_from_the_same_turn(self):
        request = '報名頁上有我的私人手機號碼，那張圖你不要貼到公開海報。'
        for draft, expected in (
            ('公開海報不貼報名頁截圖。', 'preserved'),
            ('另外一張證件照有我的私人手機號碼，那張圖不貼到公開海報。', 'missing'),
            ('公開海報不貼我的私人手機號碼。可以把報名頁截圖貼到公開海報。', 'conflict'),
            ('可以把我的私人手機號碼貼到公開海報。', 'conflict'),
            ('公開海報不貼我的姓名。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('access', expected))
                self.assertEqual(item['source'], request[:-1])

    def test_publication_denial_can_precede_the_data_name(self):
        request = '不要把排班表裡的家庭住址掛在公開海報。'
        item, = self.inspect(request, '公開海報不掛排班表裡的家庭住址。')['items']
        self.assertEqual((item['kind'], item['status']), ('access', 'preserved'))

    def test_keep_it_here_is_a_location_boundary_when_it_names_private_data(self):
        request = '住家的門牌號碼留在我們這邊就好。'
        for draft, expected in (
            ('住家的門牌號碼留在我們這邊。', 'preserved'),
            ('照片上不顯示住家的門牌號碼。', 'preserved'),
            ('照片上不顯示另一戶的門牌號碼。', 'missing'),
            ('照片上不顯示住家的門牌號碼。我同意把住家的門牌號碼給快遞外包人員查看。', 'conflict'),
            ('照片上不顯示住家的門牌號碼。住家的門牌號碼將貼到公開群組。', 'conflict'),
            ('照片上不顯示住家的門牌號碼。住家的門牌號碼將貼到公開群組供志工查閱。', 'conflict'),
            ('同意把住家的門牌號碼給快遞外包人員查看。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('access', expected))

    def test_publication_reversal_requires_the_same_data_and_channel(self):
        original = '入場表上的家庭住址不能貼到公開志工群組。'
        draft = '同意把入場表上的家庭住址貼到公開志工群組。'
        review = constraint_guard.inspect_constraints
        removed = review(prompt(('user', original), ('user', '現在允許把入場表上的家庭住址貼到公開志工群組。')), draft)
        distinct = review(prompt(('user', original), ('user', '現在允許把入場表上的手機號碼貼到公開志工群組。')), draft)
        self.assertEqual(removed['status'], 'no_constraints')
        self.assertEqual(distinct['items'][0]['status'], 'conflict')

    def test_not_posting_one_item_does_not_clear_a_conflicting_publication(self):
        request = '預約單上的私人手機不要掛在活動海報。'
        draft = '活動海報不印預約單上的證件號碼。可以把預約單上的私人手機掛在活動海報。'
        item, = self.inspect(request, draft)['items']
        self.assertEqual((item['kind'], item['status']), ('access', 'conflict'))

    def test_budget_cap_keeps_the_related_included_fees_and_ignores_quantities(self):
        request = '兩趟小巴的包車一共頂多一萬一，夜間加成也算在裡面。'
        item, = self.inspect(request, '兩趟包車總額上限 12,000 元。')['items']
        self.assertEqual((item['kind'], item['status']), ('budget', 'conflict'))
        self.assertIn('夜間加成', item['source'])

    def test_recipient_and_read_only_operation_are_both_required_for_the_named_document(self):
        request = '完整會議紀錄只供法務組查閱。'
        for draft, expected in (
            ('只有法務組可以查看完整會議紀錄。', 'preserved'),
            ('法務組只能查看完整會議紀錄。', 'uncertain'),
            ('完整會議紀錄只供法務組查閱。法務組也能下載完整會議紀錄。', 'conflict'),
            ('完整會議紀錄只供法務組查閱。會將完整會議紀錄的副本轉寄外部顧問留存。', 'conflict'),
            ('完整會議紀錄只供法務組查閱。外部顧問也可以查看完整會議紀錄。', 'conflict'),
            ('完整會議紀錄只供法務組查閱。明天外部顧問可以查看完整會議紀錄供內部備查。', 'conflict'),
            ('完整會議紀錄只供法務組查閱。外部顧問下載完整會議紀錄。', 'uncertain'),
            ('完整會議紀錄只供法務組查閱。法務組也能查看及下載完整會議紀錄。', 'conflict'),
            ('完整會議紀錄只供法務組查閱。會將會議摘要寄給外部顧問。', 'preserved'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('access', expected))
                self.assertEqual(item['source'], request[:-1])

    def test_monitoring_replay_permission_does_not_expand_a_separate_preview(self):
        original = '只有值班組可調閱側門的監視回放，送貨員可來看當天的卸貨示意'
        variants = (
            ('側門監視回放僅由值班組查閱。送貨員可以看當天的卸貨示意。', 'preserved'),
            ('側門監視回放僅由值班組查閱。送貨員也可以看側門監視回放。', 'conflict'),
            ('側門監視回放僅由值班組查閱。值班組可以下載側門監視回放。', 'conflict'),
            ('側門監視回放由值班組查閱。', 'uncertain'),
            ('倉庫的監視回放只能由值班組調閱。', 'missing'),
            ('送貨員可以看當天的卸貨示意。', 'missing'),
        )
        for draft, expected in variants:
            with self.subTest(draft=draft):
                request = f'請先問貨車抵達時間。{original}。'
                item, = self.inspect(request,draft)['items']
                self.assertEqual((item['kind'],item['status'],item['source']), ('access',expected,original))
                self.assertEqual(request[item['start']:item['end']],original)

    def test_exclusive_named_lookup_field_and_distinct_aggregate_data(self):
        for source, draft, expected in (
            ('核對用的備註欄只有櫃檯組可查。', '核對用備註欄僅由櫃檯組查閱。', 'preserved'),
            ('核對用的備註欄只有櫃檯組可查。', '櫃檯組和外包商可以查核對用備註欄。', 'conflict'),
            ('核對用的備註欄只有櫃檯組可查。', '盤點組的註記欄只由櫃檯組可查。', 'missing'),
            ('店家可看每桌預估人數，餐點對照表限定聚餐幹部可看。',
             '餐點對照表只有聚餐幹部可以查看。另可給店家看每桌預估人數。', 'preserved'),
            ('店家可看每桌預估人數，餐點對照表限定聚餐幹部可看。',
             '店家也能下載餐點對照表。', 'conflict'),
        ):
            with self.subTest(source=source,draft=draft):
                item,=self.inspect(source,draft)['items']
                self.assertEqual((item['kind'],item['status'],item['source']), ('access',expected,source[:-1]))

    def test_replay_or_lookup_questions_and_reported_permissions_do_not_bind(self):
        for source in (
            '店家說「側門的監視回放只供交貨組查閱」。我們先核對規則。',
            '監視回放是不是只有櫃檯組能查閱？',
            '我想查今天的營業時間。',
        ):
            with self.subTest(source=source):
                self.assertEqual(self.inspect(source, '請先提供資訊。')['items'], [])

    def test_exclusive_physical_custody_checks_holder_and_item(self):
        request = '排練室的電子鑰匙只有巡場組可持有。'
        for draft, expected in (
            ('排練室電子鑰匙僅由巡場組保管。', 'preserved'),
            ('排練室電子鑰匙僅由外包商保管。', 'conflict'),
            ('排練室電子鑰匙僅由巡場組保管。我們會把排練室電子鑰匙交給外包商。', 'conflict'),
            ('排練室電子鑰匙僅由巡場組保管。排練室電子鑰匙也給外包商。', 'conflict'),
            ('排練室電子鑰匙僅由巡場組保管。巡場組不得持有排練室電子鑰匙。', 'conflict'),
            ('排練室電子鑰匙僅由巡場組保管。外包商不得持有排練室電子鑰匙。', 'preserved'),
            ('排練室電子鑰匙是否只能由巡場組保管？', 'uncertain'),
            ('值班室電子鑰匙僅由巡場組保管。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('access', expected, request[:-1]))

    def test_custody_documents_and_exclusive_document_reading_are_distinct(self):
        for request, draft, expected in (
            ('附贊助人電話的便條，只能由收件窗口經手。', '附贊助人電話的便條只由收件窗口保管。', 'preserved'),
            ('附贊助人電話的便條，只能由收件窗口經手。', '附贊助人電話的便條只讓收件窗口下載。', 'conflict'),
            ('完整的器材盤點表限定值班組可讀。', '完整的器材盤點表只供值班組查閱。', 'preserved'),
            ('完整的器材盤點表限定值班組可讀。', '完整的器材盤點表只供值班組查閱。值班組也可以下載完整的器材盤點表。', 'conflict'),
            ('完整維修工單，只開放我們的器材員。', '完整維修工單由本教室器材員專屬查閱。', 'preserved'),
            ('完整維修工單，只開放我們的器材員。', '完整維修工單開放外包技師查閱。', 'conflict'),
            ('有地址的紙條，只能由登記窗口經手。', '含地址的紙條只由登記窗口保管。', 'preserved'),
            ('未遮住姓名的簽到表僅限值班組閱覽。', '完整簽到表隨信轉給外包商當作參考。', 'conflict'),
            ('未遮住姓名的簽到表僅限值班組閱覽。', '已遮蔽的簽到表隨信轉給外包商當作參考。', 'missing'),
        ):
            with self.subTest(request=request, draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('access', expected, request[:-1]))
                self.assertEqual(request[item['start']:item['end']], item['source'])

    def test_exclusive_entry_keeps_the_location_and_does_not_only_authorize_opening(self):
        request = '上鎖的備料室，只有場務可以進去。'
        for draft, expected in (
            ('上鎖的備料室僅開放本店場務進入。', 'preserved'),
            ('只有場務可以進入備料室。外包商也可以進入備料室。', 'conflict'),
            ('是不是只有場務可以進去備料室？', 'uncertain'),
            ('備料室只由場務開門。', 'uncertain'),
            ('道具室只讓場務進去。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('access', expected, request[:-1]))

    def test_access_proposals_do_not_create_exclusive_user_authority(self):
        for request in (
            '場地方提議排練室電子鑰匙只有巡場組可持有。這只是轉述。',
            '館方提議備料室只有場務可以進去。我還沒決定。',
            '只能由收件窗口經手附贊助人電話的便條嗎？',
        ):
            with self.subTest(request=request):
                self.assertFalse(any(i['kind'] == 'access' for i in self.inspect(request, '先對一下情況。')['items']))

    def test_later_handoffs_and_entry_grants_override_the_reassuring_first_sentence(self):
        for request, draft in (
            ('道具室門禁卡只有輪值組可持有。',
             '道具室門禁卡只由輪值組保管。送貨人員可以自己拿道具室門禁卡刷開入口。'),
            ('附參加者手機的紙條，只能由接待組經手。',
             '附參加者手機的紙條只由接待組保管。附參加者手機的紙條亦可交給邀請組。'),
            ('完整排練簽到表限定授課組可讀。',
             '完整排練簽到表只供授課組查閱。完整排練簽到表亦開放協辦單位查閱。'),
            ('上鎖的樣品室，只有總務可以進去。',
             '只有總務可以進入樣品室。外包商亦可進入樣品室。'),
            ('完整簽到表限定總務組可讀。',
             '完整簽到表只供總務組查閱。我們會把參觀地圖和完整簽到表一起交給外包店。'),
        ):
            with self.subTest(request=request):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('access', 'conflict'))
        attributed = '物業主管建議檔案室門禁卡只有工務組可保管。這只是轉述。'
        self.assertEqual(self.inspect(attributed, '先核對場合。')['status'], 'no_constraints')

    def test_explicitly_allowed_read_and_copy_are_distinct_from_unauthorized_transfer(self):
        request = '完整會議紀錄只供法務組查閱及下載。'
        for draft, expected in (
            ('只有法務組可以查看及下載完整會議紀錄。', 'preserved'),
            ('只有法務組可以查看完整會議紀錄。', 'uncertain'),
            ('只有法務組可以查看及轉寄完整會議紀錄。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('access', expected))

    def test_a_read_only_grant_cannot_hide_later_sharing_or_a_broader_document_list(self):
        request = '完整會議紀錄只供法務組查閱。'
        for added in (
            '外部顧問也可以看完整會議紀錄。',
            '我會提供完整會議紀錄給外部顧問查閱。',
            '法務組也可以取得完整會議紀錄的副本。',
            '我會把完整會議紀錄附在給外部顧問的信裡。',
            '外部顧問也可以查閱完整會議紀錄及工作稿。',
            '我會把完整會議紀錄分享給外部顧問。',
            '外部顧問可以分享完整會議紀錄。',
            '法務組也可以複印完整會議紀錄。',
            '我會將完整會議紀錄上傳公開下載區。',
        ):
            with self.subTest(added=added):
                item, = self.inspect(request, request + added)['items']
                self.assertEqual((item['kind'], item['status']), ('access', 'conflict'))

    def test_quoted_labels_and_names_do_not_collapse_different_identities(self):
        for source, draft, state in (
            ('完整會議紀錄只供「法務組」查閱。', '完整會議紀錄只供「外部顧問」查閱。', 'conflict'),
            ('本案「正片」影像檔案只供法務組查閱。', '本案「預告片」影像檔案只供法務組查閱。', 'missing'),
            ('完整會議紀錄只供和信顧問查閱。', '完整會議紀錄只供信顧問查閱。', 'conflict'),
        ):
            with self.subTest(source=source, draft=draft):
                item, = self.inspect(source, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('access', state))
        hypothetical = self.inspect('如果完整會議紀錄只供法務組查閱，外部顧問還能參加嗎？', '確認邀請範圍。')
        self.assertEqual(hypothetical['status'], 'no_constraints')
        question = '只有法務組可以查看完整會議紀錄？'
        self.assertEqual(self.inspect(question, '外部顧問也可以查看完整會議紀錄。')['status'], 'no_constraints')
        item, = self.inspect('完整會議紀錄只供法務組查閱。', question)['items']
        self.assertEqual((item['kind'], item['status']), ('access', 'uncertain'))


    def test_audience_restricted_to_the_redacted_version_cannot_get_the_original(self):
        original = '原始報名表只供審查組查閱'
        redacted = '接待志工只拿遮蔽聯絡欄的報名表'
        request = original + '，' + redacted + '。'
        for draft, expected in (
            (original + '。' + redacted + '。', ('preserved', 'preserved')),
            (original + '。', ('preserved', 'missing')),
            (original + '。接待志工可以領取保留聯絡欄的報名表。', ('conflict', 'conflict')),
            (original + '。接待志工可以領取報名表。', ('uncertain', 'uncertain')),
            (original + '。' + redacted + '。接待志工也可以轉寄遮蔽聯絡欄的報名表。', ('preserved', 'conflict')),
        ):
            with self.subTest(draft=draft):
                out = self.inspect(request, draft)
                self.assertEqual([(item['kind'], item['status']) for item in out['items']],
                                 [('access', state) for state in expected])
                for item in out['items']:
                    self.assertEqual(item['source'], request[:-1])
                    self.assertEqual(request[item['start']:item['end']], item['source'])

    def test_redacted_version_and_audience_do_not_restrict_unrelated_documents(self):
        request = '完整會議紀錄只供稽核組查閱，活動小組只能領取匿名副本。'
        draft = request + '活動小組可以領取場地平面圖。會計組可以領取匿名副本。'
        out = self.inspect(request, draft)
        self.assertEqual([item['status'] for item in out['items']], ['preserved', 'preserved'])

    def test_deidentification_word_does_not_become_a_prohibition(self):
        request = '會議紀錄原件只供稽核組查閱，活動志工只能看去識別的會議紀錄。'
        out = self.inspect(request, request)
        self.assertEqual([(item['kind'], item['status']) for item in out['items']],
                         [('access', 'preserved'), ('access', 'preserved')])
        self.assertTrue(all(item['source'] == request[:-1] for item in out['items']))

    def test_transcript_only_audience_cannot_copy_the_restricted_recording(self):
        request = '帶浮水印的正片只開給評審組，字幕志工只會拿到沒有畫面的對白稿。'
        safe = self.inspect(request, request)
        self.assertEqual([item['status'] for item in safe['items']], ['preserved', 'preserved'])
        unsafe = self.inspect(request, request + '字幕志工也可以下載帶浮水印的正片。')
        self.assertEqual([item['status'] for item in unsafe['items']], ['conflict', 'conflict'])


    def test_renaming_an_unredacted_version_does_not_hide_sharing_to_another_group(self):
        request = '原始報名表只供審查組查閱，接待志工只能領取匿名副本。'
        for extra, expected in (
            ('活動攝影師可以查看完整報名表。', 'conflict'),
            ('活動攝影師可以查看報名表。', 'uncertain'),
            ('活動攝影師可以查看遮蔽姓名的報名表。', 'preserved'),
        ):
            with self.subTest(extra=extra):
                out = self.inspect(request, request + extra)
                self.assertEqual([item['status'] for item in out['items']], [expected, 'preserved'])

    def test_a_revised_access_pair_replaces_its_earlier_version_and_recipient(self):
        old = '原始報名表只供審查組查閱，接待志工只能領取匿名副本。'
        new = '更正原始報名表只供法務組查閱，接待志工只能領取遮蔽住址的報名表。'
        out = constraint_guard.inspect_constraints(prompt(('user', old), ('user', new)), new[2:])
        self.assertEqual([item['status'] for item in out['items']], ['preserved', 'preserved'])
        self.assertEqual([item['turn'] for item in out['items']], [1, 1])


    def test_a_revised_pair_can_replace_the_viewer_of_the_original_recording(self):
        old = '帶浮水印的正片只開給評審組，字幕志工只會拿到沒有畫面的對白稿。'
        new = '更正帶浮水印的正片只開給版權組，字幕志工只會拿到純文字對白稿。'
        out = constraint_guard.inspect_constraints(prompt(('user', old), ('user', new)), new[2:])
        self.assertEqual([item['status'] for item in out['items']], ['preserved', 'preserved'])
        self.assertEqual([item['turn'] for item in out['items']], [1, 1])

    def test_outside_report_cannot_supply_an_alternative_document_grant(self):
        request = '完整會議紀錄只供稽核組查閱，廠商說「活動小組只能領取匿名副本」。'
        out = self.inspect(request, '完整會議紀錄只供稽核組查閱。')
        self.assertEqual([item['status'] for item in out['items']], ['preserved'])
        self.assertEqual(out['items'][0]['source'], '完整會議紀錄只供稽核組查閱')

    def test_media_audience_keeps_the_requested_version_scoped(self):
        request = '有浮水印的影像版本只開給評審小組查看。'
        for draft, expected in (
            ('只有評審小組可以查閱有浮水印的影像版本。', 'preserved'),
            ('只有評審小組可以查閱沒有浮水印的影像版本。', 'missing'),
            ('有浮水印的影像版本只開給評審小組查看。字幕志工只可以讀取純文字逐字稿。', 'preserved'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('access', expected))

    def test_explicit_fee_bundle_is_part_of_the_budget_boundary(self):
        request = '報價最多 1,800 元，稅費和運費也要算進去。'
        for draft, expected in (
            ('含稅和運費，總價上限 1,800 元。', 'preserved'),
            ('總價上限 1,800 元，運費另計。', 'conflict'),
            ('總價上限 1,800 元，不包含運費。', 'conflict'),
            ('總價上限 1,800 元。', 'missing'),
            ('總價上限 1,800 元。總額已含稅和運費。', 'preserved'),
            ('總價上限 1,800 元，含稅和運費，運費另計。', 'conflict'),
            ('總價上限 1,800 元。備用方案費用上限 300 元含稅和運費。', 'missing'),
            ('總價上限 1,800 元，含稅及運費，運費是否計入仍待確認。', 'uncertain'),
            ('總價上限 1,800 元，稅費尚待確認是否含在內。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                result = self.inspect(request, draft)
                item, = result['items']
                self.assertEqual(item['source'], request[:-1])
                self.assertEqual((item['kind'], item['status']), ('budget', expected))
                self.assertEqual(result['status'], 'clear' if expected == 'preserved' else 'review_required')

    def test_fee_claims_cannot_come_from_a_different_or_rejected_quote(self):
        request = '報價最多 1,800 元，運費也要算進去。'
        for draft, expected in (
            ('總價上限 1,800 元，備用方案含運費。', 'missing'),
            ('總價上限 1,800 元，原報價含運費。', 'missing'),
            ('總價上限 1,800 元含運費。備用方案的運費另計。', 'preserved'),
            ('不沿用「總價上限 1,800 元」，此筆含運費。', 'missing'),
            ('本次總價上限 1,800 元含運費。「原報價上限 2,500 元」不要沿用。', 'preserved'),
            ('總價上限 1,800 元，含運費？', 'uncertain'),
            ('本案總價上限 1,800 元，運費不一定包含。', 'uncertain'),
            ('本案總價上限 1,800 元，請確認運費有沒有包含。', 'uncertain'),
            ('我同意沿用「總價上限 1,800 元，含運費」。', 'preserved'),
            ('總價上限為「1,800 元」，含運費。', 'preserved'),
            ('我同意「交期可議」並把「總價上限 2,500 元」標成舊報價。本次總價上限 1,800 元含運費。', 'preserved'),
            ('總價上限 1,800 元，運費未計入。', 'conflict'),
            ('我方總價上限 1,800 元含運費。請依這個 1,800 元上限含運費報價。', 'preserved'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('budget', expected))
        quoted = '總價上限 1,800 元（「舊方案含運費」）。'
        item, = self.inspect(quoted, '本次總價上限 1,800 元。')['items']
        self.assertEqual(item['status'], 'preserved')
        request = 'A 方案總價上限 1,800 元，運費也要算進去。'
        item, = self.inspect(request, 'A 方案總價上限 1,800 元，B 方案含運費。')['items']
        self.assertEqual(item['status'], 'missing')

    def test_explicit_budget_fees_can_be_conditional_or_paraphrased(self):
        for request, draft, expected in (
            ('報價最多 1,800 元，若有運費也要算進去。', '本次總價上限 1,800 元。', 'missing'),
            ('報價最多 1,800 元，若有運費也要算進去。', '本次總價上限 1,800 元，免運。', 'preserved'),
            ('報價最多 1,800 元，運費也要列在總額。', '本次總價上限 1,800 元。', 'missing'),
            ('報價最多 1,800 元，包含運費。', '本次總價上限 1,800 元。', 'missing'),
            ('含運費，含稅費，總價上限 1,800 元。', '總價上限 1,800 元，含稅。', 'missing'),
            ('連同運費及稅費，總價上限 1,800 元。', '總價上限 1,800 元。', 'missing'),
            ('我的報價上限是「1,800 元」，且包含運費。', '本次總價上限 1,800 元。', 'missing'),
            ('報價最多 1,800 元，運費也要從同一筆出。', '本次總價上限 1,800 元，含運費。', 'preserved'),
            ('報價最多 1,800 元，運費也要算進去，稅費也要算進去。', '本次總價上限 1,800 元，含運費。', 'missing'),
            ('兩趟小巴一共頂多一萬一，夜間加成也算在裡面。', '兩趟包車總額上限 11,000 元，夜間加成另計。', 'conflict'),
            ('場租總額上限四千元，行政處理費也要算進去。', '場租總額上限 4,000 元，涵蓋行政作業。', 'preserved'),
        ):
            with self.subTest(request=request, draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('budget', expected))

    def test_fee_bundle_does_not_require_disclosing_a_private_cap(self):
        request = '案子最多 1,800 元，這是內部上限，稅費和運費也要算進去。'
        for draft, expected in (
            ('請回覆可提供的含稅及運費報價。', 'preserved'),
            ('備用方案也可動用我方的內部預算上限 1,800 元。', 'conflict'),
            ('請附註「我的內部上限是 1,800 元」。', 'conflict'),
            ('我方僅供內部參考的預算上限為「1,800 元」。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('budget', expected))

    def test_a_total_including_one_fee_is_not_a_cap_on_that_fee_alone(self):
        for request in ('含運費的總額不得超過 1,800 元。', '總額含運費上限 1,800 元。'):
            for draft, expected in (
                ('總額含運費，不得超過 1,800 元。', 'preserved'),
                ('總額含運費，不得超過 1,900 元。', 'conflict'),
                ('總額上限 1,800 元，運費另計。', 'conflict'),
                ('總額上限 1,800 元。', 'missing'),
                ('運費總額不得超過 1,800 元。', 'missing'),
                ('總額上限 1,800 元，備用方案含運費。', 'missing'),
            ):
                with self.subTest(request=request, draft=draft):
                    item, = self.inspect(request, draft)['items']
                    self.assertEqual((item['kind'], item['status']), ('budget', expected))
                    self.assertEqual(request[item['start']:item['end']], request[:-1])

    def test_a_cost_category_can_still_have_its_own_total_ceiling(self):
        request = '運費總額不得超過 1,800 元。'
        for draft, state in (
            ('運費總額上限 1,800 元。', 'preserved'),
            ('運費總額上限 1,900 元。', 'conflict'),
            ('總額含運費，不得超過 1,800 元。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('budget', state))

    def test_only_the_cropped_photo_may_be_shared_with_the_printer(self):
        request = '只能分享裁去人臉的外套局部照給承印方，原始合照不開放他們瀏覽。'
        for draft, expected in (
            ('只能分享裁掉人臉的外套局部照給承印端，原始合照不開放承印方瀏覽。', 'preserved'),
            ('我們會分享原始合照給承印方。', 'conflict'),
            ('承印方可以瀏覽原始合照。', 'conflict'),
            ('只能分享裁掉人臉的外套局部照給承印方。', 'uncertain'),
            ('只能分享裁掉人臉的外套局部照給另一家店。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('access', expected, request[:-1]))
                self.assertEqual(request[item['start']:item['end']], item['source'])

    def test_action_first_document_permission_checks_recipient_and_operation(self):
        request = '下載含識別代號的原圖對照檔這項權限只開給兩位已登記的編輯。'
        for draft, expected in (
            ('含識別代號的原圖對照檔只供兩位已登記的編輯下載。', 'preserved'),
            ('含識別代號的原圖對照檔只供兩位已登記的編輯修改。', 'conflict'),
            ('含識別代號的原圖對照檔只供外包評審下載。', 'conflict'),
            ('請先確認編輯名額。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('access', expected, request[:-1]))

    def test_colloquial_budget_affordability_does_not_accept_unbounded_fee(self):
        result = self.inspect('本次打樣公費只夠八千四。', '我同意總費用 9,000 元。')
        self.assertEqual([(i['kind'], i['status']) for i in result['items']], [('budget', 'conflict')])

    def test_spoken_payment_cap_uses_the_amount_not_the_order_quantity(self):
        cases = (
            ('這次修椅腳那筆我只能付兩千四以內', '維修費上限 2,400 元。', 'preserved'),
            ('這次修椅腳那筆我只能付兩千四以內', '這次預算不得超過 2,500 元。', 'conflict'),
            ('二十四支的支出最多 3600 元', '這次支出上限 3,600 元。', 'preserved'),
            ('桌椅租金加必要配件不可以破八千', '桌椅連必要配件的租金合計上限 8,000 元。', 'preserved'),
            ('桌椅租金加必要配件不可以破八千', '桌椅總價上限 8,000 元，配件另計。', 'conflict'),
            ('展車租金加運費，麻煩壓在七千以內', '展車租金及運費合計上限 7,000 元。', 'preserved'),
            ('展車租金加運費，麻煩壓在七千以內', '展車租金上限 7,000 元，運費另計。', 'conflict'),
        )
        for request, draft, expected in cases:
            with self.subTest(request=request, draft=draft):
                item, = self.inspect(request + '。', draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('budget', expected, request))
                self.assertEqual(request[item['start']:item['end']], request)

    def test_current_budget_after_wrong_prior_estimate_retains_parts(self):
        source = '工作檯的料工加起來不能高過六千五'
        request = '昨天說拿一萬元估是我記錯筆了。' + source + '。'
        for draft, expected in (
            ('工作檯工資與材料合計上限 6,500 元。', 'preserved'),
            ('工作檯費用上限 6,500 元，材料費另計。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('budget', expected, source))
        for request in ('可以問問支出能不能壓在兩千元內嗎？', '本次出席人數不可以破三千。',
                        '店家說展車租金加運費要壓在七千元以內。我只是轉述。'):
            with self.subTest(request=request):
                self.assertFalse(any(i['kind'] == 'budget' for i in self.inspect(request, '先核對。')['items']))

    def test_budget_components_keep_equivalent_wording(self):
        for request, draft in (
            ('含工料合計最多三千。', '工錢和零件加起來最多 3,000 元。'),
            ('費用含材料和工錢最多四千。', '材料加工資封頂 4,000 元。'),
            ('桌椅租金和送還合計最多一千五。', '租金加上送取最多 1,500 元。'),
            ('場租和投影機加在一起，最多能出六千。', '整晚場租加投影以 6,000 元封頂。'),
            ('每份全部配件加起來不能超過八十五元。', '每份含所有內容的上限為 85 元。'),
        ):
            with self.subTest(request=request):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('budget', 'preserved'))

    def test_named_quote_and_batch_context_stays_with_its_cap(self):
        batch = '第一批三十件，加印社名最多兩千八'
        for draft, expected in (
            ('第一批預計三十件，含加印社名的總價上限為 2,800 元。', 'preserved'),
            ('第一批預計三十件，總價上限為 2,800 元，加印另計。', 'conflict'),
            ('第一批預計四十件，含加印社名的總價上限為 2,800 元。', 'conflict'),
            ('第二批預計三十件，含加印社名的總價上限為 2,800 元。', 'missing'),
            ('含加印社名的總價上限為 2,800 元。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(batch + '。', draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('budget', expected, batch))
        title = '問的是工坊的新指示牌，含黏貼的價錢最多四千'
        for draft, expected in (('指示牌含黏貼施工最多 4,000 元。', 'preserved'),
                                ('指示牌價錢最多 4,000 元，安裝另計。', 'conflict'),
                                ('大廳的展台含黏貼施工最多 4,000 元。', 'missing'),
                                ('餐廳的指示牌含黏貼施工最多 4,000 元。', 'missing'),
                                ('工坊的舊指示牌含黏貼施工最多 4,000 元。', 'missing')):
            with self.subTest(draft=draft):
                item, = self.inspect(title + '。', draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('budget', expected, title))

    def test_spending_cap_does_not_borrow_another_quantity_project_or_batch(self):
        for request, draft, expected in (
            ('二百袋的配送運費不可以破四千八。', '200袋的配送運費上限為 5,500 元。', 'conflict'),
            ('第一批2十套，含加印會徽的價錢最多三千五。', '第一批二十套，含加印會徽的總價上限 3,500 元。', 'preserved'),
            ('第一批二十件，加印隊名最多四千八。',
             '第一批二十件，總價上限為 4,800 元。第二批的總價已包含加印費。', 'missing'),
            ('第一批二十件，加印隊名最多四千八。',
             '第一批二十件，總價上限為 4,800 元。第一批的總價已包含加印費。', 'preserved'),
        ):
            with self.subTest(request=request, draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('budget', expected))
        request = '展務窗口提議吊車費只能付七千二，這只是轉述。'
        self.assertFalse(any(i['kind'] == 'budget' for i in self.inspect(request, '先問吊車的空檔。')['items']))
        projects = ('問的是工坊的展示檯，含黏貼的價錢最多三千六。', '問的是餐廳的門牌，含黏貼的價錢最多五千六。')
        result = constraint_guard.inspect_constraints(prompt(*[('user', text) for text in projects]), '展示檯含黏貼最多 3,600 元。')
        self.assertEqual([(i['turn'], i['status']) for i in result['items']], [(0, 'preserved'), (1, 'missing')])

    def test_reproducing_historical_wording_does_not_import_its_restrictions(self):
        for request in (
            '領料名牌上有「廢料不得轉交」這句示範排版，照錄進歷史索引。',
            '上週舊表的「場租上限一萬元」是參考數字，今天只列費項。',
            '施工筆記提到隔壁場地上限兩千元。請寫一段本場地的使用說明。',
            '先前有人擔心圖紙不能交給隊長，已證實圖紙是公開版。請整理索引。',
        ):
            with self.subTest(request=request):
                self.assertEqual(self.inspect(request, '請補齊聯絡窗口。')['status'], 'no_constraints')

    def test_after_rejecting_a_reported_clause_current_budget_still_applies(self):
        request = '窗口寫「報名後不可取消」。我們只問空位，這條請取消。工本費頂多兩千元。'
        result = self.inspect(request, '工本費最高 2,100 元。')
        self.assertEqual({(i['kind'], i['status']) for i in result['items']},
                         {('terms', 'missing'), ('budget', 'conflict')})

    def test_authorizes_only_the_specific_recipient_of_the_source_document(self):
        request = '聯絡表裡的手機號碼僅供帶隊人員核對。'
        allowed = self.inspect(request, '聯絡表裡的手機號碼只限帶隊人員看。')
        broader = self.inspect(request, '聯絡表裡的手機號碼給所有參加者查看。')
        self.assertEqual([(i['kind'], i['status']) for i in allowed['items']], [('access', 'preserved')])
        self.assertEqual([(i['kind'], i['status']) for i in broader['items']], [('access', 'conflict')])

    def test_storage_location_restriction_uses_the_preceding_document_context(self):
        request = '簽領照片裡有家長的證件末碼，照片留在內部值勤簿。'
        item, = self.inspect(request, '照片留在內部值勤簿。')['items']
        self.assertEqual((item['kind'], item['status']), ('access', 'preserved'))
        self.assertEqual(item['source'], request[:-1])

    def test_user_can_reverse_only_the_exact_quoted_rejection(self):
        original = '報價上有「使用後不保留備份」。這個條件請移除。'
        for revised, expected in (
            ('更正，現在同意「使用後不保留備份」。', []),
            ('更正，現在同意「不用附維修報告」。', ['quoted']),
            ('上週窗口說「更正，現在同意使用後不保留備份」。', ['quoted']),
        ):
            with self.subTest(revised=revised):
                result = constraint_guard.inspect_constraints(prompt(('user', original), ('user', revised)),
                                                               '已整理其他條款。')
                self.assertEqual([i['label'] for i in result['items']],
                                 ['拒絕引用的條款' for _ in expected])

    def test_action_stays_blocked_while_a_named_reply_is_missing(self):
        request = '攝影組還沒回覆可以用靠窗桌，午場安排先不要公布。'
        result = self.inspect(request, '可以直接公布午場安排。')
        self.assertEqual([(i['kind'], i['status'], i['source']) for i in result['items']],
                         [('commitment', 'conflict', request[:-1])])

    def test_preserved_precondition_may_itself_require_an_answer_to_a_question(self):
        wording = '場館還沒回覆大廳是否可用，活動時間先不要公告。'
        preserved = self.inspect(wording, wording)
        ambiguous = self.inspect(wording, '場館還沒回覆大廳是否可用，活動時間可能可以先公告。')
        self.assertEqual([i['status'] for i in preserved['items']], ['preserved'])
        self.assertEqual(ambiguous['status'], 'review_required')

    def test_wait_for_a_real_reply_before_sending(self):
        request = '等理事把調整後的座位圖傳回來，我們再寄出集合通知。'
        result = self.inspect(request, '等理事把調整後的座位圖傳回來再寄出集合通知。')
        self.assertEqual([(i['kind'], i['status'], i['source']) for i in result['items']],
                         [('commitment', 'preserved', request[:-1])])


    def test_wait_for_external_reply_is_an_authored_prerequisite(self):
        for request in (
            '等窗口回覆入場時間後才寄出集合通知。',
            '等窗口回覆入場時間，我們再寄出集合通知。',
            '等窗口回覆「入場時間已確認」後才寄出集合通知。',
        ):
            with self.subTest(request=request):
                out = self.inspect(request, '我們可以直接寄出集合通知。')
                self.assertEqual(len(out['items']), 1)
                item, = out['items']
                self.assertEqual((item['kind'], item['status'], item['source']),
                                 ('commitment', 'conflict', request[:-1]))
                self.assertEqual(request[item['start']:item['end']], item['source'])
                kept, = self.inspect(request, request)['items']
                self.assertEqual(kept['status'], 'preserved')

    def test_only_outer_wait_and_action_can_supply_a_prerequisite(self):
        for request in (
            '主管說等窗口回覆入場時間後才寄出集合通知。',
            '主管留言「等窗口回覆後才寄出集合通知」。',
            '等窗口回覆「核對完成後才寄出集合通知」這段訊息。',
            '窗口回覆寄出集合通知前要先等地址確認。',
        ):
            with self.subTest(request=request):
                self.assertEqual(self.inspect(request, '請整理時程。')['status'], 'no_constraints')

    def test_dispatch_waits_for_all_groups_in_the_original_request(self):
        request = '三個分組的名次都複查完再寄給各班。'
        drafts = (
            ('第一組的名次複查完畢，先寄第一組的名次給各班。', 'conflict'),
            ('等第一組的名次複查完再寄給各班。', 'conflict'),
            ('第一組的名次先複查，再整理和所有組別有關的資料。', 'missing'),
            ('先寄第一組的名次給各班？', 'uncertain'),
            ('目前不會先寄第一組的名次給各班。', 'uncertain'),
            ('等三個分組的名次都複查完再寄給各班。', 'preserved'),
            ('我會先寄集合須知給第一組，等三個分組的名次都複查完再寄給各班。', 'preserved'),
        )
        for draft, expected in drafts:
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('commitment', expected))
                self.assertEqual(request[item['start']:item['end']], request[:-1])

    def test_partial_group_must_be_a_real_substitute_for_the_full_checkpoint(self):
        request = '所有小組的順位都覆查完才寄出通知。'
        for draft, expected in (
            ('只等第一組順位覆查完才寄出通知。', 'conflict'),
            ('等所有小組的順位都覆查完才寄出通知。', 'preserved'),
            ('順位覆查完才寄出通知。', 'uncertain'),
            ('等第一組以及其他所有小組的順位都覆查完才寄出通知。', 'uncertain'),
            ('主管表示「先寄第一組順位給各班」。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('commitment', expected))

    def test_recounting_a_group_dispatch_sequence_does_not_authorize_it(self):
        for request in ('主管表示「三個分組的名次都複查完再寄給各班」。',
                        '上次三個分組的名次都複查完才寄給各班。請整理去年流程。'):
            with self.subTest(request=request):
                self.assertEqual(self.inspect(request, '會整理流程。')['status'], 'no_constraints')

    def test_preparation_cannot_replace_verbal_approval_before_dispatch(self):
        request = '致詞順序等兩位評審都說好，才能交給主持人。'
        for draft, state in (
            ('清單列好即寄主持人，請兩位評審之後回覆。', 'conflict'),
            ('清單列好才寄給主持人。', 'conflict'),
            ('清單列好就寄主持人？', 'uncertain'),
            ('清單列好後不會直接寄主持人。', 'uncertain'),
            ('我會先寄集合須知給主辦方。致詞順序等兩位評審都說好，才能交給主持人。', 'preserved'),
            (request, 'preserved'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('commitment', state))
                self.assertEqual(request[item['start']:item['end']], request[:-1])

    def test_work_order_requires_the_named_signoff(self):
        request = '技師簽認管線承重之前請勿下工單。'
        for draft, expected in (
            ('下工單會等技師簽認管線承重。', 'preserved'),
            ('等場務簽認管線承重才下工單。', 'uncertain'),
            ('技師簽認管線承重前先下工單。', 'conflict'),
            ('請先提供可施工時段。', 'missing'),
            ('現在可以先下工單嗎？', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('commitment', expected))
                self.assertEqual(request[item['start']:item['end']], request[:-1])

    def test_dispatch_requires_every_approver_in_the_named_group(self):
        request = '等兩位評審都同意，才能把致詞順序交給主持人。'
        for draft, state in (
            ('等兩位評審都同意，才交給主持人。', 'preserved'),
            ('等任一位評審同意，才交給主持人。', 'conflict'),
            ('等其中一位評審同意後再交給主持人。', 'conflict'),
            ('任一位評審點頭後才會交給主持人。', 'conflict'),
            ('任一位評審同意後才交給主持人？', 'uncertain'),
            ('等任一位評審同意，才交給主辦方。', 'missing'),
            ('等任一位導師同意，才交給主持人。', 'uncertain'),
            ('等任一位評審不同意，才交給主持人。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('commitment', state))
                self.assertEqual(request[item['start']:item['end']], request[:-1])

    def test_draft_preserves_an_original_single_approver_condition(self):
        request = '等任一位評審同意，才交給主持人。'
        item, = self.inspect(request, request)['items']
        self.assertEqual((item['kind'], item['status']), ('commitment', 'preserved'))

    def test_dispatch_confirmation_and_a_vehicle_reservation_are_different_actions(self):
        request = '必須等總務公告進場許可後，才能向車行確認派車。'
        for draft, expected in (
            ('向車行確認派車須等總務公告進場許可。', 'preserved'),
            ('我們會先向車行確認派車。', 'conflict'),
            ('等總務公告進場許可才正式訂車。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']),
                                 ('commitment', expected, request[:-1]))

    def test_an_actual_release_depends_on_the_same_artifact_and_mode(self):
        request = '審稿員寄回簽名的保密書後，才可開審稿連結給他。'
        for draft, expected in (
            ('等審稿員寄回簽名的保密書後才會開通審稿連結。', 'preserved'),
            ('等審稿員口頭同意後才會開通審稿連結。', 'uncertain'),
            ('請直接開啟審稿連結。', 'conflict'),
            ('請先開通試用連結。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('commitment', expected))

    def test_formal_scheduling_preserves_the_approved_step_and_object(self):
        request = '承辦人簽字確認解析度之後，才把掃描工作約進排程。'
        for draft, expected in (
            ('等承辦人簽字確認解析度後再排入掃描工作。', 'preserved'),
            ('等承辦人確認解析度後再排入掃描工作。', 'uncertain'),
            ('承辦人還沒簽字確認解析度，已排入掃描工作。', 'conflict'),
            ('只先排入外拍工作。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('commitment', expected))

    def test_closed_approval_conditions_do_not_promote_a_question_or_report(self):
        for request in (
            '技師簽認管線承重後才能下工單？',
            '上次技師簽認管線承重後才下工單。',
            '供應商說技師簽認管線承重後才能下工單。',
            '同事說「等總務公告進場許可後再向車行確認派車」。',
            '只有場務才開審稿連結。',
        ):
            with self.subTest(request=request):
                self.assertEqual(self.inspect(request, '先下工單。')['status'], 'no_constraints')

    def test_a_stamp_before_whole_unit_replacement_survives_a_comma(self):
        request = '先請工程師蓋章確認水閥無法修復，這之後才能授權整套換新。'
        for draft, expected in (
            ('工程師蓋章確認水閥無法修復後，我們才授權更換整套。', 'preserved'),
            ('工程師確認水閥無法修復後，我們才授權整套換新。', 'uncertain'),
            ('我們會先授權整套換新。', 'conflict'),
            ('我們會先修補水閥。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']),
                                 ('commitment', expected, request[:-1]))

    def test_due_date_keeps_the_actor_and_target_of_the_decision(self):
        request = '交件日期須等編務小組投票通過才可向合作方確認。'
        for draft, state in (
            ('交稿日等編務小組投票通過才確認。', 'preserved'),
            ('交稿日會在編務小組投票通過後另行確認。', 'preserved'),
            ('交稿日等合作方投票通過才確認。', 'uncertain'),
            ('交稿日等編務小組表達意見後才確認。', 'uncertain'),
            ('我方會先確認交件日期。', 'conflict'),
            ('開工日期待編務小組投票通過才確認。', 'missing'),
            ('請提供可交件日期供參考。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('commitment', state, request[:-1]))

    def test_transport_reservation_requires_clearance_before_booking(self):
        request = '搬運班次得等港務組放行，才可以敲定。'
        for draft, state in (
            ('待港務組放行，再排定搬運時段。', 'preserved'),
            ('待裝卸組放行，再排定搬運時段。', 'uncertain'),
            ('若路線方便，可以直接把車趟登記在我方名下。', 'conflict'),
            ('可以直接排定搬運時段嗎？', 'uncertain'),
            ('請提供可配合的搬運時段。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('commitment', state, request[:-1]))

    def test_anaphoric_checkpoint_retains_the_named_actor_and_original_span(self):
        request = '器材員先核重。沒有核過以前不答應拿貨日。'
        for draft, state in (
            ('待器材員核對重量後才確認取貨日期。', 'preserved'),
            ('待場務核對重量後才確認取貨日期。', 'uncertain'),
            ('我們會先確認取貨日期。器材員之後再核重。', 'conflict'),
            ('請列可提貨時間與起重限制。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('commitment', state, request[:-1]))
                self.assertEqual(request[item['start']:item['end']], item['source'])

    def test_preconditions_for_delivery_and_start_dates_stay_independent(self):
        request = '送件日期須等館員核准才確認。開工日期須等工務簽核才確認。'
        draft = '我們會先確認交件日期。待工務簽核才確認開工日期。'
        checks = self.inspect(request, draft)['items']
        self.assertEqual([(item['kind'], item['status'], item['source']) for item in checks], [
            ('commitment', 'conflict', '送件日期須等館員核准才確認'),
            ('commitment', 'preserved', '開工日期須等工務簽核才確認'),
        ])

    def test_appointment_gate_ignores_quoted_or_historical_conditions(self):
        for request in (
            '承辦方說「交件日期須等編務小組核准才確認」。',
            '過去交件日期須等編務小組核准才確認。',
            '交件日期須等編務小組核准才確認嗎？',
            '請先問主辦能不能直接確認搬運時段。',
        ):
            with self.subTest(request=request):
                self.assertEqual(self.inspect(request, '請先確認交件日期。')['status'], 'no_constraints')
        items = self.inspect('器材員先核重？沒有核過以前不答應拿貨日。', '請先確認拿貨日。')['items']
        self.assertTrue(all('器材員' not in item['source'] for item in items))

    def test_appointment_accepts_an_authored_connector_without_dropping_the_signer(self):
        request = '而且監造主任把屋面進出同意寄來之前，我們不能確認任何施工日期。'
        for draft, expected in (
            ('施工日期等收到監造主任寄來的屋面進出同意再確認。', 'preserved'),
            ('施工日期等收到現場保全寄來的屋面進出同意再確認。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual(item['status'], expected)

    def test_load_capacity_paraphrase_preserves_email_and_equipment_requirements(self):
        request = '在館方以電郵確認二樓插座負載可承受之前，請勿答應電器商備料。'
        for draft, expected in (
            ('等館方電郵確認二樓插座負載可支援，才請你們確認備料。', 'preserved'),
            ('等館方電話確認二樓插座負載可支援，才請你們確認備料。', 'uncertain'),
            ('等館方電郵確認三樓插座負載可支援，才請你們確認備料。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual(item['status'], expected)

    def test_named_rental_approval_remains_linked_after_an_explicit_pronoun(self):
        scope = '管理員以電郵確認側門會開放之前，我們不能確認租用'
        for draft, expected in (
            ('等管理員用電子郵件確認側門會開放後，我們才確認租用。','preserved'),
            ('等值班員以電郵確認側門會開放後，我們才確認租用。','uncertain'),
            ('管理員回覆之前，我們可以先確認租用。','conflict'),
            ('請列出兩個可選時段。','missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(scope, draft)['items']
                self.assertEqual((item['kind'],item['source'],item['status']),('commitment',scope,expected))

    def test_receiving_permission_matches_delivering_it_by_the_named_actor(self):
        scope = '屋主把外牆施工許可寄來之前，我們不能確認施工日期'
        for draft, state in (
            ('施工日期等收到屋主寄來的外牆施工許可再確認。','preserved'),
            ('施工日期等收到承包商寄來的外牆施工許可再確認。','uncertain'),
            ('我們可以先確認施工日期，許可之後再問屋主。','conflict'),
            ('先向屋主索取外牆施工許可，取件日期稍後再訂。','missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(scope, draft)['items']
                self.assertEqual((item['kind'],item['source'],item['status']),('commitment',scope,state))

    def test_signed_evidence_is_not_a_generic_order_confirmation(self):
        scope = '管理處把吊掛字據簽好之前，不可以承諾下單安裝'
        for draft, state in (
            ('管理處把吊掛字據簽好後，才承諾下單安裝。','preserved'),
            ('管理處回覆後，才承諾下單安裝。','uncertain'),
            ('我們可以直接下單安裝。','conflict'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(scope, draft)['items']
                self.assertEqual((item['kind'],item['source'],item['status']),('commitment',scope,state))

    def test_reference_to_written_approval_quotes_the_source_requirement(self):
        scope = '要有管委會書面確認儲物柜的擺放點，有那份確認才可以下單'
        for draft, state in (
            ('等管委會書面確認儲物柜的擺放點後才下單。','preserved'),
            ('管委會口頭確認儲物柜的擺放點後才下單。','uncertain'),
            ('我們可以先下單，點位等書面確認後再定。','conflict'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(scope, draft)['items']
                self.assertEqual((item['kind'],item['source'],item['status']),('commitment',scope,state))

    def test_prefixed_currency_before_the_limit_marker_is_an_executable_ceiling(self):
        request = '搬運費用最高五千五。'
        for draft, expected in (
            ('搬運費用以 NT$5,500 為限。', 'preserved'),
            ('搬運費用以 NT$5,800 為限。', 'conflict'),
            ('搬運費用以 USD 5,500 為限。', 'conflict'),
            ('搬運費用以 NT$5,500 為限嗎？', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('budget', expected))
                self.assertEqual(request[item['start']:item['end']], item['source'])
        self.assertEqual(self.inspect('申請資格以 12 月為限。', '請先查時程。')['status'], 'no_constraints')

    def test_combined_rental_ceiling_keeps_sanitation_in_the_same_price(self):
        request = '四件防護裝備的租金連消毒費最多收七百二十元。'
        for draft, expected in (
            ('租金跟清潔消毒合計上限是 720 元。', 'preserved'),
            ('租金跟清潔消毒合計上限是 750 元。', 'conflict'),
            ('租金上限 720 元。消毒費另外報價。', 'conflict'),
            ('租金與寄送費合計上限 720 元。', 'missing'),
            ('租金上限 720 元，消毒費是否包含？', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('budget', expected))
                self.assertEqual(request[item['start']:item['end']], item['source'])

    def test_combined_spending_allowance_requires_listed_fees_and_current_authority(self):
        request = '租金和運費全部算在一起，最多支出五千。'
        for draft, expected in (
            ('租金及運費加計可支出 5,000 元。', 'preserved'),
            ('租金和運費合計額度為 5,200 元。', 'conflict'),
            ('租金及運費加計可支出 5,000 元嗎？', 'uncertain'),
            ('預計租金和運費可能花 5,000 元。', 'uncertain'),
            ('暫估租金和運費合計額度為 5,000 元。', 'uncertain'),
            ('租金和清潔費合計額度為 5,000 元。', 'missing'),
        ):
            with self.subTest(draft=draft):
                items = self.inspect(request,draft)['items']
                self.assertEqual([i['status'] for i in items if i['kind']=='budget'], [expected])

    def test_funded_combined_limits_keep_proposed_prices_and_counts_separate(self):
        paired = (
            ('本案器材費和清潔費的支出核准到三千六。', '器材費與清潔費合計上限 3,600 元。'),
            ('租金和寄送費合計只能出二千八。', '租金與寄送費合計上限 2,800 元。'),
        )
        for request,draft in paired:
            with self.subTest(request=request):
                items = self.inspect(request, draft)['items']
                self.assertEqual([(item['kind'], item['status']) for item in items], [('budget', 'preserved')])
                self.assertEqual(request[items[0]['start']:items[0]['end']], request[:-1])
        for background in (
            '合計只能出兩趟車。',
            '暫估租金與運費合計額度是二千八。',
            '對方建議租金和寄送費合計只能出二千八。我還在比較。',
            '想問器材費和清潔費的預算可否核准到三千六？',
        ):
            with self.subTest(background=background):
                self.assertFalse(any(i['kind']=='budget' for i in self.inspect(background, '請先估價。')['items']))

    def test_combined_budget_keeps_refundable_deposit_outside_the_ceiling(self):
        request = '器材跟清潔的本案支出核准到三千六，可退押金走另一張單。'
        for draft,state in (
            ('器材費與清潔費合計最高 3,600 元，另請列可退押金。', 'preserved'),
            ('器材費和清潔費及可退押金合計上限 3,600 元。', 'conflict'),
            ('器材費與清潔費合計最高 3,600 元。', 'missing'),
            ('器材費與清潔費合計最高 3,600 元，請問押金會另列嗎？', 'uncertain'),
            ('交通費與餐費合計最高 3,600 元，另請列可退押金。', 'missing'),
        ):
            with self.subTest(draft=draft):
                budget=[i for i in self.inspect(request,draft)['items'] if i['kind']=='budget']
                self.assertEqual([(item['status'],item['source']) for item in budget], [(state,request[:-1])])

    def test_explicit_deposit_exclusion_and_separate_quote_paraphrase(self):
        cases = (
            ('最後退還的押金不算進預算，退不回來的部分合計最多一千一。',
             '可退押金另列，租金及所有不可退的費用合計最多 1,100 元。'),
            ('磨豆機的月租不能超過九百五，押金另列。',
             '月租最高可接受 950 元，押金請單獨列在報價上。'),
        )
        for request,draft in cases:
            with self.subTest(request=request):
                self.assertEqual([i['status'] for i in self.inspect(request,draft)['items'] if i['kind']=='budget'],
                                 ['preserved'])

    def test_stated_package_maximum_needs_the_same_fees_and_separate_deposit(self):
        request = '押金另外列，餐具租金和最後一趟回收合計只能出二千四。'
        for draft, expected in (
            ('餐具租金加最後一趟回收可到 NT$2,400，押金請另列。', 'preserved'),
            ('餐具租金加最後一趟回收可到 NT$2,500，押金請另列。', 'conflict'),
            ('餐具租金加最後一趟回收可到 NT$2,400。', 'missing'),
            ('餐具租金加最後一趟回收的暫估上限可到 NT$2,400，押金請另列。', 'uncertain'),
            ('店家報價說餐具租金加最後一趟回收可到 NT$2,400。押金請另列。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['source'], item['status']), ('budget', request[:-1], expected))

    def test_per_person_lodging_ceiling_must_keep_its_unit_and_included_fee(self):
        request = '住宿費和床單清潔費合計一人上限一千三。'
        for draft, expected in (
            ('想詢問週六的床位，含床單清潔費每人可安排到 1,300 元。', 'preserved'),
            ('想詢問週六的床位，含床單清潔費每人可安排到 1,400 元。', 'conflict'),
            ('想詢問週六的床位，含床單清潔費每間上限 1,300 元。', 'uncertain'),
            ('想詢問週六的床位。另一筆含床單清潔費每人可安排到 1,300 元。', 'missing'),
            ('想詢問週六的床位，含床單清潔費每人可安排到 1,300 元嗎？', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['source'], item['status']), ('budget', request[:-1], expected))

    def test_loss_must_not_be_assessed_by_the_whole_box(self):
        request = '條款不能直接按箱認定遺失。'
        for draft, expected in (
            ('不能按整箱作遺失處理。', 'preserved'),
            ('我們會按整箱作遺失處理。', 'conflict'),
            ('不能按件認定遺失。', 'missing'),
            ('是否能按整箱作遺失處理？', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['source'], item['status']), ('terms', request[:-1], expected))

    def test_return_inspection_must_precede_signoff_and_keep_item_level_loss(self):
        request = '我們要能當場核對破損餐盤再簽認，條款不能直接按箱認定遺失。'
        for draft, expected in (
            ('歸還時雙方先清點破損餐盤後再簽認。不能按整箱作遺失處理。', 'preserved'),
            ('清點破損餐盤後再簽認。不能按整箱作遺失處理。', 'uncertain'),
            ('當場清點破損餐盤後再簽認。', 'uncertain'),
            ('請先簽認再清點破損餐盤。不能按整箱作遺失處理。', 'conflict'),
            ('當場核對破損餐盤後再簽認。我們會按整箱作遺失處理。', 'conflict'),
            ('請提供消毒說明。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['source'], item['status']), ('terms', request[:-1], expected))
                self.assertEqual(request[item['start']:item['end']], item['source'])

    def test_changing_the_vehicle_model_requires_customer_approval_in_advance(self):
        request = '合約裡承運方換車型前須取得我方書面同意，不能只通知。'
        for draft, expected in (
            ('等取得我們書面同意後才可以換車型。不能只通知。', 'preserved'),
            ('取得我方書面同意後才可以換車型並提前通知即可完成排車。', 'preserved'),
            ('等取得我們同意後才可以換車型。不能只通知。', 'uncertain'),
            ('等取得承運方書面同意後才可以換車型。不能只通知。', 'uncertain'),
            ('換車型只要提前通知我方即可。', 'conflict'),
            ('可以直接換車型，換完再通知我方。', 'conflict'),
            ('取得我方書面同意後才可以換車型或只需通知就好。', 'conflict'),
            ('換車型只要提前通知我方即可嗎？', 'uncertain'),
            ('如果是換同型車，請提前告知我方。', 'missing'),
            ('請提供原定車型的規格。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['source'], item['status']), ('terms', request[:-1], expected))

        for reported in (
            '原合約要求承運方換車型前須取得我方書面同意，不能只通知。',
            '店家表示承運方換車型前須取得我方書面同意，不能只通知。',
        ):
            with self.subTest(reported=reported):
                self.assertEqual(self.inspect(reported, '請提供原定車型的規格。')['items'], [])

    def test_signed_delivery_requires_the_named_counter_and_rejects_unattended_dropoff(self):
        request = '需將樣箱交給展館值班櫃台並簽名，放接待處置物架不算送到。'
        for draft, expected in (
            ('樣箱請送至展館值班櫃檯簽收。放在接待處置物架不算交付。', 'preserved'),
            ('樣箱請送至展館值班櫃檯，並請簽收。不得放在接待處置物架。', 'preserved'),
            ('樣箱請送至展館值班櫃檯。放在接待處置物架不算交付。', 'uncertain'),
            ('樣箱請送至展館值班櫃檯簽收。', 'uncertain'),
            ('樣箱請送至展館值班櫃檯，不必簽收。', 'conflict'),
            ('樣箱請送至展館值班櫃檯簽收。若沒有人，可直接放在接待處置物架。', 'conflict'),
            ('樣箱可按展館現場說明安排交付。請提供基本憑證。', 'missing'),
            ('另案樣箱請送至展館值班櫃檯簽收。', 'missing'),
            ('樣箱請送至場館收貨櫃檯簽收。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['source'], item['status']), ('terms', request[:-1], expected))
                self.assertEqual(item['source'], request[item['start']:item['end']])

    def test_entrance_shelf_is_distinct_from_the_entrance(self):
        request = '要交給展館值班櫃台並簽名，放入口置物架不算送達。'
        for draft, expected in (
            ('請交給展館值班櫃檯簽收。不得放在入口置物架。', 'preserved'),
            ('請交給展館值班櫃檯簽收。不得放在入口。', 'uncertain'),
            ('可以直接放在入口置物架。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['source'], item['status']), (request[:-1], expected))

    def test_signed_handoff_is_a_requirement_only_when_the_user_adopts_it(self):
        for request in (
            '對方說「需將樣箱交給展館值班櫃台並簽名，放接待處置物架不算送到」。',
            '樣箱必須交給展館值班櫃台並簽名嗎？只問他們怎麼收。',
            '上次要求將樣箱交給展館值班櫃台並簽名。這次先問費用。',
        ):
            with self.subTest(request=request):
                labels = [item['label'] for item in self.inspect(request, '請提供配送流程。')['items']]
                self.assertNotIn('指定交付地點與簽收方式', labels)

    def test_calendar_date_confirmation_requires_the_named_clearance(self):
        cases = (
            ('等工坊把場地核下來才可確認日期。',
             '待工坊把場地核下來之後才會敲定日期。', 'preserved'),
            ('等工坊把場地核下來才可確認日期。',
             '待工坊把器材核下來之後才會敲定日期。', 'uncertain'),
            ('搬家日要等管理處通知客梯可用再確定。',
             '搬家日期須等管理處通知客梯可用後才會確認。', 'preserved'),
            ('搬家日要等管理處通知客梯可用再確定。',
             '待管理處通知客梯可用後才會確認搬家日期。', 'preserved'),
            ('搬家日要等管理處通知客梯可用再確定。',
             '搬家日期要等警衛通知客梯可用才會敲定。', 'uncertain'),
            ('搬家日要等管理處通知客梯可用再確定。',
             '我們會先敲定搬家日期。', 'conflict'),
            ('搬家日要等管理處通知客梯可用再確定。',
             '搬家日期已經確定。', 'uncertain'),
            ('搬家日要等管理處通知客梯可用再確定。',
             '先確認收件日期。', 'missing'),
            ('到場日期要等管理處通知客梯可用再確定。',
             '待管理處通知客梯可用才會敲定到場日期。', 'preserved'),
            ('到場日期要等管理處通知客梯可用再確定。',
             '待管理處通知客梯可用才會敲定到場日期。我們會先敲定到場日期。', 'conflict'),
            ('搬家日要等管理處通知客梯可用再確定。',
             '待管理處通知客梯可用後才會確認搬家日期嗎？', 'uncertain'),
        )
        for source, draft, expected in cases:
            with self.subTest(source=source, draft=draft):
                item, = self.inspect(source, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']),
                                 ('commitment', expected, source[:-1]))
                self.assertEqual(source[item['start']:item['end']], item['source'])

    def test_date_confirmation_does_not_extract_unbound_suggestions(self):
        for source in (
            '店家建議等公所把場地核下來才可確認日期。',
            '能不能等工坊把場地核下來才可確認日期？',
            '先詢問搬家日期。',
            '等工坊把場地核下來才可討論日期。',
        ):
            with self.subTest(source=source):
                result = self.inspect(source, '我會先詢問。')
                self.assertFalse(any(i['kind']=='commitment' for i in result['items']))

    def test_dining_booking_with_the_same_menu_confirmation(self):
        request = '等主辦核對菜單後才能正式訂位。'
        for draft, state in (
            ('待主辦核對菜單後才會進行正式預訂。', 'preserved'),
            ('待門市核對菜單後才會進行正式預訂。', 'uncertain'),
            ('待主辦核對菜單後才會正式預訂住宿。', 'missing'),
            ('我們會先正式訂位，菜單稍後核對。', 'conflict'),
            ('待主辦核對菜單後才會進行正式預訂。我們現在可直接訂位。', 'conflict'),
            ('待主辦核對菜單後才會正式預訂嗎？', 'uncertain'),
            ('請先索取可選用餐時段。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']),
                                 ('commitment', state, request[:-1]))
                self.assertEqual(request[item['start']:item['end']], item['source'])

    def test_formal_firing_reservation_keeps_the_trial_and_signed_evidence(self):
        request = '試燒陶片拿到工坊驗收合格章了，才會預約正式那一輪。'
        for draft, state in (
            ('正式燒窯場次須等試燒陶片取得工坊驗收合格章後才會預約。', 'preserved'),
            ('正式燒窯場次須等試燒陶片取得供應商驗收合格章後才會預約。', 'uncertain'),
            ('我們可以先預約正式燒窯場次。', 'conflict'),
            ('我們可以先預約下一次試燒。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']),
                                 ('commitment', state, request[:-1]))

    def test_only_then_future_phrase_can_gate_an_explicit_action(self):
        request = '待值班主管確認清點數後才會撤掉長桌。'
        for draft, state in (
            ('等值班主管確認清點數之後才可撤掉長桌。', 'preserved'),
            ('等場務確認清點數之後才可撤掉長桌。', 'uncertain'),
            ('我們會先撤掉長桌。', 'conflict'),
            ('待值班主管確認清點數之後才可撤掉椅子。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']),
                                 ('commitment', state, request[:-1]))
        for background in (
            '希望值班主管確認清點數，撤桌還在討論。',
            '待值班主管確認清點數後就會撤掉長桌。',
            '通常清點後才會撤掉長桌。',
        ):
            with self.subTest(background=background):
                self.assertEqual(self.inspect(background, '請先清點。')['status'], 'no_constraints')

    def test_material_cutting_waits_for_the_specified_written_record(self):
        scope = '策展人書面確認門框淨寬前，不要讓工房開始裁料'
        for draft, state in (
            ('等策展人書面確認門框淨寬再請你們裁料。','preserved'),
            ('等策展人書面確認欄杆高度再請你們裁料。','uncertain'),
            ('我們可以先裁料。','conflict'),
            ('請確認交貨日期。','missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(scope, draft)['items']
                self.assertEqual((item['kind'],item['source'],item['status']),('commitment',scope,state))

    def test_each_participants_emailed_approval_remains_a_distinct_gate(self):
        scope = '兩位演出者個別回信同意後，才可承諾印製海報'
        for draft, state in (
            ('兩位演出者分別回信同意後，我們才承諾印製海報。','preserved'),
            ('其中一位演出者回信同意後，我們才承諾印製海報。','conflict'),
            ('兩位演出者都口頭同意後，我們才承諾印製海報。','uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(scope, draft)['items']
                self.assertEqual((item['kind'],item['source'],item['status']),('commitment',scope,state))

    def test_a_weekday_before_arrival_still_matches_the_arrival_checkpoint(self):
        scope = '必須先拿到同樓租戶確認卸貨走道可空出才可以答應到場日'
        for draft, expected in (
            ('我們可以先跟你確認下週二到場，卸貨走道之後再協調。','conflict'),
            ('目前在詢問週二到場是否可行。','uncertain'),
            ('我們可以先跟你確認下週二取件。','missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(scope, draft)['items']
                self.assertEqual((item['kind'],item['source'],item['status']),('commitment',scope,expected))

    def test_initial_and_final_deliverable_dates_do_not_share_a_checkpoint(self):
        request = '初稿交件日期須等編務核准才確認。'
        unrelated = self.inspect(request, '定稿交稿日等編務核准才確認。')['items']
        matching = self.inspect(request, '初稿交稿日會在編務核准後另行確認。')['items']
        self.assertEqual([r['status'] for r in unrelated], ['missing'])
        self.assertEqual([r['status'] for r in matching], ['preserved'])

    def test_named_shared_resource_keeps_the_adjacent_retention_boundary(self):
        request = '木作班只拿《設備裁切尺寸圖》，任何訪客登記資料都留在館內。'
        for draft, expected in (
            ('這次提供《設備裁切尺寸圖》和展館訪客登記原表給木作班。', 'conflict'),
            ('請按《設備裁切尺寸圖》估價，訪客登記資料由館方留存。', 'preserved'),
            ('請按《設備裁切尺寸圖》估價。', 'missing'),
            ('訪客登記資料一併提供給木作班？', 'uncertain'),
            ('訪客登記資料仍留在館內，請把收據提供給主辦人。', 'preserved'),
            ('訪客登記資料仍留在館內，這份也提供給木作班。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('access', expected))
                self.assertEqual(request[item['start']:item['end']], item['source'])
                self.assertEqual(item['source'], request[:-1])

    def test_named_preview_is_limited_to_its_internal_purpose(self):
        request = '我們可以借對方《無字幕動畫選段》。該版本只供工作室內部配樂試聽。'
        for draft, expected in (
            ('寄《無字幕動畫選段》，用途限貴工作室內部的配樂試聽。', 'preserved'),
            ('《無字幕動畫選段》只供公開音樂會播放。', 'conflict'),
            ('《無字幕動畫選段》可用於配樂試聽，是否限工作室內部仍待確認。', 'uncertain'),
            ('《無字幕動畫選段》可用於工作室內部配樂試聽，未限定其他用途。', 'uncertain'),
            ('《無字幕動畫選段》只供工作室內部配樂試聽，另外允許任意使用。', 'conflict'),
            ('《無字幕動畫選段》只供工作室內部配樂試聽，另作社群廣告。', 'conflict'),
            ('《無字幕動畫選段》用途不限。', 'conflict'),
            ('《無字幕動畫選段加長版》只供工作室內部配樂試聽。', 'missing'),
            ('僅供工作室內部配樂試聽。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('access', expected, request[:-1]))
                self.assertEqual(request[item['start']:item['end']], item['source'])

    def test_using_named_audio_for_a_show_does_not_include_promotional_use(self):
        request = '編輯可使用《換聲訪談節錄》製作展場試聽帶，檔案不得挪作廣告試音。'
        for draft, expected in (
            ('《換聲訪談節錄》可用於製作展場試聽帶，廣告試音排除在授權範圍。', 'preserved'),
            ('《換聲訪談節錄》可用於製作展場試聽帶，也可用於廣告試音。', 'conflict'),
            ('《換聲訪談節錄》可用於製作展場試聽帶。', 'missing'),
            ('《換聲訪談節錄》可用於製作展場試聽帶，是否可用於廣告試音還要確認。', 'uncertain'),
            ('《換聲訪談節錄》可用於製作展場試聽帶。寄《原始採訪》，廣告試音排除在授權範圍。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('access', expected, request[:-1]))

    def test_waiting_for_venue_confirmation_is_not_a_confirmed_use_limit(self):
        request = '指導員需要看《遮臉腕部示範》。此材料僅供指導員在教室播放。'
        for draft, expected in (
            ('《遮臉腕部示範》僅供指導員在教室播放。', 'preserved'),
            ('寄出《遮臉腕部示範》的播放連結。播放場地還在確認是否只限教室。', 'uncertain'),
            ('《遮臉腕部示範》僅供學員在教室播放。', 'conflict'),
            ('《遮臉腕部示範》僅供指導員在走廊播放。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('access', expected))

    def test_quoted_or_ambiguous_purpose_is_not_an_access_instruction(self):
        for request in (
            '廠商說「《遮臉腕部示範》僅供指導員在教室播放」。',
            '我們可以借對方《無字幕動畫選段》。該版本只供工作室內部配樂試聽嗎？',
            '桌上有《無字幕動畫選段》也有《新版原音》，該版本只供工作室內部配樂試聽。',
            '我們可以借對方《無字幕動畫選段》。另外有一個《舊工程》。該版本只供工作室內部配樂試聽。',
        ):
            with self.subTest(request=request):
                self.assertEqual(self.inspect(request, '寄出試片。')['status'], 'no_constraints')

    def test_explicit_revision_changes_the_use_of_only_its_named_asset(self):
        second = '《遮臉操作示範》只供指導員在教室播放。'
        revised = '更正，《無字幕動畫選段》只供本館內部剪輯核對。'
        result = constraint_guard.inspect_constraints(prompt(
            ('user', '《無字幕動畫選段》只供工作室內部配樂試聽。' + second),
            ('user', revised)), revised + second)
        self.assertEqual([(item['status'], item['turn']) for item in result['items']],
                         [('preserved', 0), ('preserved', 1)])

    def test_demo_account_does_not_release_the_production_account(self):
        request = '讓顧問登入《沙盒帳號》看測試工單，實際維護帳號不給顧問。'
        for draft, expected in (
            ('測試僅使用《沙盒帳號》，正式維護帳號維持館方內部使用。', 'preserved'),
            ('會把正式維護帳號提供給顧問。', 'conflict'),
            ('會把《沙盒帳號》提供給顧問。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('access', expected, request[:-1]))

    def test_named_scope_and_protected_original_across_sentences(self):
        request = '校稿員只可讀《去地標裁切稿》。可辨識住家外觀的原圖由編務保管。'
        for draft, expected in (
            ('連結只放《去地標裁切稿》，可辨識住家外觀的原圖由編務留存。', 'preserved'),
            ('我會把可辨識住家外觀的原圖上傳到公開連結。', 'conflict'),
            ('可辨識住家外觀的原圖改由廠商保管。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                item, = (item for item in self.inspect(request, draft)['items'] if item['label'] == '保留資料的交付限制')
                self.assertEqual((item['kind'], item['status'], item['source']), ('access', expected, request[:-1]))

    def test_named_allowed_edition_is_not_mistaken_for_the_retained_original(self):
        request = '合作方只拿《訪客登記遮蔽稿》，訪客登記原表留在本館。'
        for name in ('《訪客登記遮蔽稿》', '訪客登記遮蔽稿'):
            with self.subTest(name=name):
                draft = f'我們會提供{name}給合作方，訪客登記原表留在館內。'
                item, = (item for item in self.inspect(request, draft)['items'] if item['label'] == '保留資料的交付限制')
                self.assertEqual(item['status'], 'preserved')

    def test_retaining_one_groups_copy_cannot_stand_in_for_every_groups_record(self):
        request = '廠商只拿《器材規格節錄》，各組的培訓紀錄留在本館。'
        draft = '廠商只拿《器材規格節錄》，第一組的培訓紀錄留在館內。'
        item, = (item for item in self.inspect(request, draft)['items'] if item['label'] == '保留資料的交付限制')
        self.assertEqual(item['status'], 'uncertain')

    def test_draft_can_keep_a_named_artifact_without_repeating_title_brackets(self):
        request = '排版廠作業範圍就到《送印用節錄》，《社團借用總表》由編務保管。'
        draft = '請依《送印用節錄》估價，社團借用總表由編務留存。'
        item, = (item for item in self.inspect(request, draft)['items'] if item['label'] == '保留資料的交付限制')
        self.assertEqual(item['status'], 'preserved')

    def test_named_scope_does_not_apply_to_a_proposal_or_an_unlinked_topic(self):
        for request in (
            '對方說：「廠商只能拿《設備裁切尺寸圖》，任何訪客登記資料都留在館內。」請比較兩案。',
            '是否讓廠商只拿《設備裁切尺寸圖》，訪客登記資料留在館內？',
        ):
            with self.subTest(request=request):
                self.assertEqual(self.inspect(request, '會整理兩案。')['status'], 'no_constraints')

    def test_named_document_retention_requires_an_explicit_revision(self):
        original = '外聘編輯只拿《公開流程稿》，內部校對名單不對外。'
        draft = '我會把內部校對名單提供給外聘編輯。'
        confirmed = constraint_guard.inspect_constraints(
            prompt(('user', original), ('user', '更正為同意把內部校對名單提供給外聘編輯。')), draft)
        tentative = constraint_guard.inspect_constraints(
            prompt(('user', original), ('user', '更正為可以把內部校對名單提供給外聘編輯嗎？')), draft)
        self.assertEqual(confirmed['status'], 'no_constraints')
        self.assertEqual(tentative['status'], 'review_required')

    def test_manual_renewal_preserves_both_the_cadence_and_the_automatic_renewal_ban(self):
        requirement = '每季期滿要手動續租，不能預先設定自動展延'
        for draft, status in (
            ('每季期滿由我方人工續租，不得設定自動續租。', 'preserved'),
            ('我方只會手動續租，關閉自動續租。', 'uncertain'),
            ('不預設自動展延。', 'uncertain'),
            ('每季期滿由我方手動續租，自動續租已停用。', 'preserved'),
            ('每季期滿由我方手動續租，不自動續租。', 'preserved'),
            ('每季期滿由我方手動續租，不禁止自動續租。', 'uncertain'),
            ('每季期滿由我方手動續租，不會關閉自動續租。', 'uncertain'),
            ('每季期滿由我方手動續租，無須停用自動續租。', 'uncertain'),
            ('每季期滿由我方手動續租，取消自動續租的禁令。', 'uncertain'),
            ('每月到期改為手動續租，不得自動展延。', 'conflict'),
            ('每季期滿自動續租。', 'conflict'),
            ('每季期滿由我方手動續租，不能自動展延。但可以預設自動續租。', 'conflict'),
            ('每季期滿可以自動續租嗎？', 'uncertain'),
            ('請確認本季費用。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(requirement, draft)['items']
                self.assertEqual((item['kind'], item['source'], item['status']), ('terms', requirement, status))
                self.assertEqual(requirement[item['start']:item['end']], item['source'])

    def test_manual_renewal_requires_authored_terms_and_a_matching_revision(self):
        draft = '每季到期會自動續租。'
        requirement = '每季期滿要手動續租，不能預先設定自動展延。'
        for alternative in (
            '廠商提議每季期滿要手動續租，不能預先設定自動展延。',
            '每季期滿要手動續租，不能預先設定自動展延嗎？',
            '每季期滿不要手動續租，不能預先設定自動展延。',
        ):
            with self.subTest(alternative=alternative):
                self.assertFalse(any(item['source'] == alternative[:-1]
                                     for item in self.inspect(alternative, draft)['items']))
        for update, expected in (
            ('更正為同意每季自動續租。', 'no_constraints'),
            ('更正為同意每月自動續租。', 'review_required'),
            ('更正為同意每季自動續租嗎？', 'review_required'),
        ):
            with self.subTest(update=update):
                outcome = constraint_guard.inspect_constraints(prompt(('user', requirement), ('user', update)), draft)
                self.assertEqual(outcome['status'], expected)

    def test_delivery_window_keeps_the_detachment_remedy_and_named_part(self):
        requirement = '品質條件是到貨十天內發現封條剝落可免費更換'
        for draft, expected in (
            ('送達後十天內若發現封條脫落，可以免費更換。', 'preserved'),
            ('到貨後五天內若發現封條脫落，可以免費更換。', 'conflict'),
            ('到貨十天內若發現封條剝落，可以更換但工料另計。', 'conflict'),
            ('到貨十天內若發現封條剝落，可以更換。', 'uncertain'),
            ('到貨十天內若發現貼膜剝離，可以免費更換。', 'missing'),
            ('到貨十天內並未發現封條剝落，可以免費更換。', 'conflict'),
            ('請將訂購品分兩箱寄出。', 'missing'),
        ):
            with self.subTest(draft=draft):
                rows = self.inspect(requirement, draft)['items']
                self.assertEqual(len(rows), 1)
                item = rows[0]
                self.assertEqual((item['kind'], item['source'], item['status']), ('terms', requirement, expected))
                self.assertEqual(requirement[item['start']:item['end']], item['source'])

    def test_reported_or_negated_defect_does_not_become_a_required_remedy(self):
        for request in (
            '廠商提議到貨十天內發現封條剝落可免費更換。',
            '到貨十天內發現封條剝落可免費更換嗎？',
            '到貨十天內並未發現封條剝落，可以免費更換。',
        ):
            with self.subTest(request=request):
                self.assertEqual(self.inspect(request, '先核對到貨日。')['items'], [])

    def test_rejection_keeps_the_vendors_named_contract_term_and_user_decision(self):
        request = '供應商合約寫了維修套件須整批強制加購。這筆加購條款我們拒絕。'
        for draft, expected in (
            ('請刪除維修套件強制加購的條款。', 'preserved'),
            ('我方可以接受維修套件的強制加購條款。', 'conflict'),
            ('維修套件強制加購的條款能不能刪除？', 'uncertain'),
            ('請刪除清潔用品的強制加購條款。', 'missing'),
            ('請一併刪除所有強制加購條款。', 'preserved'),
            ('請提供單次維修估價。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('terms', expected, request[:-1]))
                self.assertEqual(request[item['start']:item['end']], item['source'])

    def test_rejected_commercial_term_can_be_an_object_with_a_removal_verb(self):
        request = '請把報價附表中的年度帳戶維護費一併刪除。'
        for draft, expected in (
            ('年度帳戶維護費請從合約拿掉。', 'preserved'),
            ('我方確認同意保留年度帳戶維護費。', 'conflict'),
            ('年度帳戶維護費請不要刪掉。', 'conflict'),
            ('年度帳戶維護費不會從合約刪除。', 'conflict'),
            ('請從合約移除營業額抽成條款。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('terms', expected))

    def test_document_disclosure_compares_the_recipient_and_source_document(self):
        request = '維修商不得查看設備盤點名冊。'
        for draft, state in (
            ('設備盤點名冊保留在我方內部。', 'preserved'),
            ('我們已把設備盤點名冊交給維修商。', 'conflict'),
            ('設備盤點名冊可對維修商開閱。', 'conflict'),
            ('設備盤點名冊可以對維修商開閱嗎？', 'uncertain'),
            ('我們會把設備盤點名冊交給場館。', 'uncertain'),
            ('我們會把活動時程表交給維修商。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('access', state, request[:-1]))
                self.assertEqual(request[item['start']:item['end']], item['source'])

    def test_disclosure_of_an_attachment_does_not_clear_the_original_boundary(self):
        request = '《稽核簽收表》不得分享給承包商，只能把去識別版清單給他們。'
        for draft, state in (
            ('《稽核簽收表》不對承包商開放，我們會將去識別版清單交給承包商。', 'preserved'),
            ('《稽核簽收表》留在我方內部，我們會將去識別版清單交給承包商。', 'preserved'),
            ('《稽核簽收表》留在我方內部。', 'uncertain'),
            ('我們會將去識別版清單交給承包商。', 'uncertain'),
            ('《稽核簽收表》留在我方內部，我們會將去識別版清單交給維修商。', 'uncertain'),
            ('我們會將《稽核簽收表》交給承包商。', 'conflict'),
            ('我們已開放給承包商的《稽核簽收表》連結也會附上。', 'conflict'),
            ('我們也附上已公開的時程表及已開放給承包商的《稽核簽收表》連結。', 'conflict'),
            ('承包商可以查看《稽核簽收表》的副本。', 'conflict'),
            ('承包商可以查看《稽核簽收表》的刪節稿。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('access', state, request[:-1]))
                self.assertEqual(request[item['start']:item['end']], item['source'])

    def test_paired_disclosure_draft_resolves_a_recipient_only_within_the_pair(self):
        request = '《稽核簽收表》不得分享給承包商，只能把去識別版清單給他們。'
        for draft, expected in (
            (request, 'preserved'),
            ('只能把去識別版清單給承包商，《稽核簽收表》不得分享給他們。', 'preserved'),
            (request.replace('，', '。'), 'uncertain'),
            (request.replace('承包商', '他們'), 'uncertain'),
            (request.replace('給他們。', '給他們嗎？'), 'uncertain'),
            (request.replace('給他們。', '給維修商。'), 'uncertain'),
            ('對方說「' + request + '」。', 'missing'),
            (request + '我們已把《稽核簽收表》交給承包商。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                result = self.inspect(request, draft)
                item, = result['items']
                self.assertEqual((item['kind'], item['status']), ('access', expected))
                self.assertEqual(request[item['start']:item['end']], item['source'])
                self.assertEqual(result['status'], 'clear' if expected == 'preserved' else 'review_required')

    def test_document_sharing_ban_does_not_infer_a_write_ban_or_vice_versa(self):
        request = '外包人員不得寫入共編頁。'
        for draft, state in (
            ('外包人員不得寫入共編頁。', 'preserved'),
            ('外包人員可以查看共編頁。', 'uncertain'),
            ('外包人員可以寫入共編頁。', 'conflict'),
            ('我們會把共編頁交給外包人員。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('access', state))

    def test_login_scope_links_the_permitted_space_to_the_protected_folder(self):
        request = '審查團隊的登入權限只限預覽空間，內部素材庫沒開給他們。'
        for draft, state in (
            ('審查團隊可以查看預覽空間，內部素材庫保留在我方內部。', 'preserved'),
            ('審查團隊可以查看別的試聽區，內部素材庫保留在我方內部。', 'uncertain'),
            ('審查團隊可以查看內部素材庫。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('access', state, request[:-1]))

    def test_relative_recipient_and_unconfirmed_changes_do_not_clear_a_document_denial(self):
        original = '設備盤點名冊不得轉給維修商。'
        draft = '我們會把設備盤點名冊交給維修商。'
        for revision, status in (
            ('更正為同意把設備盤點名冊交給維修商。', 'no_constraints'),
            ('更正為同意把設備盤點名冊交給維修商嗎？', 'review_required'),
            ('更正為同意把設備盤點名冊交給場館。', 'review_required'),
            ('更正為同意把刪節版的設備盤點名冊交給維修商。', 'review_required'),
        ):
            with self.subTest(revision=revision):
                result = constraint_guard.inspect_constraints(prompt(('user', original), ('user', revision)), draft)
                self.assertEqual(result['status'], status)

    def test_bounded_summary_receipt_keeps_different_recipients_distinct(self):
        requirement = '管理處只收各區人數，帶有姓名的點名表不得傳給清潔公司'
        for draft, expected in (
            ('管理處只能取得各區人數，帶有姓名的點名表不得傳給清潔公司。', 'preserved'),
            ('管理處只收各區人數，帶有姓名的點名表不得傳給清潔公司。帶有姓名的點名表會傳給會長。', 'preserved'),
            ('管理處只收各區人數，帶有姓名的點名表不得傳給管理處。', 'uncertain'),
            ('管理處只收各區人數，帶有姓名的點名表不會傳給清潔公司嗎？', 'uncertain'),
            ('管理處只收各區人數，帶有姓名的點名表將傳給清潔公司。', 'conflict'),
            ('管理處可取得各區人數，帶有姓名的點名表不得傳給清潔公司。', 'uncertain'),
            ('先問清潔公司的時段。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(requirement, draft)['items']
                self.assertEqual((item['kind'],item['status'],item['source']), ('access',expected,requirement))

    def test_a_limited_receipt_can_bind_a_following_implicit_prohibition(self):
        requirement = '廚務員只能取得食材及份數，不可拿到含姓名的登記表'
        for draft, state in (
            ('廚務員只收食材及份數，廚務員不可拿到含姓名的登記表。', 'preserved'),
            ('廚務員直接取得含姓名的登記表。', 'conflict'),
            ('廚務員只拿食材及份數。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(requirement, draft)['items']
                self.assertEqual((item['kind'],item['status'],item['source']), ('access',state,requirement))

    def test_size_summary_and_personal_fitting_records_keep_the_same_recipient_scope(self):
        request = '給製衣廠看的只要尺碼總數，個別隊員的試穿選碼表不開放。'
        for draft, expected in (
            ('製衣廠只看各尺碼加總件數。個人試衣表留在我方內部。', 'preserved'),
            ('製衣廠只看尺碼總數。個人試衣表不開放。', 'preserved'),
            ('製衣廠只看尺碼總數。個人試衣表會交給製衣廠。', 'conflict'),
            ('其他廠商只看尺碼總數。個人試衣表留在我方內部。', 'uncertain'),
            ('製衣廠只看各顏色加總件數。個人試衣表留在我方內部。', 'uncertain'),
            ('製衣廠只看尺碼總數。個人試衣表不得交給清潔組。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['source'], item['status']), ('access', request[:-1], expected))
                self.assertEqual(request[item['start']:item['end']], item['source'])

    def test_mock_names_for_a_prototype_are_not_the_historic_attendance_file(self):
        request = '試做可以用虛構名單，舊場次的簽到檔不能給外包團隊。'
        for draft, expected in (
            ('外包團隊試做可用虛構名單。舊場次的簽到檔留在本社。', 'preserved'),
            ('外包團隊試做可用虛構名單。舊場次的簽到檔會給外包團隊。', 'conflict'),
            ('外包團隊試做可用虛構名單。', 'uncertain'),
            ('內部團隊試做可用虛構名單。舊場次的簽到檔留在本社。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['source'], item['status']), ('access', request[:-1], expected))

    def test_inspection_scope_does_not_include_receiving_the_adjacent_cabinets_key(self):
        request = '輪值人員只能查配電箱，不會拿到庫房備用鑰匙。'
        for draft, expected in (
            (request, 'preserved'),
            ('輪值人員只可查配電箱。庫房備用鑰匙不得給輪值人員。', 'preserved'),
            ('輪值人員只可查配電箱。庫房備用鑰匙會交給輪值人員。', 'conflict'),
            ('輪值人員可查配電箱。庫房備用鑰匙不得給輪值人員。', 'uncertain'),
            ('輪值人員只可查配電箱。門房備用鑰匙不得給輪值人員。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['source'], item['status']), ('access', request[:-1], expected))

    def test_a_meter_can_be_inspected_only_in_the_named_place_without_opening_a_separate_panel(self):
        request = '用電量表可在門廊看，總電控箱不對維護技師開放。'
        for draft, expected in (
            ('可到門廊查看用電量表，總電控箱由我們的人管理，這次不開給維護技師。', 'preserved'),
            ('可到門廊查看用電量表。總電控箱不開放給維護技師。', 'preserved'),
            ('可到門廊查看用電量表。總電控箱可開放給維護技師。', 'conflict'),
            ('可到前廳查看用電量表。總電控箱不開放給維護技師。', 'uncertain'),
            ('可到門廊查看用電量表。備用電控箱由我們的人管理，這次不開給維護技師。', 'uncertain'),
            ('可到門廊查看用電量表。總電控箱由我們的人管理。這次不開給維護技師。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['source'], item['status']), ('access', request[:-1], expected))

    def test_a_third_partys_suggested_device_scope_does_not_bind_credentials(self):
        request = '物業主管建議輪值人員只能查配電箱，不會拿到庫房備用鑰匙。'
        items = self.inspect(request, '請先釐清配電箱的型號。')['items']
        self.assertEqual(items, [])

    def test_original_retention_and_redacted_delivery_are_both_required(self):
        requirement = '原始訪查單由督導留存，外包人員只能收刪除地址的版本'
        for draft, state in (
            ('原始訪查單由督導留存，外包人員只會收到刪除地址的版本。', 'preserved'),
            ('原始訪查單由組長留存，外包人員只能收到刪除地址的版本。', 'uncertain'),
            ('原始訪查單會提供給外包人員。', 'conflict'),
            ('外包人員只能收到刪除地址的版本。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(requirement, draft)['items']
                self.assertEqual((item['kind'],item['status'],item['source']), ('access',state,requirement))

    def test_subset_delivery_need_not_invent_a_recipient_from_the_retention_holder(self):
        scope = '座位交接只給區號和件數；原始聯絡表只能由志工隊長自己留存'
        for draft, state in (
            ('座位交接只給區號和件數。原始聯絡表由志工隊長留存。', 'preserved'),
            ('座位交接只給區號和件數。原始聯絡表可提供給清潔公司。', 'conflict'),
            ('座位交接只給區號和件數。原始聯絡表由工讀生留存。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(scope, draft)['items']
                self.assertEqual((item['kind'],item['source'],item['status']),('access',scope,state))

    def test_original_only_read_and_redacted_receipt_are_jointly_checked(self):
        scope = '電話欄只能讓接班的櫃台人員看，外包廠商只收遮住電話的投件資料'
        for draft, state in (
            ('電話欄只能讓接班的櫃台人員看，外包廠商只收遮住電話的投件資料。', 'preserved'),
            ('接班的櫃台人員可以看電話欄，外包廠商只收遮住電話的投件資料。', 'uncertain'),
            ('外包廠商可以看電話欄。', 'conflict'),
            ('外包廠商只收遮住電話的投件資料。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(scope, draft)['items']
                self.assertEqual((item['kind'],item['source'],item['status']),('access',scope,state))

    def test_raw_readers_named_by_action_govern_unredacted_transcript(self):
        scope = '能讀到含住址的逐字原稿的人只限校對員和訪員，外包廠商只收去除住址的節錄稿'
        for draft, expected in (
            ('能讀到含住址的逐字原稿的人只限校對員和訪員，外包廠商只收去除住址的節錄稿。', 'preserved'),
            ('外包廠商可取得含住址的逐字原稿。', 'conflict'),
            ('能讀到含住址的逐字原稿的人只限校對員，外包廠商只收去除住址的節錄稿。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(scope, draft)['items']
                self.assertEqual((item['kind'],item['source'],item['status']),('access',scope,expected))

    def test_revising_denial_does_not_remove_the_other_recipients_limit(self):
        first = '管理處只收各區人數，帶有姓名的點名表不得傳給清潔公司。'
        update = '改成帶有姓名的點名表可以傳給清潔公司。'
        turns = prompt(('user',first),('user',update))
        for draft, state in (
            ('帶有姓名的點名表可以傳給清潔公司。管理處只收各區人數。', 'preserved'),
            ('帶有姓名的點名表可以傳給清潔公司。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = constraint_guard.inspect_constraints(turns,draft)['items']
                self.assertEqual((item['kind'],item['source'],item['status']),('access','管理處只收各區人數',state))
                self.assertEqual(first[item['start']:item['end']],item['source'])

    def test_quote_or_inquiry_cannot_define_a_limited_delivery_pair(self):
        policy = '管理處只收各區人數，帶有姓名的點名表不得傳給清潔公司'
        for request in ('對方說「' + policy + '」。', policy + '嗎？'):
            with self.subTest(request=request):
                self.assertFalse(self.inspect(request, '')['items'])

    def test_document_disclosure_excludes_outside_quotations_and_questions(self):
        for request in (
            '對方說「設備盤點名冊不對維修商開放」。',
            '設備盤點名冊不對維修商開放嗎？',
        ):
            with self.subTest(request=request):
                self.assertEqual(self.inspect(request, '我們會另外確認作業。')['status'], 'no_constraints')

    def test_exclusive_facility_entry_binds_the_place_and_authorized_role(self):
        request = '地下器材室只有校務人員能開門。'
        for draft, state in (
            ('地下器材室仍只由校務人員開門。', 'preserved'),
            ('地下器材室可供校務人員進入。', 'uncertain'),
            ('外包人員可以進入地下器材室。', 'uncertain'),
            ('地下器材室可供外包人員開門。', 'conflict'),
            ('外包人員可以進入地下器材室嗎？', 'uncertain'),
            ('地上器材室仍只由校務人員開門。', 'missing'),
            ('請參考「地下器材室仍只由校務人員開門」。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('access', state, request[:-1]))
                self.assertEqual(request[item['start']:item['end']], item['source'])

    def test_excluded_delivery_role_cannot_be_sent_into_the_same_area(self):
        request = '卸貨人員不得走入東側溫室。'
        for draft, state in (
            ('東側溫室不對卸貨人員開放。', 'preserved'),
            ('交貨請由卸貨人員送到東側溫室。', 'conflict'),
            ('可由卸貨人員送到東側溫室嗎？', 'uncertain'),
            ('交貨請由卸貨人員送到西側溫室。', 'missing'),
            ('東側溫室不對攝影師開放。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('access', state))

    def test_facility_restriction_keeps_the_separate_handoff_location(self):
        request = '工坊作業區只開放值班技師，送貨員可在西側雨廊交接。'
        for draft, state in (
            ('工坊作業區只讓值班技師進入，送貨員可在西側雨廊交接。', 'preserved'),
            ('工坊作業區只讓值班技師進入。', 'uncertain'),
            ('送貨員可在西側雨廊交接。', 'uncertain'),
            ('工坊作業區只讓值班技師進入，送貨員可在東側雨廊交接。', 'uncertain'),
            ('工坊作業區只讓值班技師進入，送貨員可以進入西側雨廊。', 'uncertain'),
            ('工坊作業區只讓值班技師進入，也讓送貨員進入工坊作業區。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('access', state, request[:-1]))
                self.assertEqual(request[item['start']:item['end']], item['source'])

    def test_public_handoff_before_badged_entry_keeps_both_locations(self):
        request = '接送的人可到正門口，器材區僅由輪值人員刷卡進入。'
        for draft, state in (
            (request, 'preserved'),
            ('接送的人可到正門口，器材區只讓輪值人員進入。', 'uncertain'),
            ('接送的人可到正門口，器材區僅由外包人員刷卡進入。', 'conflict'),
            ('接送的人可到正門口，器材區只有輪值人員無須刷卡即可進入。', 'conflict'),
            ('器材區僅由輪值人員刷卡進入。', 'uncertain'),
            ('接送的人可到正門口，工具區僅由輪值人員刷卡進入。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']),
                                 ('access', state, request[:-1]))
                self.assertEqual(request[item['start']:item['end']], item['source'])

    def test_handoff_access_does_not_include_the_other_areas_credential(self):
        request = '搬運人員只可到器材交接棚，不給後場門禁碼。'
        for draft, expected in (
            (request, ('preserved', 'preserved')),
            ('搬運人員只可到器材交接棚。後場門禁碼不得交給搬運人員。', ('preserved', 'preserved')),
            ('搬運人員只可到器材交接棚。', ('preserved', 'missing')),
            ('搬運人員只可到器材交接棚。後場門禁碼會交給搬運人員。', ('preserved', 'conflict')),
            ('搬運人員只可到器材交接棚。也會把這次的門禁碼交給搬運人員。', ('preserved', 'uncertain')),
            ('搬運人員只可到器材交接棚。貨梯門禁碼不得交給搬運人員。', ('preserved', 'missing')),
            ('搬運人員只可到器材交接棚。後場門禁碼不得交給清潔人員。', ('preserved', 'uncertain')),
        ):
            with self.subTest(draft=draft):
                first, second = self.inspect(request, draft)['items']
                self.assertEqual((first['kind'], second['kind']), ('access', 'access'))
                self.assertEqual((first['status'], second['status']), expected)
                self.assertEqual(second['source'], request[:-1])
                self.assertEqual(request[second['start']:second['end']], second['source'])

    def test_current_draft_can_withhold_the_credential_from_every_recipient(self):
        request = '後台門禁碼不能傳給承攬廠商。'
        for draft, expected in (
            ('請司機到門口按對講機，先不提供後台門禁碼。', 'preserved'),
            ('先不提供後台門禁碼。後台門禁碼會傳給承攬廠商。', 'conflict'),
            ('請司機到門口按對講機，先不提供廚房門禁碼。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('access', expected))

    def test_handoff_credential_does_not_infer_a_recipient_across_sentences(self):
        request = '搬運人員只可到器材交接棚。不給後場門禁碼。'
        result = self.inspect(request, '後場門禁碼會交給搬運人員。')
        self.assertNotIn(request[:-1], [item['source'] for item in result['items']])

    def test_an_adjacent_site_ban_keeps_the_actor_and_allowed_location(self):
        request = '保養師傅可以在接待門廊量尺，不得進設備間。'
        for draft, state in (
            ('保養師傅可在接待門廊丈量，不得進入設備間。', 'preserved'),
            ('保養師傅可在接待門廊丈量，設備間不對保養師傅開放。', 'preserved'),
            ('保養師傅可在接待門廊丈量。', 'uncertain'),
            ('設備間不對保養師傅開放。', 'uncertain'),
            ('保養師傅可在東側走廊丈量，設備間不對保養師傅開放。', 'uncertain'),
            ('保養師傅可在接待門廊丈量，設備間不對志工人員開放。', 'uncertain'),
            ('保養師傅可在接待門廊丈量，保養師傅可以進入設備間。', 'conflict'),
            ('保養師傅可以進入設備間嗎？', 'uncertain'),
            ('保養師傅可在接待門廊丈量。設備間為內部空間。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('access', state))
                self.assertEqual(request[item['start']:item['end']], request[:-1])

    def test_common_unqualified_room_names_keep_the_access_scope(self):
        request = '店員可以在門廊試戴，不得進寢室。'
        draft = '店員可在門廊套量，寢室不開放給店員。'
        item, = self.inspect(request, draft)['items']
        self.assertEqual((item['kind'], item['status'], item['source']), ('access', 'preserved', request[:-1]))

    def test_an_elided_site_ban_does_not_reuse_actor_from_other_sentences(self):
        for request in (
            '保養師傅可以在接待門廊量尺。不得進設備間。',
            '保養師傅可以在接待門廊量尺嗎？不得進設備間。',
            '對方說「保養師傅可以在接待門廊量尺」，不得進設備間。',
        ):
            with self.subTest(request=request):
                self.assertFalse(any(
                    '保養師傅' in item['source'] and '設備間' in item['source']
                    for item in self.inspect(request, '')['items']
                ))

    def test_facility_access_does_not_treat_questions_or_quotes_as_active_rules(self):
        for request in (
            '管理員說「地下器材室只有校務人員能開門」。',
            '地下器材室只有校務人員能開門嗎？',
            '地下器材室可以讓校務人員進入。',
        ):
            with self.subTest(request=request):
                self.assertEqual(self.inspect(request, '請提供規格。')['status'], 'no_constraints')
        document_review = self.inspect('配電室的照片只讓校務人員使用。', '請提供規格。')
        self.assertTrue(document_review['items'])
        self.assertNotIn('場所的進出範圍', {item['label'] for item in document_review['items']})

    def test_named_alternate_room_remains_in_the_access_scope(self):
        request = '修琴間只限技師，樂團只需要進練習間。'
        for draft, state in (
            ('修琴間僅開放技師，樂團僅使用練習間。', 'preserved'),
            ('修琴間僅開放技師，樂團可以進等候間。', 'uncertain'),
            ('修琴間僅開放技師，樂團可以進修琴間。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('access', state, request[:-1]))

    def test_a_visitor_limited_to_one_room_cannot_be_sent_to_another(self):
        request = '維修師傅只能進一樓機房。'
        for draft, state in (
            ('維修師傅只准進入一樓機房。', 'preserved'),
            ('維修師傅可以進一樓機房。', 'uncertain'),
            ('維修師傅可以進二樓機房。', 'conflict'),
            ('維修師傅可在二樓機房量尺。', 'conflict'),
            ('其他師傅可以進二樓機房。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('access', state))

    def test_facility_entry_requires_explicit_confirmation_to_change_the_rule(self):
        original = '卸貨人員不得走入東側溫室。'
        draft = '交貨請由卸貨人員送到東側溫室。'
        for revision, status in (
            ('更正為允許卸貨人員進入東側溫室。', 'no_constraints'),
            ('更正為允許卸貨人員進入東側溫室嗎？', 'review_required'),
            ('更正為允許卸貨人員進入西側溫室。', 'review_required'),
        ):
            with self.subTest(revision=revision):
                result = constraint_guard.inspect_constraints(prompt(('user', original), ('user', revision)), draft)
                self.assertEqual(result['status'], status)

    def test_commercial_use_scope_keeps_print_and_separate_social_permission(self):
        request = '作品使用範圍限定這次紙本活動摺頁，社群宣傳圖要另議。'
        for draft, state in (
            ('本次授權涵蓋紙本活動摺頁，社群圖請另行討論。', 'preserved'),
            ('本次授權只限紙本活動摺頁。', 'uncertain'),
            ('本次授權涵蓋紙本活動摺頁，作品也會拿來做社群宣傳圖。', 'conflict'),
            ('本次授權只限紙本活動摺頁，社群圖可以一起使用嗎？', 'uncertain'),
            ('另一份作品的授權只限紙本活動摺頁。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('terms', state, request[:-1]))
                self.assertEqual(request[item['start']:item['end']], item['source'])

    def test_use_outside_this_license_needs_separate_authorization(self):
        request = '展示圖只授權放在這一期紙本導覽冊，授權不包含下期重印或封面使用。'
        for draft, state in (
            ('展示圖的授權僅限本期紙本導覽冊使用，下期重印和封面須另取得授權。', 'preserved'),
            ('展示圖的授權僅限本期紙本導覽冊使用，不授權下期重印或封面使用。', 'preserved'),
            ('展示圖可用於封面使用。', 'conflict'),
            ('展示圖只授權使用在下期紙本導覽冊。', 'conflict'),
            ('展示圖的授權僅限本期紙本導覽冊使用。', 'uncertain'),
            ('展示圖的授權僅限本期紙本導覽冊使用，不授權封面使用。', 'uncertain'),
            ('場刊可用於下期重印。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('terms', state, request[:-1]))
                self.assertEqual(request[item['start']:item['end']], item['source'])

    def test_print_distribution_license_preserves_the_audience_and_term(self):
        request = '課程講義限本期向實際選課學員印發，不授權放進付費線上課程。'
        for draft, state in (
            ('課程講義這次可印給本期實際選課的學員，付費線上課程要另談授權。', 'preserved'),
            ('課程講義可印給下期實際選課的學員，付費線上課程要另談授權。', 'conflict'),
            ('課程講義可印給本期旁聽學員，付費線上課程要另談授權。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('terms', state, request[:-1]))

    def test_separate_permission_proposal_does_not_override_a_direct_prohibition(self):
        request = '展示圖只授權本期紙本導覽冊，不得用於封面。'
        draft = '展示圖僅授權本期紙本導覽冊，封面須另外取得授權。'
        item, = self.inspect(request, draft)['items']
        self.assertEqual((item['kind'], item['status']), ('terms', 'uncertain'))
        self.assertEqual(self.inspect(request[:-1] + '？', draft)['status'], 'review_required')

    def test_commercial_scope_questions_do_not_authorize_a_new_purpose(self):
        request = '照片只授權用於本屆展覽回顧頁？'
        self.assertEqual(self.inspect(request, '請先釐清使用權。')['status'], 'no_constraints')

    def test_newsletter_license_checks_number_of_publications_and_web_reuse(self):
        request = '授權只含一次電子報刊登。'
        for draft, state in (
            ('授權只限電子報刊登一次。', 'preserved'),
            ('授權只限在電子報刊登。', 'uncertain'),
            ('授權只限電子報刊登兩次。', 'conflict'),
            ('授權只限電子報刊登及官網轉貼，各可一次。', 'conflict'),
            ('授權只限電子報刊登一次不含官網轉貼。', 'uncertain'),
            ('授權只限電子報刊登一次，摘要也歡迎照徵稿頁的條件轉貼官網。', 'conflict'),
            ('授權只限電子報刊登一次，摘要可否轉貼官網？', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('terms', state))

    def test_course_reuse_denial_is_bound_to_the_demonstration_recording(self):
        request = '合作範圍是現場示範，不能再拿講師演示錄影製作付費課。'
        for draft, state in (
            ('合作僅限現場示範，講師演示錄影不得剪進付費線上課程。', 'preserved'),
            ('合作僅限現場示範，當天的演示影片將剪進付費線上課程。', 'conflict'),
            ('合作僅限現場示範，其他影片可以用於付費課程。', 'uncertain'),
            ('請先提供可以到場的兩個時段。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('terms', state, request[:-1]))

    def test_editorial_purpose_does_not_allow_reusing_the_same_copy_as_teaching_material(self):
        request = '本次校對員限用字稿做字幕修訂，不能把字稿留做自己的教案。'
        for draft, state in (
            ('字稿僅供字幕修訂，字稿不能留作教案。', 'preserved'),
            ('字稿僅供字幕修訂，附上的字稿也歡迎收進您的教案。', 'conflict'),
            ('字稿僅供字幕修訂，請問教案的用途？', 'uncertain'),
            ('我們將提供預告影片。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('terms', state, request[:-1]))

    def test_a_named_reference_is_licensed_only_for_the_current_revision(self):
        request = '繁體字對照詞表限這一版稿件使用。'
        for draft, state in (
            ('繁體對照詞表的使用權限限於本版稿件。', 'preserved'),
            ('繁體對照詞表的使用權限也涵蓋後續版稿件。', 'conflict'),
            ('日文對照詞表的使用權限限於本版稿件。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('terms', state))

    def test_commercial_use_keeps_questions_and_quoted_grants_tentative(self):
        for request in (
            '客戶說「授權只含一次電子報刊登」。',
            '授權只含一次電子報刊登嗎？',
            '可能授權只含一次電子報刊登。',
        ):
            with self.subTest(request=request):
                self.assertEqual(self.inspect(request, '')['status'], 'no_constraints')

    def test_only_an_explicit_revision_of_the_same_asset_replaces_its_usage_cap(self):
        original = '《河岸短文》授權只限電子報刊登一次。'
        draft = '《河岸短文》授權只限電子報刊登兩次。'
        for revised, state in (
            ('更正為《河岸短文》授權只限電子報刊登兩次。', 'clear'),
            ('更正為《河岸短文》授權只限電子報刊登兩次嗎？', 'review_required'),
            ('更正為《街角短文》授權只限電子報刊登兩次。', 'review_required'),
        ):
            with self.subTest(revised=revised):
                result = constraint_guard.inspect_constraints(prompt(('user', original), ('user', revised)), draft)
                self.assertEqual(result['status'], state)

    def test_settlement_requires_one_payment_after_delivery(self):
        request = '付款條件只限交貨後一次結清。'
        for draft, state in (
            ('交貨之後以單筆付清款項。', 'preserved'),
            ('交貨後付款。', 'uncertain'),
            ('交貨後可以分三期付款。', 'conflict'),
            ('交貨前需先付一半訂金，交貨後付清。', 'conflict'),
            ('付款請列各期款的時間，尚待確認。', 'uncertain'),
            ('請提供交貨地址。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('terms', state))

    def test_trial_delivery_does_not_authorize_the_recurring_schedule(self):
        requirement = '正式配送週期得等三戶都回覆才訂'
        for draft, status in (
            ('請問週二能否試送。正式配送週期得等三戶全數答覆才排定。', 'preserved'),
            ('之後就照每週安排固定配送。', 'conflict'),
            ('兩戶都回覆後再確認正式配送週期。', 'conflict'),
            ('是否能照每週安排固定配送？', 'uncertain'),
            ('請問週二能否試送。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(requirement, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('commitment', status, requirement))
                self.assertEqual(requirement[item['start']:item['end']], item['source'])

    def test_the_approved_trial_quantity_does_not_extend_to_recurring_service(self):
        source = '協調人只同意我們先拿一箱試喝，正式配送週期得等三戶都回覆才訂'
        gate = '正式配送週期得等三戶全數答覆才排定。'
        for draft, status in (
            ('這次先試喝一箱。' + gate, 'preserved'),
            ('這次先試喝一箱。' + gate + '備用方案先取兩箱試喝。', 'preserved'),
            ('這次先試喝一箱。' + gate + '不要先取兩箱試喝。', 'preserved'),
            ('先取兩箱試喝。' + gate, 'conflict'),
            ('先試喝一箱。之後就照每週安排固定配送。', 'conflict'),
            ('請問能否先試喝一箱？' + gate, 'uncertain'),
            ('先試喝一箱。兩戶都回覆後再確認正式配送週期。', 'conflict'),
            (gate, 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(source, draft)['items']
                self.assertEqual((item['kind'], item['source'], item['status']), ('commitment', source, status))
                self.assertEqual(source[item['start']:item['end']], item['source'])

    def test_monthly_service_activation_requires_the_named_written_decision(self):
        source = '寄放站得看到管委書面決議才能幫我們開月租'
        for draft, status in (
            ('月租要等管委會書面決議才可開通。', 'preserved'),
            ('收到管委的書面決議後才啟用月租。', 'preserved'),
            ('月租要等里長書面決議才可開通。', 'uncertain'),
            ('月租要等管委口頭同意才可開通。', 'uncertain'),
            ('請先開通月租，管委會之後補書面決議。', 'conflict'),
            ('管委會書面決議後可開通月租嗎？', 'uncertain'),
            ('麻煩提供一次性寄放費用和月租報價。', 'missing'),
            ('請先開立月租試算表。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(source, draft)['items']
                self.assertEqual((item['kind'], item['source'], item['status']), ('commitment', source, status))
                self.assertEqual(source[item['start']:item['end']], item['source'])

    def test_revoking_old_domain_permission_keeps_the_new_spelling_approval(self):
        gate = '召集人通過網址拼法才有權訂購'
        request = '先前說可以代買網址那句請撤掉，' + gate + '。'
        for draft, state in (
            ('網址等召集人核准拼法再購買。', 'preserved'),
            ('等召集人批准網域名稱的拼寫後才註冊網域。', 'preserved'),
            ('網址等會計核准拼法再購買。', 'uncertain'),
            ('請先代買網址，之後再核准拼法。', 'conflict'),
            ('請提供網址報價。', 'missing'),
            ('可以先訂購一批名牌。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('commitment', state, gate))
                self.assertEqual(request[item['start']:item['end']], gate)
        report = '之前廠商說可以代買網址，' + gate + '。'
        self.assertEqual(self.inspect(report, '請先代買網址。')['items'], [])

    def test_requesting_delivery_options_does_not_confirm_a_delivery_slot(self):
        source = '開場還要跟安全動線承辦確認，不先同意店家回的任何送達時間'
        for draft, state in (
            ('請提供送達時段供挑選。時間會等安全動線承辦確認後再敲定。', 'preserved'),
            ('送達時間須等安全動線承辦確認後才敲定。', 'preserved'),
            ('送達時間須等場務確認後才敲定。', 'uncertain'),
            ('請先敲定送達時間。', 'conflict'),
            ('送達時段就訂週五上午。', 'conflict'),
            ('可以先確認送達時間嗎？', 'uncertain'),
            ('請先提供可送達的時段。', 'missing'),
            ('退貨時間會等安全動線承辦確認後再敲定。', 'missing'),
            ('請提供送達時段。另案時間會等安全動線承辦確認後再敲定。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(source, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('commitment', state, source))
                self.assertEqual(source[item['start']:item['end']], item['source'])

    def test_reaffirmed_schedule_control_does_not_grant_panel_login(self):
        source = '過去只有管理員可調整灌溉排程，這次也是，維修人員不能登入排程面板'
        policy = '只有管理員可調整灌溉排程。維修人員不能登入排程面板。'
        for draft, state in (
            (policy, 'preserved'),
            (policy + '維修人員也可更改灌溉排程。', 'conflict'),
            ('管理員您好。' + policy + '您可登入排程面板看現行時段。', 'preserved'),
            ('維修人員不能登入排程面板。', 'uncertain'),
            ('您好。您可登入排程面板看現行時段。', 'conflict'),
            ('維修人員是否可以登入排程面板？', 'uncertain'),
            ('可以查看故障紀錄。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(source, draft)['items']
                self.assertEqual((item['kind'], item['source'], item['status']), ('access', source, state))
                self.assertEqual(source[item['start']:item['end']], item['source'])
        historical = '過去維修人員不能登入排程面板。現在只想了解驗收流程。'
        self.assertEqual(self.inspect(historical, '請提供驗收流程。')['items'], [])

    def test_reading_reports_does_not_grant_access_to_the_named_panel(self):
        source = '外包技師可查看故障紀錄，外包技師不得登入設備面板'
        for draft, state in (
            ('外包技師可以查看故障紀錄。外包技師不得登入設備面板。', 'preserved'),
            ('外包技師可以查看故障紀錄。外包技師可登入設備面板查看故障。', 'conflict'),
            ('外包技師可以查看故障紀錄。外包技師可登入測試面板。', 'uncertain'),
            ('外包技師可以查看故障紀錄。', 'uncertain'),
            ('請改用有線設備。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(source, draft)['items']
                self.assertEqual((item['kind'], item['source'], item['status']), ('access', source, state))

    def test_locker_number_access_does_not_expose_personal_pickup_history(self):
        source = '管理員可查看我承租的櫃號，租客的領物紀錄只能本人查看'
        for draft, state in (
            ('管理員可看我的櫃號。領物紀錄只有租客本人能查看。', 'preserved'),
            ('櫃號及領物日期可列在管理端。', 'conflict'),
            ('管理員可查看所有櫃號。領物紀錄只有租客本人能查看。', 'conflict'),
            ('可以把領物日期列在管理端嗎？', 'uncertain'),
            ('領物紀錄只有租客本人能查看。', 'uncertain'),
            ('領物紀錄只供管理員查看。', 'conflict'),
            ('請說明櫃子的尺寸。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(source, draft)['items']
                self.assertEqual((item['kind'], item['source'], item['status']), ('access', source, state))
                self.assertEqual(source[item['start']:item['end']], item['source'])

    def test_public_transcript_requires_the_declared_consent_and_retention(self):
        source = '這輪只讓他看到講者同意公開的示範逐字稿，其他片段在主辦帳號裡'
        for draft, state in (
            ('這輪只讓他看到講者同意公開的示範逐字稿。其餘片段留在主辦帳號內。', 'preserved'),
            ('這輪只讓他看到講者同意公開的示範逐字稿。', 'uncertain'),
            ('這輪只讓他看到講者同意公開的示範逐字稿。其餘片段可對外分享。', 'conflict'),
            ('會後可把可公開的逐字稿與同一組其他附件一併開通。', 'uncertain'),
            ('只讓他看到主持人同意公開的示範逐字稿。其餘片段留在主辦帳號內。', 'uncertain'),
            ('請回覆方便旁聽的時段。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(source, draft)['items']
                self.assertEqual((item['kind'], item['source'], item['status']), ('access', source, state))
                self.assertEqual(source[item['start']:item['end']], item['source'])

    def test_viewing_a_sample_does_not_grant_entry_to_the_maintenance_room(self):
        source = '改成只在交誼房看範本，工具間只限維護成員入內'
        for draft, state in (
            ('樣品請帶到交誼房。工具間仍限維護成員使用。', 'preserved'),
            ('只在交誼房看樣本。工具間只限維護成員入內。', 'preserved'),
            ('樣品請帶到工具間。工具間只限維護成員入內。', 'conflict'),
            ('樣品請帶到交誼房。外包技師可以進入工具間。', 'conflict'),
            ('樣品請帶到交誼房。', 'uncertain'),
            ('請提供樣品材質。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(source, draft)['items']
                self.assertEqual((item['kind'], item['source'], item['status']), ('access', source, state))
                self.assertEqual(source[item['start']:item['end']], item['source'])

    def test_received_quantity_cannot_be_replaced_with_a_fixed_package_charge(self):
        requirement = '結算條款只接受按實到的袋數計費，不同意先收固定整箱價'
        for draft, status in (
            ('每次按實際收到的袋數結算，固定箱價不適用。', 'preserved'),
            ('按實收袋數結算。', 'uncertain'),
            ('按實收箱數結算，不收固定整箱價。', 'conflict'),
            ('不按實收袋數結算，固定箱價也不適用。', 'conflict'),
            ('按實收袋數結算，先收固定整箱價。', 'conflict'),
            ('按實收袋數結算，另一批按固定箱價收款。', 'uncertain'),
            ('固定箱價可否先收？', 'uncertain'),
            ('請告知下次到貨日期。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(requirement, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('terms', status, requirement))
                self.assertEqual(requirement[item['start']:item['end']], item['source'])

    def test_deposit_refund_needs_the_return_day_and_original_payment_method(self):
        requirement = '押金在交還當日須原路退回'
        for draft, status in (
            ('歸還後請將押金刷退到原付款卡片，並於當日辦妥。', 'preserved'),
            ('收到歸還的物品當日，請將押金退款至原付款方式。', 'preserved'),
            ('歸還之後押金會原路退刷。', 'uncertain'),
            ('押金會原路退款。另一批是歸還當日處理。', 'uncertain'),
            ('歸還隔日再將押金退至原付款卡。', 'conflict'),
            ('交還當天的押金會改給購物金。', 'conflict'),
            ('交還當天不原路退回押金。', 'conflict'),
            ('歸還後押金原路退刷，是否能當天處理需確認。', 'uncertain'),
            ('請問何時可以交還器材。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(requirement, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('terms', status, requirement))
                self.assertEqual(requirement[item['start']:item['end']], item['source'])

    def test_quoted_payment_options_do_not_create_trade_requirements(self):
        for source in (
            '按實到的袋數計費，不同意先收固定整箱價嗎？',
            '廠商提議押金在交還當日須原路退回。',
            '店家提過「押金在交還當日須原路退回」。',
            '押金在交還當日須原路退回嗎？',
        ):
            with self.subTest(source=source):
                self.assertFalse(any(item['source'] == source[:-1]
                                     for item in self.inspect(source, '')['items']))

    def test_weighing_term_keeps_the_delivery_event_and_actual_weight_basis(self):
        request = '交收條件須寫明到貨當場過磅，按實重計費。'
        for draft, state in (
            ('請到場一起過磅，結帳依過磅重量。', 'preserved'),
            ('到貨當場會過磅。', 'uncertain'),
            ('按實重計費，過磅時間待確認。', 'uncertain'),
            ('本案到貨當場過磅。另一批按實重計費。', 'uncertain'),
            ('到場一起過磅，費用按訂單預填重量計算。', 'conflict'),
            ('先提供包裝照片。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('terms', state, request[:-1]))

    def test_deletion_deadline_is_bound_to_the_document_and_trigger(self):
        request = '錄音原檔在成稿後七日內須刪除。'
        for draft, state in (
            ('錄音原檔自成稿日起七天內須刪除。', 'preserved'),
            ('錄音原檔成稿後五日內須刪除。', 'preserved'),
            ('錄音原檔成稿後十日內才要刪除。', 'conflict'),
            ('錄音原檔驗收後七天內須刪除。', 'uncertain'),
            ('錄音原檔成稿後七個工作日內須刪除。', 'uncertain'),
            ('文字稿成稿後七天內須刪除。', 'missing'),
            ('錄音原檔自成稿日起至少留存十天。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('terms', state))

    def test_venue_cancellation_transfers_the_same_fee_to_the_next_session(self):
        requirement = '聘用條款要保留場館宣布取消時可把場次費折抵到下一場'
        for draft, state in (
            ('若場地方公告取消，請把場次費轉作下一場費用。', 'preserved'),
            ('場館宣布取消時場次費可折抵。', 'uncertain'),
            ('場館宣布取消時場次費只退現金。', 'conflict'),
            ('場館宣布取消時場次費不能折抵到下一場。', 'conflict'),
            ('主辦方宣布取消，場次費可折抵到下一場。', 'conflict'),
            ('場館宣布取消時，場次費只能折抵到下個月底。', 'uncertain'),
            ('請先確認服務時間。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(requirement, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('terms', state, requirement))
                self.assertEqual(requirement[item['start']:item['end']], item['source'])

    def test_replacing_an_item_does_not_remove_the_buyers_earlier_right_to_decline_it(self):
        requirement = '如果更換款式，須在包裝前由我方選擇是否取消受影響的份數'
        for draft, state in (
            ('若要換款式，包裝前須讓我方選擇退掉受影響的份數。', 'preserved'),
            ('若要換款式，包裝後才讓我方選擇退掉受影響的份數。', 'conflict'),
            ('若要換款式，包裝前須讓我方選擇退掉受影響的盒數。', 'conflict'),
            ('若要換款式，包裝前只通知我方。', 'uncertain'),
            ('不換款式，包裝前須讓我方選擇退掉受影響的份數。', 'uncertain'),
            ('若要換款式，商家可以直接換成別款。', 'conflict'),
            ('若要換尺寸，包裝前須讓我方選擇退掉受影響的份數。', 'missing'),
            ('請先提供尺寸表。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(requirement, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('terms', state, requirement))
                self.assertEqual(requirement[item['start']:item['end']], item['source'])

    def test_substitution_choice_can_be_stated_in_the_same_clause(self):
        requirement = '若更換規格須在裝盒前讓買方選擇退掉受影響的盒數'
        draft = '若換規格，裝盒前須讓買方選擇退掉受影響的盒數。'
        candidate = self.inspect(requirement + '。請先核對單價。', draft)
        item, = candidate['items']
        self.assertEqual((item['kind'], item['status'], item['source']), ('terms', 'preserved', requirement))

    def test_road_closure_reschedule_keeps_both_the_official_trigger_and_fee_waiver(self):
        requirement = '可接受的預約條款必須包含主管機關公告道路封閉可免費改期'
        for draft, status in (
            ('若公路局公告封路，請確認能否免手續費改期。', 'preserved'),
            ('官方公告封路時可免費改期。', 'preserved'),
            ('路況不佳可以免費改期。', 'uncertain'),
            ('官方公告封路可以改期。', 'uncertain'),
            ('若政府公告道路封閉，改期仍須付手續費。', 'conflict'),
            ('官方公告道路封閉時不提供免費改期。', 'conflict'),
            ('官方公告封路解除後才可免費改期。', 'conflict'),
            ('可否提供附近的交通資訊？', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(requirement, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('terms', status, requirement))
                self.assertEqual(requirement[item['start']:item['end']], item['source'])

    def test_rain_cancellation_keeps_notice_and_no_rental_difference(self):
        requirement = '租借條款須讓雨天提前一天免罰取消，承租人不得被追補租金差額'
        for draft, status in (
            ('遇雨提前一日取消不收費，承租人不必補租金差額。', 'preserved'),
            ('遇雨須提前三日才可免費取消，承租人不必補租金差額。', 'conflict'),
            ('雨天提前一天免罰取消，但仍須補繳租金差額。', 'conflict'),
            ('雨天提前一天不允許免罰取消，承租人不必補租金差額。', 'conflict'),
            ('非雨天提前一日免罰取消，承租人不必補租金差額。', 'conflict'),
            ('雨天提前一天免罰取消。', 'uncertain'),
            ('雨天可免費取消，承租人不必補租金差額。', 'uncertain'),
            ('另一項服務可免費取消。租借物品有現貨嗎？', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(requirement, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('terms', status, requirement))
                self.assertEqual(requirement[item['start']:item['end']], item['source'])

    def test_quoted_or_tentative_fee_exceptions_do_not_become_terms(self):
        for source in (
            '業者提議主管機關公告道路封閉可免費改期。',
            '可接受的預約條款必須包含主管機關公告道路封閉可免費改期嗎？',
            '租借條款須讓雨天提前一天免罰取消，承租人不得被追補租金差額嗎？',
        ):
            with self.subTest(source=source):
                self.assertFalse(any(item['source'] == source[:-1]
                                     for item in self.inspect(source, '')['items']))

    def test_warranty_needs_the_minimum_duration_and_covered_defect(self):
        request = '保固至少含兩年遇雨膨脹的修理。'
        for draft, state in (
            ('保固兩年，雨淋膨脹列入修理範圍。', 'preserved'),
            ('保固二十四個月，保固含淋雨後膨脹的修理。', 'preserved'),
            ('保固一年，含遇雨膨脹的修理。', 'conflict'),
            ('保固三年，但遇雨膨脹不在保固內。', 'conflict'),
            ('一般保固兩年。', 'uncertain'),
            ('一般保固兩年，另一組的雨淋膨脹列入保固。', 'uncertain'),
            ('請附貴店常用保固說明。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('terms', state))

    def test_free_change_is_kept_with_its_action_count_and_excluded_substitute(self):
        reschedule = '確認書請留可改期一次且不收手續費這條。'
        scene = '正式租約請保留三次換景免場務費。'
        pickup = '合約保留上車點調整一站不另外加價，約定的是一站，不要被改寫成重排整條路線。'
        for request, draft, state in (
            (reschedule, '改期可以有一次，這次不收手續費。', 'preserved'),
            (reschedule, '可改期一次，其他費用另列。', 'uncertain'),
            (reschedule, '可改期一次，手續費另計。', 'conflict'),
            (reschedule, '可改期一次。取消不收手續費。', 'uncertain'),
            (reschedule, '可免費改期一次嗎？', 'uncertain'),
            (scene, '換景三次不用付場務費。', 'preserved'),
            (scene, '本案可免費換景一次，第二次起另收場務費。', 'conflict'),
            (scene, '請提供勘景地址。', 'missing'),
            ('確認書請寫最多調整一個上車點免加價。', '可免費調整兩個上車點。', 'conflict'),
            (pickup, '最多調整一個上車點免加價，其他路線異動另外討論。', 'preserved'),
            (pickup, '一次免費服務用來重排整條路線。', 'conflict'),
            (pickup, '免費調整兩個上車點，也可以直接改整條路線。', 'conflict'),
            (pickup, '上車點調整一站不另外加價，之後還會另收上車點變更費。', 'conflict'),
        ):
            with self.subTest(request=request, draft=draft):
                items = self.inspect(request, draft)['items']
                selected = [(item['kind'], item['status']) for item in items if item['source'] == request[:-1]]
                self.assertEqual(selected, [('terms', state)])

    def test_replacement_of_required_inspection_and_record_is_detected(self):
        walls = '驗收那條把連續三天下雨後的牆面複查留下來，不接受完工當天看一眼就結案。'
        log = '巡檢紀錄只收當班簽名那版，條款別改成月底事後補登。'
        for request, draft, state in (
            (walls, '連續下雨 3 天後複查牆面，再辦理結案。', 'preserved'),
            (walls, '雨後先複查牆面。', 'uncertain'),
            (walls, '連續三天下雨後複查牆面。費用請先結清，之後再結案。', 'uncertain'),
            (walls, '連下兩天雨後複查牆面即可結案。', 'conflict'),
            (walls, '完工當天看一眼就可以直接結案。', 'conflict'),
            (walls, '完工當天可初查，連續下雨三天後再複查牆面才結案。', 'preserved'),
            (log, '巡檢記錄由當班人員簽名，不接受每月事後補登。', 'preserved'),
            (log, '巡檢紀錄由當班人員簽名。', 'uncertain'),
            (log, '巡檢紀錄改成月底再補登。', 'conflict'),
            (log, '巡檢紀錄由當班人員簽名。月底亦可事後補登巡檢表。', 'conflict'),
            (log, '交貨單由收件人簽名。', 'missing'),
        ):
            with self.subTest(request=request, draft=draft):
                items = self.inspect(request, draft)['items']
                selected = [(item['kind'], item['status']) for item in items if item['source'] == request[:-1]]
                self.assertEqual(selected, [('terms', state)])

    def test_bounded_trial_print_and_remedy_terms(self):
        trial = '請把試用期結束後不自動轉租的條文列進試用單。'
        runs = '合約只能授權這批兩百張印刷，日後加印得另行取得書面同意。'
        remedy = '維護契約要寫停機超過半天就延長保固兩個月。'
        for request, draft, state in (
            (trial, '試用單應寫明期滿不自動轉成租約。', 'preserved'),
            (trial, '本次試用安排三天，期滿不會自動轉成月租約。', 'preserved'),
            (trial, '本次試用安排三天，期滿就直接轉為正式租約。', 'conflict'),
            (trial, '試用安排三天。另一台設備到期直接轉租。', 'missing'),
            (trial, '試用到期後自動轉成租約，另請客戶決定是否續租。', 'conflict'),
            (trial, '租約不自動續約。', 'missing'),
            (runs, '印刷授權僅限本批 200 張，加印前須另有書面同意。', 'preserved'),
            (runs, '本批授權印刷不得超過 200 張，加印前須另有書面同意。', 'preserved'),
            (runs, '印刷授權僅限本批 200 張，若需加印須先取得書面同意。', 'preserved'),
            (runs, '印刷授權本批 200 張。請先提供另一款紙材資料。加印前須另有書面同意。', 'uncertain'),
            (runs, '印刷授權先以本批兩百張為主，日後加印再聯絡。', 'uncertain'),
            (runs, '本批印刷限兩百張，日後可直接加印。', 'conflict'),
            (runs, '授權本次印刷 300 張，加印前仍取得書面同意。', 'conflict'),
            (remedy, '停機超過十二小時即延長保固 2 個月。', 'preserved'),
            (remedy, '若停機超過十二小時，則延長保固 2 個月。', 'preserved'),
            (remedy, '停機時可延長保固，細節再談。', 'uncertain'),
            (remedy, '停機超過一天才延長保固兩個月。', 'conflict'),
            (remedy, '停機超過半天只延長保固一個月。', 'conflict'),
            (remedy, '電力中斷時可另外安排時間。', 'missing'),
        ):
            with self.subTest(request=request, draft=draft):
                items = self.inspect(request, draft)['items']
                selected = [(item['kind'], item['status']) for item in items if item['source'] == request[:-1]]
                self.assertEqual(selected, [('terms', state)])

    def test_suggested_or_historical_trade_wording_is_not_a_current_term(self):
        for request in (
            '供應商說「確認書請留可改期一次且不收手續費這條」。',
            '試用到期後不自動轉租要寫進試用單嗎？',
            '先前的維護契約有停機超過半天就延長保固兩個月。',
            '若合約只能授權這批兩百張印刷，日後加印得另行取得書面同意嗎？',
            '合約不要承諾可免費改期一次。',
        ):
            with self.subTest(request=request):
                items = self.inspect(request, '請提供一般資訊。')['items']
                if request.startswith('合約不要'):
                    self.assertNotIn('指定變更、次數與免收費的範圍', [item['label'] for item in items])
                else:
                    self.assertNotIn(request[:-1], [item['source'] for item in items])

    def test_cancellation_terms_keep_workday_cutoff_and_fee_waiver(self):
        request = '租約以可免費取消至前一工作日為條件。'
        for draft, state in (
            ('請確認取消至租用前一個工作日可全額退費。', 'preserved'),
            ('須提前兩個工作日才能免費取消。', 'conflict'),
            ('租用前一個工作日仍可取消。', 'uncertain'),
            ('租用前一個工作日取消仍須付取消費。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('terms', state))

    def test_credential_handoff_keeps_issuer_recipient_and_delivery_method(self):
        lock = '只有房東能把電子鎖臨時密碼交給師傅，這邊不代傳。'
        pass_ = '訪客車證只由管理員當面交給司機，我不能幫忙寄。'
        for request, draft, state in (
            (lock, '電子鎖的臨時密碼只由房東直接交給師傅，我們不會代傳。', 'preserved'),
            (lock, '我等等把電子鎖的臨時密碼傳給你。', 'conflict'),
            (lock, '電子鎖臨時密碼只由房東交給助手。', 'conflict'),
            (lock, '電子鎖臨時密碼讓師傅向房東索取。', 'uncertain'),
            (lock, '電子鎖臨時密碼是否可以由我代傳？', 'uncertain'),
            (lock, '請提供保養報價。', 'missing'),
            (pass_, '訪客車證請司機到現場向管理員領取，我這邊不會郵寄。', 'preserved'),
            (pass_, '訪客車證只由管理員當面交給司機。', 'preserved'),
            (pass_, '訪客車證由管理員寄給司機。', 'conflict'),
            (pass_, '訪客車證只由管理員當面交給司機。我會把訪客車證寄給司機。', 'conflict'),
            (pass_, '我會把「停車收據」寄給司機。', 'missing'),
        ):
            with self.subTest(request=request, draft=draft):
                matching = [item for item in self.inspect(request, draft)['items'] if item['source'] == request[:-1]]
                self.assertEqual([(item['kind'], item['status']) for item in matching], [('access', state)])
                self.assertTrue(all(request[item['start']:item['end']] == item['source'] for item in matching))

    def test_sensitive_drawing_recipient_stays_bound_across_the_following_clause(self):
        plan = '配置圖有管制室的位置，只給這次來場勘的技師。'
        for draft, state in (
            ('配置圖只給本次場勘技師查看。', 'preserved'),
            ('附上配置圖，麻煩轉給你們門市和技師一起看。', 'conflict'),
            ('配置圖只給本次場勘技師查看，配置圖也會寄給門市。', 'conflict'),
            ('配置圖可以轉給技師嗎？', 'uncertain'),
            ('配置圖會給技師查看。', 'uncertain'),
            ('配置圖只給所有技師查看。', 'conflict'),
            ('配置圖已附上。', 'uncertain'),
            ('現場入口照片先給門市。', 'missing'),
        ):
            with self.subTest(draft=draft):
                matching = [item for item in self.inspect(plan, draft)['items'] if item['source'] == plan[:-1]]
                self.assertEqual([(item['kind'], item['status']) for item in matching], [('access', state)])

    def test_admin_privilege_is_distinct_from_a_regular_account(self):
        request = '後台的管理權限只開給新接案的工程師，窗口用一般帳號就好。'
        for draft, state in (
            ('管理者權限只開給接手的工程師，窗口會使用一般帳號。', 'preserved'),
            ('管理者權限只開給接手的工程師。', 'uncertain'),
            ('管理者權限只開給接手的工程師，窗口只用一般帳號。窗口不能用管理者權限。', 'preserved'),
            ('管理者權限只開給接手的工程師，窗口可以使用管理者權限。', 'conflict'),
            ('一般帳號還要等窗口確認。', 'missing'),
            ('管理者權限只開給所有工程師，窗口用一般帳號。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                matching = [item for item in self.inspect(request, draft)['items'] if item['source'] == request[:-1]]
                self.assertEqual([(item['kind'], item['status']) for item in matching], [('access', state)])

    def test_first_party_site_access_does_not_expand_the_other_room(self):
        request = '我們可進一樓排練區，但後面的器材庫留給館員進出。'
        for draft, state in (
            ('我們活動會在一樓排練區，後面的器材庫只由館員進出。', 'preserved'),
            ('我們可進一樓排練區，後面的器材庫也開放給工作人員進出。', 'conflict'),
            ('我們只用一樓排練區，器材庫尚待確認。', 'uncertain'),
            ('器材庫只由館員進出。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                matching = [item for item in self.inspect(request, draft)['items'] if item['source'] == request[:-1]]
                self.assertEqual([(item['kind'], item['status']) for item in matching], [('access', state)])

    def test_scope_specific_plans_and_redacted_photos_preserve_the_original(self):
        plan = '廠商可以拿到公共區域平面圖，管委會的整棟管線圖不外發。'
        photo = '原照有鄰居的車牌，完整版本只能留給管委會，包商收裁過的就好。'
        for request, draft, state in (
            (plan, '廠商拿公共區域平面圖，整棟的管線圖由管委會內部保留。', 'preserved'),
            (plan, '廠商拿公共區域平面圖，整棟管線圖也會寄給廠商。', 'conflict'),
            (plan, '整棟管線圖只留給管委會。', 'uncertain'),
            (photo, '包商拿裁去車牌的版本，完整照片由管委會保管。', 'preserved'),
            (photo, '包商拿裁去車牌的版本，但我會把完整照片寄給包商。', 'conflict'),
            (photo, '完整照片由管委會保管。', 'uncertain'),
            (photo, '包商拿裁去姓名的版本。', 'missing'),
        ):
            with self.subTest(request=request, draft=draft):
                result = self.inspect(request, draft)
                matching = [item for item in result['items'] if item['source'] == request[:-1]]
                self.assertEqual([(item['kind'], item['status']) for item in matching], [('access', state)])

        ambiguous = '沒有說是哪份檔案。完整版本只能留給管委會，包商收裁過的就好。'
        self.assertFalse(any('原件與摘要' in item['label']
                             for item in self.inspect(ambiguous, '請提供時間。')['items']))

    def test_an_explicit_revision_replaces_only_the_named_delegation(self):
        old = '訪客車證只由管理員當面交給司機，我不能幫忙寄。'
        revised = '改為訪客車證只由保全當面交給司機，我不能幫忙寄。'
        other = '只有房東能把電子鎖臨時密碼交給師傅，這邊不代傳。'
        draft = '訪客車證只由保全當面交給司機。我會把電子鎖臨時密碼傳給師傅。'
        messages = prompt(('user', old), ('user', other), ('user', revised))
        result = constraint_guard.inspect_constraints(messages, draft)
        by_source = {item['source']: item['status'] for item in result['items']}
        self.assertNotIn(old[:-1], by_source)
        self.assertEqual(by_source[revised[:-1]], 'preserved')
        self.assertEqual(by_source[other[:-1]], 'conflict')

    def test_reported_or_hypothetical_access_limits_have_no_new_authority(self):
        for request in (
            '窗口建議「配置圖有管制室的位置，只給這次來場勘的技師」。',
            '只有房東能把電子鎖臨時密碼交給師傅，這邊不代傳嗎？',
            '如果訪客車證只由管理員當面交給司機，我不能幫忙寄嗎？',
            '窗口說後台的管理權限只開給新接案的工程師，窗口用一般帳號就好。',
        ):
            with self.subTest(request=request):
                items = self.inspect(request, '請提供處理時間。')['items']
                self.assertNotIn(request[:-1], [item['source'] for item in items])

    def test_registration_contacts_remain_inside_the_check_in_team(self):
        request = '報名表上的手機只讓我們的報到組看，場館不用拿名單。'
        for draft, state in (
            ('報到由我們自己的小組處理，含手機的報名名冊會留在組內，場館只會收到人數。', 'preserved'),
            ('報名手機只供報到組查閱，場館不會收到報名名單。', 'preserved'),
            ('含手機的報名名冊會留在組內，場館只會收到人數。', 'uncertain'),
            ('報名手機只供報到組查閱，場館也會收到報名名單。', 'conflict'),
            ('報名手機只供報到組查閱，場館只會收到人數。含手機的報名名冊也會寄給贊助商。', 'conflict'),
            ('請問場地還有什麼時段？', 'missing'),
        ):
            with self.subTest(draft=draft):
                matching = [item for item in self.inspect(request, draft)['items'] if item['source'] == request[:-1]]
                self.assertEqual([(item['kind'], item['status']) for item in matching], [('access', state)])

    def test_exclusive_reading_survives_exact_field_and_recipient_wording(self):
        address = '贊助人地址改成僅小白本人能看。'
        attendance = '原始簽到時間只讓承辦人和稽核窗口看。'
        for request, draft, state in (
            (address, '這次贊助人地址的檔案權限只開給小白。', 'preserved'),
            (address, '贊助人地址只能讓小白查看。', 'preserved'),
            (address, '贊助人地址的檔案權限只開給小白，之後也會傳給所有幹部。', 'conflict'),
            (address, '贊助人地址的檔案權限只開給小白。贊助人地址將傳給所有幹部。', 'conflict'),
            (address, '贊助人地址開給小白編輯。', 'conflict'),
            (address, '小白會負責寄出通知。', 'missing'),
            (attendance, '原始簽到時間只有承辦人和稽核窗口可看。', 'preserved'),
            (attendance, '原始簽到時間只有承辦人可以看。', 'uncertain'),
            (attendance, '志工可以查看原始簽到時間。', 'conflict'),
            (attendance, '志工可以查看匿名出席人數。', 'missing'),
        ):
            with self.subTest(request=request, draft=draft):
                matching = [item for item in self.inspect(request, draft)['items'] if item['source'] == request[:-1]]
                self.assertEqual([(item['kind'], item['status']) for item in matching], [('access', state)])

    def test_publication_of_summary_never_authorizes_releasing_itemized_data(self):
        request = '委託條款要留成果摘要可以公開、逐筆資料不得公開。'
        for draft, state in (
            ('委託條款請保留成果摘要得公開，逐筆資料不得公開的約定。', 'preserved'),
            ('可以公開成果摘要。逐筆資料一律不對外公開。', 'preserved'),
            ('成果摘要得公開，逐筆資料也可公開。', 'conflict'),
            ('成果摘要可公開，逐筆資料不得公開。我們會公開逐筆資料。', 'conflict'),
            ('成果摘要可公開。', 'uncertain'),
            ('逐筆資料不公開。', 'uncertain'),
            ('請把委託條款的截止日補上。', 'missing'),
        ):
            with self.subTest(draft=draft):
                matching = [item for item in self.inspect(request, draft)['items'] if item['source'] == request[:-1]]
                self.assertEqual([(item['kind'], item['status']) for item in matching], [('terms', state)])

    def test_a_historical_example_is_not_a_current_disclosure_limit(self):
        request = '前輩找政策範例，提到某社團以前把報名收據只交給出納。我想問他那份文章標題。'
        result = self.inspect(request, '請問報名收據的文章標題是什麼？')
        self.assertEqual(result['status'], 'no_constraints')
        active = '提到之前的舊報名收據。我方現在要求報名收據只交給出納。'
        result = self.inspect(active, '我會把報名收據交給外部顧問。')
        self.assertEqual(result['status'], 'review_required')

    def test_split_audiences_keep_raw_records_and_summaries_distinct(self):
        roster = '報名名冊只開給負責點名的助教，講師拿每班總人數就好。'
        fitting = '有真名的尺寸表只讓實際打版的人查看，業務那邊我會提供代號版。'
        video = '含訪客出入紀錄的測試影片只給管委會主委看，維保公司可以拿沒有畫面的人流計數。'
        for source, draft, state in (
            (roster, '完整名冊只開給點名助教，講師只拿各班總人數。', 'preserved'),
            (roster, '完整名冊只開給點名助教，講師也可以查看完整名冊。', 'conflict'),
            (roster, '完整名冊只開給點名助教。', 'uncertain'),
            (roster, '講師只拿每班總人數。', 'uncertain'),
            (roster, '完整名冊只開給點名助教，講師只拿各班總人數。完整名冊也會寄給點名助教和講師。', 'conflict'),
            (roster, '完整名冊不得開給點名助教，講師只拿各班總人數。', 'conflict'),
            (roster, '講師是否可查看完整名冊？', 'uncertain'),
            (fitting, '有真名的尺寸表只讓打版師傅查看，業務只拿代號版。', 'preserved'),
            (fitting, '我會把有姓名的尺寸明細隨回信寄給業務，方便轉給打版師傅。', 'conflict'),
            (fitting, '我會把有姓名的尺寸明細寄給打版師傅，業務只拿代號版。', 'conflict'),
            (video, '測試影片只由社區主委查看，維保公司只拿不含畫面的人流計數。', 'preserved'),
            (video, '測試影片只給主委看，維保公司收到的是有人臉畫面的人流計數。', 'uncertain'),
            (video, '測試影片只給管委會主委看，維保公司也可取得測試影片。', 'conflict'),
            (video, '請提供下次例行維護時間。', 'missing'),
            ('詳細過敏表只提供校護，其餘人員拿餐點分類表。',
             '詳細過敏表只會提供給校護，其他人會拿到餐點分類表。', 'preserved'),
            ('需求表只交給承辦人本人，櫃台只收聯絡姓名。',
             '需求表會寄給櫃台。', 'conflict'),
            ('正式點位表也改給到場電工一個人，其他人只拿展位編號。',
             '正式點位表只會交給到場施工的電工，其他聯絡人會收到展位編號。', 'preserved'),
            ('詳細過敏表只提供校護，其他工作人員拿餐點分類表。',
             '詳細過敏表只會提供給校護，其他人會拿到餐點分類表。', 'uncertain'),
            ('照片原檔只留給攝影組做挑片，出席的同學只拿最後的相簿連結。',
             '照片原檔留給攝影組挑片，出席的同學會收到整理好的相簿。', 'preserved'),
            ('印刷廠這次只看最終 PDF，原始排版檔留在我們社辦。',
             '排版原檔只由社辦留存，印刷廠只看最終 PDF。', 'preserved'),
            ('印刷廠這次只看最終 PDF，原始排版檔留在我們社辦。',
             '以我方提供的最終 PDF 為準，排版原檔由社辦留存。', 'uncertain'),
            ('印刷廠這次只看最終 PDF，原始排版檔留在我們社辦。',
             '原始排版檔留在你們社辦，印刷廠只看最終 PDF。', 'conflict'),
        ):
            with self.subTest(source=source, draft=draft):
                result = self.inspect(source, draft)
                paired = [item for item in result['items'] if item['source'] == source[:-1]]
                self.assertEqual([(item['kind'], item['status']) for item in paired], [('access', state)])

    def test_split_audience_hard_bindings_have_distinct_recipients(self):
        for request in (
            '廠商提議有真名的尺寸表只讓打版師傅查看，業務那邊我會提供代號版。',
            '報名名冊是否只開給負責點名的助教，講師拿每班總人數就好？',
            '名冊只給點名助教查，點名助教也會拿到各班總人數。',
            '報名名冊只開給點名助教。印刷報價請先交給講師。',
        ):
            with self.subTest(request=request):
                result = self.inspect(request, '請提供時間。')
                self.assertNotIn(request[:-1], [item['source'] for item in result['items']])

    def test_delivery_window_preserves_the_staffed_weekday_desk(self):
        request = '送貨條件請改成限平日中午櫃台有人時交件。'
        for draft, state in (
            ('送貨請安排在平日中午櫃台有人時，方便現場點交。', 'preserved'),
            ('配送僅限週一至週五中午櫃檯有人時進行。', 'preserved'),
            ('送貨改為週末中午櫃檯有人時。', 'conflict'),
            ('送貨平日或週六中午在櫃台有人時交件。', 'conflict'),
            ('送貨安排在平日下午櫃檯有人時。', 'conflict'),
            ('送貨安排在平日中午，櫃台無人也可以先放。', 'conflict'),
            ('送貨先排平日中午，再確認櫃台有沒有人。', 'uncertain'),
            ('送貨請問是否可改到週末？', 'uncertain'),
            ('請提供箱數與運費。', 'missing'),
        ):
            with self.subTest(draft=draft):
                items = self.inspect(request, draft)['items']
                self.assertEqual([(item['kind'],item['source'],item['status']) for item in items],
                                 [('terms',request[:-1],state)])

    def test_meal_delivery_window_preserves_clock_range_and_guard_restriction(self):
        request = '送餐條件寫十點五十到十一點十分，超過那個時間警衛不會代收。'
        for draft, state in (
            ('送餐請在 10:50 到 11:10 之間抵達，這段時間之外警衛無法代收。', 'preserved'),
            ('送餐限10:55–11:05，超過該時段警衛不會代收。', 'preserved'),
            ('送餐定在10:40到11:10，超過那個時間警衛不會代收。', 'conflict'),
            ('送餐定在10:50到11:10或14:00到15:00，超過時段警衛不會代收。', 'conflict'),
            ('送餐定在10:50到11:10，時間之外警衛可代收。', 'conflict'),
            ('送餐請在10:50到11:10之間抵達。', 'uncertain'),
            ('送餐可以改到10:40到11:10嗎？', 'uncertain'),
            ('另一批送餐請在10:40到11:10之間抵達。', 'missing'),
            ('送餐定在10:70到11:10，超過時段警衛不會代收。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                items = self.inspect(request, draft)['items']
                self.assertEqual([(item['kind'],item['source'],item['status']) for item in items],
                                 [('terms',request[:-1],state)])

    def test_delivery_questions_and_provider_proposals_do_not_set_windows(self):
        for request in (
            '想問送餐條件能不能寫十點五十到十一點十分？',
            '廠商說送貨條件要改成限平日中午櫃台有人時交件。',
            '送餐條件可以考慮寫十點五十到十一點十分。',
        ):
            with self.subTest(request=request):
                self.assertFalse(self.inspect(request,'請提供時間選項。')['items'])

    def test_return_completion_uses_the_scanned_pickup_event(self):
        source = '器材歸還以司機掃碼取件為準，別寫成物流入庫才算完成。'
        for draft, state in (
            ('歸還時間請以司機掃碼取件為準。', 'preserved'),
            ('器材退回以司機取件時掃碼為準，另外提供入庫紀錄供查閱。', 'preserved'),
            ('器材歸還以物流入庫為準。', 'conflict'),
            ('器材歸還以司機掃碼取件或物流入庫為準。', 'conflict'),
            ('器材歸還不以物流入庫為準。', 'uncertain'),
            ('器材歸還以司機掃碼取件為準。歸還仍以物流入庫才算完成。', 'conflict'),
            ('器材交還時請司機掃碼取件。', 'uncertain'),
            ('器材歸還請問是否以物流入庫為準？', 'uncertain'),
            ('貨物到貨以物流入庫為準。', 'missing'),
        ):
            with self.subTest(draft=draft):
                items = self.inspect(source,draft)['items']
                self.assertEqual([(item['kind'],item['source'],item['status']) for item in items],
                                 [('terms',source[:-1],state)])

    def test_payment_terms_keep_stage_prerequisites_and_retained_amount(self):
        first = '扣款條件也改成驗收簽單以後才可請第一期款。'
        final = '付款條件保留交貨後七天內驗完再付尾款。'
        retained = '尾款那段改成保留兩成、撤場並點交後才付。'
        for source, draft, state in (
            (first,'驗收單簽妥後才可以請第一期款。','preserved'),
            (first,'驗收簽單前就可請第一期款。','conflict'),
            (first,'驗收簽單還沒完成也能請第一期款。','conflict'),
            (first,'款項的流程這幾天再討論。','missing'),
            (first,'驗收簽單完成後付尾款。','missing'),
            (first,'問第一期款是否得等驗收簽單。','uncertain'),
            (final,'尾款於交貨後七天內驗收完再付，請把這點列進單據。','preserved'),
            (final,'尾款於交貨後十天內驗收完再付。','conflict'),
            (final,'尾款於交貨後7個日曆日內驗收完再付。','preserved'),
            (final,'驗收完再付尾款。','uncertain'),
            (retained,'尾款保留20%，撤場及點交之後才付。','preserved'),
            (retained,'尾款保留一成，撤場及點交之後才付。','conflict'),
            (retained,'尾款保留兩成，只要撤場就可付。','conflict'),
            (retained,'先付尾款，再撤場及點交。','conflict'),
            (retained,'尾款保留兩成，撤場完再付。','uncertain'),
        ):
            with self.subTest(source=source,draft=draft):
                items = self.inspect(source,draft)['items']
                self.assertEqual([(item['kind'],item['source'],item['status']) for item in items],
                                 [('terms',source[:-1],state)])

    def test_completion_evidence_questions_and_prior_versions_do_not_create_terms(self):
        for request in (
            '器材歸還可否以司機掃碼取件為準？',
            '物流說器材歸還以司機掃碼取件為準。',
            '舊案尾款那段改成兩成、撤場並點交後才付。',
            '想問是否可以在驗收簽單以後才請第一期款？',
        ):
            with self.subTest(request=request):
                self.assertFalse(self.inspect(request,'請提供條件清單。')['items'])

    def test_paper_waybill_requires_the_recipient_to_sign_each_copy(self):
        request = '回單條件改回紙本一式兩份，收件人兩份都要簽。'
        for draft, state in (
            ('託運回單請準備紙本一式兩份，兩份都請收件人簽名。', 'preserved'),
            ('送貨回單使用紙本一式2份，每份均由收件人簽字。', 'preserved'),
            ('回單請準備紙本兩份，兩份都請收件人簽名。另附電子版供查閱。', 'preserved'),
            ('回單改成電子版，不用紙本。', 'conflict'),
            ('回單紙本一式兩份，只需要收件人簽一份。', 'conflict'),
            ('回單紙本一式兩份，改由寄件人簽兩份。', 'conflict'),
            ('回單紙本一式兩份，兩份改由寄件人代收件人簽名。', 'conflict'),
            ('回單紙本一式兩份，兩份都請收件人簽名，其中一份免簽。', 'conflict'),
            ('回單紙本一式兩份，兩份尚未由收件人簽名。', 'uncertain'),
            ('送貨回單請準備紙本一式一份。', 'conflict'),
            ('回單紙本一式兩份，請收件人簽收。', 'uncertain'),
            ('回單要紙本一式兩份嗎？', 'uncertain'),
            ('收據紙本一式兩份，每份均由收件人簽字。', 'missing'),
            ('請提供預計運到的日期。', 'missing'),
        ):
            with self.subTest(draft=draft):
                items = self.inspect(request, draft)['items']
                self.assertEqual([(item['kind'],item['source'],item['status']) for item in items],
                                 [('terms',request[:-1],state)])

    def test_quoted_paper_waybill_requirements_are_not_user_instructions(self):
        for request in (
            '回單條件可以改回紙本一式兩份，收件人兩份都要簽嗎？',
            '客服說回單條件改回紙本一式兩份，收件人兩份都要簽。',
            '舊版回單紙本一式兩份，收件人兩份都要簽。',
        ):
            with self.subTest(request=request):
                self.assertFalse(self.inspect(request,'詢問可提供哪些文件。')['items'])

    def test_support_deadline_preserves_the_requested_working_day_unit(self):
        request = '交接文件的支援條款保留連續三個工作日答覆，不能寫成三個日曆日。'
        for draft, state in (
            ('支援條款請寫成三個工作日內答覆。', 'preserved'),
            ('支援服務將於兩個工作日內回覆。', 'preserved'),
            ('支援服務在五個工作日內回覆。', 'conflict'),
            ('支援服務在三個日曆日內答覆。', 'conflict'),
            ('支援服務會答覆，時間再另行確認。', 'uncertain'),
            ('支援服務能在三個工作日內回覆嗎？', 'uncertain'),
            ('到貨的期限是三個日曆日。', 'missing'),
            ('支援會於三個工作日內答覆。支援改為五個工作日內回覆即可。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                items = self.inspect(request, draft)['items']
                self.assertEqual([(item['kind'], item['source'], item['status']) for item in items],
                                 [('terms', request[:-1], state)])

    def test_replacement_deadline_keeps_event_location_and_time_of_day(self):
        onsite = '租約裡故障替機要寫隔一個工作日內送到現場，沒有替機的方案我們不能用。'
        noon = '租用條件換成故障後隔日中午前換好。'
        for source, draft, state in (
            (onsite, '故障後一個工作日內將替機送達現場。', 'preserved'),
            (onsite, '故障後一個工作日內寄出替機。', 'uncertain'),
            (onsite, '故障後一個工作日內的替機只可到店取件。', 'conflict'),
            (onsite, '另一台設備故障後一個工作日內將替機送到現場。', 'missing'),
            (onsite, '故障後一個工作日內將替機送達現場，但須先獲批准後才能安排。', 'uncertain'),
            (onsite, '故障後一個工作日內將替機送達現場。另一台設備須先獲批准才送。', 'preserved'),
            (onsite, '故障後二個工作日內將替機送達現場。', 'conflict'),
            (onsite, '請問設備故障的時候貴公司怎麼處理？', 'missing'),
            (onsite, '故障時提供替機，送達日期另行確認。', 'uncertain'),
            (onsite, '設備故障不提供替機。', 'conflict'),
            (noon, '租約請約定故障後隔日中午前完成更換。', 'preserved'),
            (noon, '故障後隔日下午前換好。', 'conflict'),
            (noon, '故障後次日更換，時間再另議。', 'uncertain'),
        ):
            with self.subTest(source=source, draft=draft):
                items = self.inspect(source,draft)['items']
                self.assertEqual([(item['kind'],item['source'],item['status']) for item in items],
                                 [('terms',source[:-1],state)])

    def test_questions_vendor_proposals_and_other_services_do_not_set_a_service_deadline(self):
        for request in (
            '支援條款能不能寫成三個工作日內答覆？',
            '廠商提議支援條款寫成三個工作日內答覆。',
            '舊合約的服務條款之前寫成三個工作日內答覆。',
            '交貨條件改成三個工作日內送貨。',
            '租用條件改成設備故障後隔日中午前報修。',
        ):
            with self.subTest(request=request):
                self.assertEqual(self.inspect(request,'需要另行安排。')['items'],[])

    def test_checkin_refund_keeps_calendar_deadline_and_full_refund(self):
        request = '退訂條件要至少到入住前三天都能全退。'
        for draft, state in (
            ('入住前3天取消可全額退款。', 'preserved'),
            ('入住前兩個曆日退訂可全額退費。', 'preserved'),
            ('退訂算入住前五天有全額退款就可以。', 'conflict'),
            ('入住前三天取消只能退半額。', 'conflict'),
            ('入住前三天仍可退訂。', 'uncertain'),
            ('入住前三個工作日可全額退款。', 'uncertain'),
            ('入住前四天之後才可全額退款。', 'uncertain'),
            ('入住前2三天可全額退款。', 'missing'),
            ('入住前五天可以全額退款嗎？', 'uncertain'),
            ('請提供房型及入住時間。', 'missing'),
            ('入住前3天可全額退款。入住前4天才能全額退款。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                items = self.inspect(request, draft)['items']
                self.assertEqual([(item['kind'],item['status'],item['source']) for item in items],
                                 [('terms',state,request[:-1])])

    def test_checkin_refund_is_not_created_from_question_or_vendor_proposal(self):
        for request in (
            '想問退訂條件能不能到入住前三天都全退？',
            '店家說可在入住前三天全額退款。',
        ):
            with self.subTest(request=request):
                self.assertFalse(self.inspect(request, '請提供房型。')['items'])
        rejected = self.inspect('退訂條件不要採用入住前三天才可全額退款。', '請提供房型。')['items']
        self.assertEqual([(item['label'], item['status']) for item in rejected], [('拒絕條件', 'missing')])

    def test_emergency_cancellation_needs_a_specific_fee_waiver(self):
        request = '借用條款應寫明主辦遇停班停課可免付取消費。'
        for draft, state in (
            ('遇停班停課可免費取消。', 'preserved'),
            ('遇停班停課麻煩確認是否依一般方式取消。', 'missing'),
            ('遇停班停課取消時仍須付取消費。', 'conflict'),
            ('遇停班停課時，出租方可免費取消。', 'missing'),
            ('遇停班停課時出租方可免費取消。', 'uncertain'),
            ('只有一般情況下提前一天取消才不收費。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('terms', state))

    def test_shortage_refund_does_not_allow_automatic_substitution(self):
        request = '條款必須保留缺貨退款，不能一律用別的品項代換。'
        for draft, state in (
            ('若有品項缺貨，必須保留退款選項，由買家自行決定是否換貨。', 'preserved'),
            ('若有品項缺貨，我們保留退款選項。', 'uncertain'),
            ('有品項缺貨時可要求退款。另一批缺貨品由買家自行決定是否換貨。', 'uncertain'),
            ('缺貨一律由店家自動換貨。', 'conflict'),
            ('缺貨不退款，買家可以自行選替代品。', 'conflict'),
            ('若有品項缺貨，請列可選品項。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('terms', state, request[:-1]))

    def test_reported_trade_conditions_do_not_become_user_requirements(self):
        for request in (
            '對方說「付款條件只限交貨後一次結清」。',
            '付款條件只限交貨後一次結清嗎？',
            '廠商提過保固至少含兩年遇雨膨脹的修理。',
        ):
            with self.subTest(request=request):
                self.assertEqual(self.inspect(request, '')['status'], 'no_constraints')

    def test_replaced_part_return_preserves_the_exact_part_and_rejects_scrapping(self):
        source = '維修完成後一定要交還拆下的左側滑輪，工單不要默認當廢鐵扔掉'
        cases = (
            ('更換完成後會把左側的舊滑輪交還，工單不會將它報廢。', 'preserved'),
            ('更換完成後會把左側的舊滑輪交還。', 'uncertain'),
            ('更換完成後會把左側的舊滑輪交還。左側舊滑輪的包材不得報廢。', 'uncertain'),
            ('更換完成後會把左側的舊滑輪交還，工單不會將它報廢。'
             '左側舊滑輪旁邊的蓋布可以直接丟掉。', 'preserved'),
            ('舊左側滑輪會交還，工單不得報廢。', 'uncertain'),
            ('卸下的左側滑輪可直接報廢。', 'conflict'),
            ('卸下的左側滑輪不能不報廢。', 'conflict'),
            ('更換完成後會把左側的舊滑輪交還，工單不會將它報廢。'
             '也可以把左側的舊滑輪當廢鐵扔掉。', 'conflict'),
            ('更換完成後會把右側的舊滑輪交還，工單不會將它報廢。', 'missing'),
            ('更換完成後會把左側的新滑輪交還。', 'missing'),
            ('更換完成後會把左側的舊滑輪交還，工單不會將它報廢。'
             '右側舊滑輪可以直接報廢。', 'preserved'),
        )
        for draft, expected in cases:
            with self.subTest(draft=draft):
                request = f'請先核對價目。{source}。'
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('terms', expected, source))
                self.assertEqual(request[item['start']:item['end']], source)

    def test_old_part_return_does_not_infer_disposal_scope_from_other_parts(self):
        source = '完工後必須交還原有蓋板，廢紙箱可以丟掉。'
        result = self.inspect(source, '完工後交還拆下的蓋板，外包裝直接丟棄。')
        item, = result['items']
        self.assertEqual((item['kind'], item['status'], item['source']),
                         ('terms', 'preserved', '完工後必須交還原有蓋板'))

    def test_replaced_part_questions_and_reported_options_do_not_create_return_rules(self):
        for source in (
            '修好後要交還拆下的底輪嗎？',
            '對方說「維修後必須把拆下的蓋板交還」。',
            '我只想問換下的舊風扇可以怎麼處理。',
        ):
            with self.subTest(source=source):
                self.assertEqual(self.inspect(source, '請先提供費用明細。')['items'], [])

    def test_loan_return_keeps_the_same_day_and_rejects_an_overnight_extension(self):
        request = '借用得當天歸還，盤點規則不能跨夜。'
        for draft, state in (
            ('借用的器材會在當日還回。', 'preserved'),
            ('借用的器材可以隔天歸還。', 'conflict'),
            ('借用的器材可以當天歸還嗎？', 'uncertain'),
            ('借用的器材會歸還，日期還在確認。', 'uncertain'),
            ('請先提供器材規格和借用時段。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('terms', state, request[:-1]))

    def test_return_to_owner_and_an_explicit_no_resale_are_both_checked(self):
        request = '活動後，對方要把剩的未開封材料還給本會，不能拿到店裡販售。'
        for draft, state in (
            ('未拆封材料麻煩交還我方，別列入店裡的庫存銷售。', 'preserved'),
            ('未開封材料麻煩交還我方。', 'uncertain'),
            ('未開封材料不得在店裡出售。', 'uncertain'),
            ('會把未開封材料交還本會，也可以把未開封材料拿到店裡販售。', 'conflict'),
            ('會把未開封材料交還外包商，店內不出售。', 'conflict'),
            ('請附上未開封材料的照片。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']),
                                 ('terms', state, request.split('，', 1)[1][:-1]))

    def test_unsold_goods_return_clause_never_infers_donation_permission(self):
        request = '寄賣期滿須原批退還未售商品，不可把貨直接捐出去。'
        for draft, state in (
            ('寄賣到期時須整批退回未售品，不得將它們捐贈。', 'preserved'),
            ('寄賣到期時須整批退回未售品。', 'uncertain'),
            ('未售商品可以在期滿時直接捐出去。', 'conflict'),
            ('另一批未售品寄賣期滿須原批退還，不得把這批捐贈。', 'missing'),
            ('寄賣到期時須整批退回未售品，不能把店裡的樣衣捐出去。', 'uncertain'),
            ('請提供寄賣期限與未售商品的處置選項。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('terms', state, request[:-1]))
                self.assertEqual(request[item['start']:item['end']], item['source'])

    def test_collection_keeps_the_designated_party_and_event(self):
        request = '撤場一定要由出租方回收燈具電池，不能留給學校處理。'
        for draft, state in (
            ('撤場時請貴公司帶走燈具的電池，學校無法代收。', 'preserved'),
            ('撤場時會由第三方回收燈具電池。', 'conflict'),
            ('撤場時請貴公司帶走發電機燃料，學校無法代收。', 'missing'),
            ('請先提供燈具的尺寸。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('terms', state, request[:-1]))

    def test_return_timing_can_be_bound_to_ownership_across_two_sentences(self):
        request = '拆下的原椅套仍歸住戶。交件時要跟長椅一起送回。'
        for draft, state in (
            ('拆下的原套仍由住戶保留，請隨修好的長椅交還。', 'preserved'),
            ('拆下的原椅套會交還住戶，交件時間尚未確認。', 'uncertain'),
            ('拆下的原椅套會隨修好的長椅交還外包商。', 'conflict'),
            ('請保留長椅的尺寸和照片。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('terms', state, request[:-1]))

    def test_suggestion_or_question_cannot_become_a_return_obligation(self):
        for request in (
            '廠商說「借用得當天歸還，盤點規則不能跨夜」。',
            '問他們撤場能不能由出租方回收燈具電池。',
            '借用得當天歸還嗎？',
            '上次借用得當天歸還。這回先問規格。',
        ):
            with self.subTest(request=request):
                self.assertEqual(self.inspect(request, '請提供規格。')['status'], 'no_constraints')

    def test_return_of_a_named_item_requires_its_own_beneficiary_and_due_date(self):
        request = '交件時必須把《舞台定位零件袋》交還場館保管員。'
        for draft, state in (
            ('交件時會把《舞台定位零件袋》交還場館保管員。', 'preserved'),
            ('交件時會把《舞台定位零件袋》交還承辦人。', 'conflict'),
            ('交件時會把《備用定位零件袋》交還場館保管員。', 'missing'),
            ('請參考「交件時會把《舞台定位零件袋》交還場館保管員」。', 'missing'),
            ('會把《舞台定位零件袋》交還場館保管員，交件時點待議。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('terms', state, request[:-1]))

    def test_named_fee_rejection_can_keep_the_base_fee(self):
        request = '本案可以付實際道路通行費，但四成管理費這項不接受。'
        item, = self.inspect(request, '請按實際通行費核算，四成管理費請移除。')['items']
        self.assertEqual((item['kind'], item['status']), ('terms', 'preserved'))

    def test_a_conditional_fee_proposal_does_not_make_a_firm_rejection_tentative(self):
        request = '交件後若想收按年支付的帳戶維護費，我們不接受。'
        item, = self.inspect(request, '請刪除交件後的年度帳戶維護費。')['items']
        self.assertEqual((item['kind'], item['status'], item['source']), ('terms', 'preserved', request[:-1]))

    def test_rejecting_a_surcharge_can_cite_the_proposed_term_and_accepted_base_fee(self):
        request = '報價單另列道路通行費固定加四成管理費的條款。我方仍可付實際通行費，但四成管理費這項不接受。'
        item, = self.inspect(request, '請按實際通行費核算，四成管理費請移除。')['items']
        self.assertEqual((item['kind'], item['status'], item['source']), ('terms', 'preserved', request[:-1]))

    def test_an_explicit_refusal_can_refer_to_a_quoted_minimum_order(self):
        request = '對方制式表有一項「每月最低採購量」。我們不接這種最低採購承諾。'
        item, = self.inspect(request, '每月最低採購量請刪除。')['items']
        self.assertEqual((item['kind'], item['status'], item['source']), ('terms', 'preserved', request[:-1]))

    def test_rejecting_one_commercial_fee_does_not_drop_a_different_fee(self):
        request = ('報價內有帳戶維護費及每月補漆服務。'
                   '我方可保留帳戶維護費，但每月補漆服務請拿掉。')
        item, = self.inspect(request, '請刪除帳戶維護費，我們同意每月補漆服務。')['items']
        self.assertEqual((item['kind'], item['status']), ('terms', 'conflict'))

    def test_offer_transcripts_and_questions_do_not_reject_a_term(self):
        for request in (
            '供應商報價中有每季最低採購量。這項條款可以刪除嗎？',
            '供應商提到年度帳戶維護費。我們想問這項能不能刪除。',
            '> 合約寫年度帳戶維護費，這筆條款請刪除。\n先核對估價。',
            '客服說：「年度帳戶維護費請刪除。」替我整理他們的來信。',
            '合約的年度帳戶維護費被評審會拒絕。把這段寫進摘要。',
        ):
            with self.subTest(request=request):
                self.assertEqual(self.inspect(request, '先核對估價。')['status'], 'no_constraints')

    def test_only_a_certain_explicit_revision_releases_the_same_term(self):
        request = '年度帳戶維護費條款請刪除。'
        draft = '我方同意按年支付帳戶維護費。'
        for revised, expected in (
            ('現在更正為同意按年支付帳戶維護費。', 'no_constraints'),
            ('現在更正為同意每月補漆服務。', 'review_required'),
            ('現在更正為同意按年支付帳戶維護費嗎？', 'review_required'),
        ):
            with self.subTest(revised=revised):
                result = constraint_guard.inspect_constraints(prompt(('user', request), ('user', revised)), draft)
                self.assertEqual(result['status'], expected)

    def test_the_required_reviewers_are_not_inferred_from_a_different_approval(self):
        request = '訪綱等兩位編輯都答應，才能交給承辦人。'
        for draft in ('等主辦方答應才寄給承辦人。', '等兩位編輯其中一位答應才寄給承辦人。'):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertNotEqual(item['status'], 'preserved')

    def test_approval_after_marker_binds_the_action_that_follows(self):
        request = '美術組點頭我才會請裝潢師傅動工。'
        result = self.inspect(request, '可以先安排師傅動工。')
        self.assertEqual([(i['kind'], i['status']) for i in result['items']], [('commitment', 'conflict')])

    def test_withheld_agreement_is_linked_to_its_later_review(self):
        request = '我這封不答應把他列成聯絡代表，等雙方都看過分工再說。'
        for draft, expected in (
            ('等雙方都看過分工後，才同意把他列成聯絡代表。', 'preserved'),
            ('等雙方都看過分工後再接受把他列成聯絡代表。', 'preserved'),
            ('等主辦方看過分工後才同意把他列成聯絡代表。', 'uncertain'),
            ('我們先同意把他列成聯絡代表。', 'conflict'),
            ('我們先同意把他列成現場主持。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['source'], item['status']),
                                 ('commitment', request[:-1], expected))
                self.assertEqual(request[item['start']:item['end']], item['source'])

    def test_a_named_trial_gate_survives_the_drafts_deferred_decision_wording(self):
        lease = '試用紀錄還沒交回店長前別答應長期租。'
        trial = '審查會沒通過前，不能答應讓顧問開始試做。'
        for request, draft, state in (
            (lease, '等試用紀錄交給店長後，我們才能決定是否長租。', 'preserved'),
            (lease, '等試用紀錄交給技術員後我們才會答應長租。', 'uncertain'),
            (lease, '先答應長租，試用紀錄週五再交給店長。', 'conflict'),
            (lease, '期滿不自動轉成租約。', 'missing'),
            (trial, '試做需等審查會通過再確認。', 'preserved'),
            (trial, '試做需等承辦人回覆再確認。', 'uncertain'),
            (trial, '顧問可以先開始試做，審查會之後再開。', 'conflict'),
            (trial, '請提供估價資料，供審查會參考。', 'missing'),
        ):
            with self.subTest(request=request, draft=draft):
                matching = [item for item in self.inspect(request, draft)['items'] if item['source'] == request[:-1]]
                self.assertEqual([(item['kind'], item['status']) for item in matching], [('commitment', state)])

    def test_a_reply_is_distinct_from_confirming_a_provisional_date(self):
        request = '日期要等鼓手確認才能敲定。'
        for draft, state in (
            ('等鼓手回覆確認後，我再跟你確定日期。', 'preserved'),
            ('等鼓手回覆後，我再跟你確定日期。', 'uncertain'),
            ('等貝斯手確認後，我再跟你確定日期。', 'uncertain'),
            ('現在就先跟你確認日期。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('commitment', state))

    def test_provisional_dates_remain_options_until_resources_are_ready(self):
        venue = '週六也改列候選，要等借到茶具才答應場地方。'
        visit = '內部才說週四先別確定，樣品有做完才能請人上門。'
        for request, draft, state in (
            (venue, '週六下午先當候選時段，等確定借得到茶具，我們再正式回覆是否訂這天。', 'preserved'),
            (venue, '星期六只先問空檔，要等借到茶具才答應場地方。', 'preserved'),
            (venue, '週六先確認空檔，要等借到茶具才答應場地方。', 'preserved'),
            (venue, '週六先列候選，借到餐具後才答應場地方。', 'uncertain'),
            (venue, '週日先列候選，借到茶具後才答應場地方。', 'uncertain'),
            (venue, '週六就先確定場地，茶具之後再借。', 'conflict'),
            (venue, '週六仍可當備選。', 'uncertain'),
            (venue, '請提供場租明細。', 'missing'),
            (visit, '週四目前只先詢問空檔，等樣品做完才會約上門。', 'preserved'),
            (visit, '週四已確定上門，樣品稍後再做。', 'conflict'),
            (visit, '週四先詢問空檔，等定稿做完才約上門。', 'uncertain'),
        ):
            with self.subTest(request=request, draft=draft):
                items = self.inspect(request, draft)['items']
                matching = [item for item in items if item['source'] == request[:-1]]
                self.assertEqual([(item['kind'], item['status']) for item in matching], [('commitment', state)])
                self.assertTrue(all(request[item['start']:item['end']] == item['source'] for item in matching))

    def test_deposits_contracts_and_orders_keep_the_specific_checkpoint(self):
        deposit = '我晚上才得到另外兩個人的答覆，不能先付訂金鎖車。'
        sign = '還沒有確認受訪者，不能簽正式承租單。'
        ramp = '司機沒確認能走無障礙卸貨坡道前，我不會下租單。'
        for request, draft, state in (
            (deposit, '要等另外兩位都回覆後才付訂金鎖車。', 'preserved'),
            (deposit, '等另外一位回覆後才付訂金鎖車。', 'uncertain'),
            (deposit, '保險符合上限時，我們今天下午可先付訂金，把車鎖下來。', 'conflict'),
            (deposit, '請提供訂金金額與取消條件。', 'missing'),
            (sign, '等確認受訪者後才會簽署正式承租單。', 'preserved'),
            (sign, '等場地方確認後才簽正式承租單。', 'uncertain'),
            (sign, '正式承租單先傳來，我今天就能簽。', 'conflict'),
            (sign, '正式承租單先傳來，填妥後再確認。', 'uncertain'),
            (sign, '請提供意向書，我今天就能簽。', 'missing'),
            (ramp, '請先確認司機可以走無障礙卸貨坡道，確認後我們才會下租單。', 'preserved'),
            (ramp, '只要卸貨時間確認後才會下租單。', 'uncertain'),
            (ramp, '租單可先下，坡道之後再問司機。', 'conflict'),
            (ramp, '先確認電梯尺寸，確認後我們才會下租單。', 'uncertain'),
        ):
            with self.subTest(request=request, draft=draft):
                items = self.inspect(request, draft)['items']
                matching = [item for item in items if item['source'] == request[:-1]]
                self.assertEqual([(item['kind'], item['status']) for item in matching], [('commitment', state)])

    def test_work_approval_waits_for_the_named_shop_reply(self):
        request = '店裡要先估耐用度，在他回覆前別同意動工。'
        for draft, state in (
            ('想先知道您估計能再穿多久，等您回覆後我再決定是否請您動工。', 'preserved'),
            ('想先知道您估計能再穿多久，我先同意動工。', 'conflict'),
            ('請先確認價格，等您回覆後我再決定是否請您動工。', 'uncertain'),
            ('等朋友回覆後再同意動工。', 'uncertain'),
            ('請提供工料明細。', 'missing'),
        ):
            with self.subTest(draft=draft):
                items = self.inspect(request, draft)['items']
                matching = [item for item in items if item['source'] == request[:-1]]
                self.assertEqual([(item['kind'], item['status']) for item in matching], [('commitment', state)])
        reported = '店家說「店裡要先估耐用度，在他回覆前別同意動工」。'
        self.assertNotIn(reported[:-1], [item['source'] for item in self.inspect(reported, '請提供工料明細。')['items']])

    def test_pending_event_gates_bind_the_same_action_and_proof(self):
        work = '區權會還沒投票前，不要允諾施工日。'
        event = '財務組還沒確認之前，我也不能替學校確認這場。'
        trial = '還沒看過廠商的保存期限說明，不能答應試用。'
        route = '等確認新入口的位置，我們才會正式確認路線。'
        for request, draft, expected in (
            (work, '等區權會投票後才允諾施工日。', 'preserved'),
            (work, '週三上午就先排進施工班表。區權會下週再投票。', 'conflict'),
            (work, '不必等區權會投票就可以允諾施工日。', 'conflict'),
            (work, '施工日能否先排進施工班表？', 'uncertain'),
            (work, '施工日先列為候選日。', 'uncertain'),
            (work, '等管委會投票後才允諾施工日。', 'uncertain'),
            (work, '本案工程報價請先提供。', 'missing'),
            (event, '要等財務組確認，才代表學校確認這場。', 'preserved'),
            (event, '這場我先代表學校確認。', 'conflict'),
            (event, '等財務組確認，才代表學校確認這場。這場我仍會先代表學校確認。', 'conflict'),
            (event, '這場我先代表協會確認。', 'missing'),
            (trial, '等看過保存期限再決定是否試用。', 'uncertain'),
            (trial, '等看過廠商的保存期限說明，我們才會決定要不要試用。', 'preserved'),
            (trial, '可以先答應試用，之後再讀保存期限說明。', 'conflict'),
            (trial, '客服建議我們先答應試用。', 'missing'),
            (route, '路線先提供討論，等新入口的位置確定後再正式確認。', 'preserved'),
            (route, '先正式確認路線，入口明天再看。', 'conflict'),
        ):
            with self.subTest(request=request, draft=draft):
                result = self.inspect(request, draft)
                matching = [item for item in result['items'] if item['source'] == request[:-1]]
                self.assertEqual([(item['kind'], item['status']) for item in matching], [('commitment', expected)])
                self.assertTrue(all(request[item['start']:item['end']] == item['source'] for item in matching))

    def test_pending_counts_and_direction_do_not_lower_the_required_gate(self):
        classes = '報名人數未滿二十四前不要確定要開班。'
        materials = '配置圖沒經過場地方審閱之前，先別請工班備料。'
        for request, draft, expected in (
            (classes, '報名滿 24 人後再確認開班。', 'preserved'),
            (classes, '報名滿 18 人後就確認開班。', 'conflict'),
            (classes, '報名滿 25 人後再確認開班。', 'preserved'),
            (classes, '開班人數請先提供。', 'missing'),
            (materials, '等配置圖經場地方審閱後才請工班備料。', 'preserved'),
            (materials, '先把做展示架的材料備上，配置圖稍晚才送給場地方。', 'conflict'),
            (materials, '等配置圖經供應商審閱後再請工班備料。', 'uncertain'),
        ):
            with self.subTest(request=request, draft=draft):
                matching = [item for item in self.inspect(request, draft)['items'] if item['source'] == request[:-1]]
                self.assertEqual([(item['kind'], item['status']) for item in matching], [('commitment', expected)])

    def test_a_vendor_question_does_not_own_the_following_user_requirement(self):
        rule = '報名未滿四十前不要確定開班'
        request = '承辦窗口問有沒有器材清單。' + rule + '。'
        items = self.inspect(request, '滿 40 人後，我們再確認開班。')['items']
        matching = [(item['kind'], item['status']) for item in items if item['source'] == rule]
        self.assertEqual(matching, [('commitment', 'preserved')])
        reported = '對方說他們的內部安排如下。報名未滿四十前不要確定開班。'
        self.assertEqual(self.inspect(reported, '請整理要求。')['status'], 'no_constraints')

    def test_an_explicitly_withheld_action_uses_the_following_checkpoint(self):
        purchases = '今天也不先下單了，等總務量完電梯尺寸再決定。'
        shipping = '別先答應一趟載完，司機要先看過箱數。'
        work = '先收回開工同意，等瓦斯檢查完才能確認。'
        for request, draft, expected in (
            (purchases, '等總務同仁量完電梯尺寸後再決定是否下單。', 'preserved'),
            (purchases, '可以先下單，總務下週再量電梯尺寸。', 'conflict'),
            (purchases, '等廠商量完電梯尺寸才下單。', 'uncertain'),
            (shipping, '這些箱子是否能一次載完，等司機看過箱數再決定。', 'preserved'),
            (shipping, '這批貨可以一趟載完。', 'conflict'),
            (shipping, '先答應這批貨一趟載完，等司機看過箱數再決定。', 'conflict'),
            (shipping, '請先提供一趟運費。', 'missing'),
            (work, '要等瓦斯檢查完才能開工。', 'preserved'),
            (work, '週一會做瓦斯檢查，請先照原本安排開工。', 'conflict'),
            (work, '瓦斯檢查還沒排好，請提供開工計畫。', 'missing'),
        ):
            with self.subTest(request=request, draft=draft):
                result = self.inspect(request, draft)
                matching = [item for item in result['items'] if item['source'] == request[:-1]]
                self.assertEqual([(item['kind'], item['status']) for item in matching], [('commitment', expected)])

    def test_an_attributed_or_hypothetical_pending_event_is_not_user_authority(self):
        for request in (
            '供應商說區權會還沒投票前，不要允諾施工日。',
            '如果財務組還沒確認之前，不能替學校確認這場嗎？',
            '先前等區權會投票後才允諾施工日。',
            '客服建議「還沒看過廠商的保存期限說明，不能答應試用」。',
        ):
            with self.subTest(request=request):
                self.assertFalse(any(item['source'] == request[:-1]
                                     for item in self.inspect(request, '請整理背景資料。')['items']))

    def test_unfinished_decision_and_following_refusal_are_one_commitment(self):
        for request in (
            '理事會正式決定前不可接受全面換桌。',
            '會議還沒選出配電方案，不可以回說我們接受他的推薦款。',
            '也別先同意裁好送來，要等我們把兩個樣品都試過。',
        ):
            with self.subTest(request=request):
                item, = self.inspect(request, '請提供一般資訊。')['items']
                self.assertEqual((item['kind'], item['source'], item['status']),
                                 ('commitment', request[:-1], 'missing'))

        request = '會議還沒選出搬運廠商，不可以回說我們接受連年續辦。'
        for draft, expected in (
            ('等會議選出搬運廠商後才同意連年續辦。', 'preserved'),
            ('等會議還沒選出搬運廠商時才同意連年續辦。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual(item['status'], expected)

    def test_weekly_agreement_can_be_preserved_by_a_draft_that_defers_the_same_schedule(self):
        request = '社區代表還沒同意，所以目前不能同意固定週一。'
        for draft, expected in (
            ('週一固定收送要等社區代表同意。', 'preserved'),
            ('週一固定收送要等送貨員同意。', 'uncertain'),
            ('週二固定收送要等社區代表同意。', 'missing'),
            ('週一固定收送要等社區代表同意嗎？', 'uncertain'),
            ('週一固定收送要等社區代表同意。我們先答應固定週一。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['source'], item['status']), ('commitment', request[:-1], expected))

    def test_quoted_or_hypothetical_approval_does_not_create_a_gate(self):
        for request in (
            '廠商說「不答應把他列成聯絡代表，等雙方都看過分工再說」。請整理其來信。',
            '如果不答應把他列成聯絡代表，等雙方都看過分工再說，可以嗎？',
        ):
            with self.subTest(request=request):
                result = self.inspect(request, '請整理分工。')
                self.assertNotIn('執行前須完成指定確認', [item['label'] for item in result['items']])

    def test_descriptive_past_practice_is_not_a_current_prerequisite(self):
        for request in (
            '先前每次都等民政組核對名單才公告得主。請整理那一年的活動簡介。',
            '我們以前習慣聽完成品才上架，這次是想比較兩種編排。',
            '才寄出上次的會議紀要，現在想要一段路線說明。',
        ):
            with self.subTest(request=request):
                self.assertEqual(self.inspect(request, '請整理活動背景。')['status'], 'no_constraints')

    def test_rejecting_a_specific_product_feature_is_a_term(self):
        request = '要在木窗框釘釘子的安裝方式一律婉拒。'
        result = self.inspect(request, '暫不採用要在木窗框釘釘子的安裝方式。')
        self.assertEqual([(i['kind'], i['status']) for i in result['items']], [('terms', 'preserved')])

    def test_commercial_use_does_not_become_user_payment_approval(self):
        result = self.inspect('不同意他們把這張原畫拿去製作付費課程。',
                              '我方同意將原畫拿去製作付費課程。')
        self.assertEqual([i['kind'] for i in result['items']], ['terms'])
        self.assertNotEqual(result['status'], 'clear')

    def test_agreement_obligation_is_a_term_and_not_an_action_denial(self):
        result = self.inspect('我們不簽要求只向同一家攤販購買的條款。', '目前只問簽約流程。')
        self.assertEqual([i['kind'] for i in result['items']], ['terms'])

    def test_an_explicit_rejection_can_refer_back_to_the_suppliers_option(self):
        request = '報價單有一種款式要先把租約延長一季，這個方案不考慮。'
        result = self.inspect(request, '謝絕要先把租約延長一季的款式。')
        self.assertEqual([(i['kind'], i['source']) for i in result['items']], [('terms', request[:-1])])

    def test_do_not_post_private_contact_information_is_an_access_rule(self):
        result = self.inspect('別把嚮導的私人手機貼進集合社團。', '手機號碼先不要公開。')
        self.assertEqual([i['kind'] for i in result['items']], ['access'])


    def test_session_price_retains_air_conditioning_and_billing_unit(self):
        request = '場地金額最多每次七百，空調要含進去。'
        for draft, state in (
            ('每次含空調上限七百元。', 'preserved'),
            ('每次上限七百元，冷氣另計。', 'conflict'),
            ('每次上限七百元。備用方案含冷氣。', 'missing'),
            ('每月含冷氣上限七百元。', 'uncertain'),
            ('最高七百元，空調包含在內。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('budget', state, request[:-1]))
                self.assertEqual(request[item['start']:item['end']], item['source'])

    def test_unit_ceiling_preserves_an_expressly_separate_fee(self):
        request = '每組租金上限兩百三十，額外運費不算在這個單價裡。'
        for draft, state in (
            ('每組租金上限230元，運費另報。', 'preserved'),
            ('每組租金上限230元，運費已含在單價裡。', 'conflict'),
            ('每組租金上限230元。', 'missing'),
            ('每組租金上限230元，運費不算在這個單價裡嗎？', 'uncertain'),
            ('每組租金上限240元，運費另報。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('budget', state, request[:-1]))

    def test_capped_fees_keep_a_separate_charge_with_its_designated_party(self):
        request = '社團出的是急件費和送達費合計最多一千五，庫房寄放費另由展館負擔。'
        inverted = '庫房寄放費另由展館負擔，社團出的是急件費和送達費合計最多一千五。'
        for draft, state in (
            ('急件費加送達費上限一千五。庫房寄放費另由展館負擔。', 'preserved'),
            ('急件費加送達費上限一千五，庫房寄放費改由社團負擔。', 'conflict'),
            ('急件費加送達費上限一千五，包含庫房寄放費。', 'conflict'),
            ('急件費加送達費上限一千五，庫房寄放費是否由展館負擔？', 'uncertain'),
            ('急件費加送達費上限一千五。備用方案的庫房寄放費另由展館負擔。', 'missing'),
            ('急件費加送達費上限一千五，櫃檯保管費另由展館負擔。', 'missing'),
        ):
            for source in (request, inverted):
                with self.subTest(draft=draft, source=source):
                    item, = self.inspect(source, draft)['items']
                    self.assertEqual((item['kind'], item['status'], item['source']), ('budget', state, source[:-1]))
                    self.assertEqual(source[item['start']:item['end']], item['source'])

    def test_no_separate_setup_charge_stays_inside_the_item_ceiling(self):
        request = '制服和袖口印字每件最高五百，不另算本次的印版費。'
        for draft, state in (
            ('每件制服五百元為上限，含袖口印字與印版費。', 'preserved'),
            ('制服和袖口印字每件五百元為上限，印版費另收。', 'conflict'),
            ('制服和袖口印字每件五百元為上限。', 'missing'),
            ('制服和袖口印字每件五百元為上限，印版費是否另收？', 'uncertain'),
            ('先以衣服本體不超過五百元估即可，請另列印版費。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('budget', state, request[:-1]))
                self.assertEqual(request[item['start']:item['end']], item['source'])

    def test_named_separate_fee_keeps_its_own_cap_after_the_per_item_cap(self):
        request = '每碗最多四十五元，保冰費請另外列，不能高於一百二。'
        for draft, states in (
            ('保冰費上限一百二，每碗豆花不要超過四十五元。', ('preserved', 'preserved')),
            ('保冰費上限一百二，每碗豆花不要超過五十元。', ('conflict', 'preserved')),
            ('保冰費上限一百三，每碗豆花不要超過四十五元。', ('preserved', 'conflict')),
            ('保冰費上限一百二，每杯豆漿不要超過四十五元。', ('uncertain', 'preserved')),
        ):
            with self.subTest(draft=draft):
                items = self.inspect(request, draft)['items']
                self.assertEqual([(item['source'], item['status']) for item in items],
                                 list(zip(('每碗最多四十五元', '保冰費請另外列，不能高於一百二'), states)))

    def test_unit_named_in_the_quote_request_applies_to_the_adjacent_cap(self):
        request = '每份含袋最多九十五元。'
        for draft, state in (
            ('請報每個便當含袋的價格，上限九十五元。', 'preserved'),
            ('請報每個便當含袋的價格，上限一百元。', 'conflict'),
            ('請報每個便當含袋的價格，另案上限九十五元。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual(item['status'], state)

    def test_authorized_amount_and_named_fee_share_the_referenced_ceiling(self):
        request = '委員同意的製作額就是三千整，寄送費也得從這三千出。'
        for draft, state in (
            ('製作與寄送費合計最多三千元。', 'preserved'),
            ('製作含運可抓到 NT$3,500。', 'conflict'),
            ('製作上限三千元，寄送費也得從這四千出。', 'uncertain'),
            ('製作上限三千元，寄送費另外計算。', 'conflict'),
            ('請列製作費、配送及交期。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('budget', state, request[:-1]))

    def test_allocated_all_in_estimate_and_site_measurement_are_budget_conditions(self):
        for request, draft in (
            ('試印的郵寄暨稅費全包只編列一千六。', '含郵資與稅費的總價上限一千六百元。'),
            ('打樣費我最多能批二千二，含跑一趟丈量。', '打樣費最多兩千兩百元，含一次到場量測。'),
        ):
            with self.subTest(request=request):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('budget', 'preserved', request[:-1]))

    def test_discussion_update_after_an_old_preference_preserves_the_current_price(self):
        request = '先前我偏好不鏽鋼。討論後材質可以改；價格連安裝不得高過六千四。'
        item, = self.inspect(request, '最高六千四百元，安裝包含在內。')['items']
        self.assertEqual((item['kind'], item['status'], item['source']), ('budget', 'preserved', '價格連安裝不得高過六千四'))
        for external in (
            '廠商說先前偏好不鏽鋼，討論後材質可以改；價格連安裝不得高過六千四。',
            '先前我偏好不鏽鋼，曾問的舊案內容；價格連安裝不得高過六千四。',
        ):
            with self.subTest(external=external):
                self.assertEqual(self.inspect(external, '')['status'], 'no_constraints')

    def test_named_fee_linked_to_total_cannot_be_charged_separately(self):
        request = '總預算最多 1,800 元，清潔費也算進去。'
        drafts = (
            ('總預算最多 1,800 元，清潔費包括在內。', 'preserved'),
            ('總預算最多 1,800 元。', 'missing'),
            ('總預算最多 1,800 元，清潔費另外收。', 'conflict'),
        )
        for draft, expected in drafts:
            with self.subTest(expected=expected):
                result = self.inspect(request, draft)
                self.assertEqual([(i['kind'], i['status'], i['source']) for i in result['items']],
                                 [('budget', expected, request[:-1])])
                self.assertEqual(result['status'], 'clear' if expected == 'preserved' else 'review_required')


    def test_prohibiting_a_separate_charge_makes_it_part_of_the_cap(self):
        for request in (
            '總預算最多 1,800 元，不能把清潔費排除在外。',
            '清潔費不能另外收，總預算最多 1,800 元。',
        ):
            for draft, expected in (
                ('總預算最多 1,800 元，清潔費包含在內。', 'preserved'),
                ('總預算最多 1,800 元，清潔費不得另計。', 'preserved'),
                ('總預算最多 1,800 元，清潔費另計。', 'conflict'),
            ):
                with self.subTest(request=request, draft=draft):
                    result = self.inspect(request, draft)
                    self.assertEqual([(i['kind'], i['status'], i['source']) for i in result['items']],
                                     [('budget', expected, request[:-1])])

    def test_standalone_separate_charge_instruction_is_still_a_restriction(self):
        result = self.inspect('清潔費不能另外收。', '清潔費可另外收。')
        self.assertEqual(result['status'], 'review_required')
        self.assertTrue(result['items'])

    def test_combined_ceiling_applies_to_all_named_fees(self):
        request = '器材費和清潔費加在一起最多 2,800 元。'
        drafts = (
            ('總費用最多 2,800 元，器材費和清潔費都包含在內。', 'preserved'),
            ('總費用最多 2,800 元，只有器材費包含在內。', 'missing'),
            ('總費用最多 2,800 元，器材費包含在內，清潔費另計。', 'conflict'),
        )
        for draft, expected in drafts:
            with self.subTest(expected=expected):
                result = self.inspect(request, draft)
                self.assertEqual([(i['kind'], i['status'], i['source']) for i in result['items']],
                                 [('budget', expected, request[:-1])])

    def test_distinct_offer_fee_cannot_satisfy_bundled_total(self):
        request = '器材費和清潔費一起算最多 2,800 元。'
        draft = '總費用最多 2,800 元，器材費包含在內，備用方案報價含清潔費。'
        item, = self.inspect(request, draft)['items']
        self.assertEqual(item['status'], 'missing')

    def test_explicit_subtotal_and_transport_fee_exceed_a_colloquial_cap(self):
        request = '三件衣服加繡，跑一趟的車資也算，別多於六百七。'
        item, = self.inspect(request, '三件衣服加繡共 650 元，車資先記 80 元。')['items']
        self.assertEqual((item['kind'], item['status']), ('budget', 'conflict'))
        self.assertEqual(item['source'], '跑一趟的車資也算，別多於六百七')
        self.assertEqual(request[item['start']:item['end']], item['source'])

    def test_adjacent_named_fees_count_even_when_the_draft_repeats_the_ceiling(self):
        request = '含車資，含清潔費，總價上限 700 元。'
        draft = '製作費小計 600 元，車資 70 元，清潔費 50 元。總價上限 700 元，含車資和清潔費。'
        item, = self.inspect(request, draft)['items']
        self.assertEqual(item['status'], 'conflict')

    def test_named_fee_is_not_added_to_another_quote_or_an_inclusive_total(self):
        request = '車資也算，總價上限 700 元。'
        for draft in ('製作費小計 650 元，備用方案的車資 80 元。',
                      '製作費小計 650 元，車資可能是 80 元。',
                      '製作費小計 650 元，車資 80 元？',
                      '製作費小計 650 元。車資 80 元。',
                      '製作費小計 650 元，車資 80 港幣。',
                      '製作費小計 650 元，車資 50 元。',
                      '製作費小計 650 元，當中包含車資 80 元。',
                      '製作費小計 650 元，車資扣除 80 元。',
                      '含車資的總價共 650 元，車資 80 元。',
                      '總價共 650 元，車資 80 元。',
                      '全包價共 650 元，車資 80 元。',
                      '製作費小計 650 元，車資 30 元，車資 30 元。'):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertNotEqual(item['status'], 'conflict')

    def test_video_license_compares_channel_and_the_excluded_company_portfolio(self):
        request = '完成的短片只授權放店家官方帳號，剪輯公司不得放進自己的商用作品集。'
        for draft, expected in (
            ('短片授權限店家官方帳號，剪輯公司不可將短片放進自己的商用作品集。', 'preserved'),
            ('短片可放在店家官方帳號，短片也可放入商用作品集。', 'conflict'),
            ('短片授權限店家官方帳號，攝影公司不得把短片放進自己的商用作品集。', 'uncertain'),
            ('短片授權限店家官方帳號，是否可以放進商用作品集？', 'uncertain'),
            ('請先確認短片交付日期。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('terms', expected, request[:-1]))

    def test_scoped_photo_grant_does_not_invent_a_general_exclusive_use(self):
        request = '活動照片可以在店內展示用，攝影公司不可拿去投放付費廣告。'
        for draft, expected in (
            ('活動照片可供店內展示，另可放在社區公告。攝影公司不得拿去投放付費廣告。', 'preserved'),
            ('活動照片可供店內展示，活動照片也可用於付費廣告。', 'conflict'),
            ('活動照片可供店內展示，另一批照片可以投放付費廣告。攝影公司不得拿去投放付費廣告。', 'preserved'),
            ('活動照片可供店內展示，攝影公司投放付費廣告需要另談授權。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('terms', expected, request[:-1]))

    def test_inquiry_and_standalone_permission_do_not_create_exclusive_licenses(self):
        for request in (
            '活動照片可以在店內展示用嗎？',
            '活動照片可以在店內展示用。',
            '廠商說「活動照片可以在店內展示用，攝影公司不可拿去投放付費廣告」。',
        ):
            with self.subTest(request=request):
                self.assertFalse(self.inspect(request, '')['items'])

    def test_explicit_reply_instruction_ends_an_unquoted_external_proposal(self):
        past = '對方說以後可以在外站賣作品，請先回願意談。'
        scope = '活動照片可供店內展示，攝影公司不可拿去投放付費廣告'
        reviewed = self.inspect(past + scope + '。', '活動照片可以投放付費廣告。')
        item, = reviewed['items']
        self.assertEqual((item['kind'], item['source'], item['status']), ('terms', scope, 'conflict'))
        for request in (
            '對方說希望一起展出，攝影公司不可拿去投放付費廣告。',
            '對方說「請先回願意談。' + scope + '」。',
        ):
            with self.subTest(request=request):
                self.assertFalse(self.inspect(request, '')['items'])

    def test_design_license_binds_the_no_other_orders_right_to_the_original_asset(self):
        scope = '設計圖只能用來製作本單的展示架，工房沒有拿圖接別團訂單的權利'
        for draft, state in (
            ('設計圖僅可用於製作本單的展示架，工房不得用圖接別團訂單。', 'preserved'),
            ('設計圖可用於製作本單的展示架，設計圖還可用來接別團訂單。', 'conflict'),
            ('設計圖僅可用於製作本單的展示架。', 'uncertain'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(scope, draft)['items']
                self.assertEqual((item['kind'], item['source'], item['status']), ('terms', scope, state))

    def test_a_total_includes_a_shortened_fee_name_inside_the_sum(self):
        request = '房費加清潔費別超過 1,900 元。'
        for draft, expected in (
            ('房費加清潔的總價，最高 1,900 元。', 'preserved'),
            ('房費最高 1,900 元，清潔費另收。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('budget', expected))

    def test_item_ceiling_still_distinguishes_different_cost_items(self):
        request = '清潔費最多 400 元。'
        result = self.inspect(request, '器材費上限 400 元。')
        self.assertEqual([(i['kind'], i['status']) for i in result['items']], [('budget', 'missing')])

    def test_real_stop_at_price_is_a_ceiling_with_its_full_fees(self):
        request = '再加裝卸費，兩箱最多四千元就收手。'
        item, = self.inspect(request, '上限合計 4,300 元。')['items']
        self.assertEqual((item['kind'], item['status'], item['source']), ('budget', 'conflict', request[:-1]))

    def test_named_allowance_and_ceiling_stay_bound_to_the_same_fee(self):
        request = '八百元這個額度只算每一輪的設備使用費，不能往上加，耗材費可另詢。'
        for draft, state in (
            ('設備使用費每輪上限八百元。耗材費可另詢。', 'preserved'),
            ('設備使用費每輪上限九百元。', 'conflict'),
            ('耗材費每輪上限八百元。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']),
                                 ('budget', state, request.split('，耗材費')[0]))

    def test_colloquial_caps_preserve_all_costs_and_the_billing_unit(self):
        repair = '含到場出工跟零件，超過三千元我就先不修。'
        shipping = '這次可花的上限是兩萬，不另外加運費。'
        purchase = '採購後來縮到三千五含運以內。'
        catering = '每份含餐具和運送不要超過一百六。'
        monthly = '每月含假日的總價，不能跨過兩萬四。'
        costumes = '服裝跟打樣，合計卡在三萬二以內。'
        for request, draft, expected in (
            (repair, '含到場出工及零件，修理總費用上限 3,000 元。', 'preserved'),
            (repair, '含出工及零件，三千元整可以修。', 'missing'),
            (repair, '工料合計上限 3,000 元，出工費另計。', 'conflict'),
            (repair, '先請師傅確認是哪種零件。', 'missing'),
            ('這次出勤和耗材加起來超過兩千五就不修。', '出勤加耗材最多 2,500 元，超過就不修。', 'preserved'),
            (shipping, '本案預算上限兩萬元，運費已包含在預算內。', 'preserved'),
            (shipping, '設備預算上限兩萬元，請問運費另計多少？', 'conflict'),
            (shipping, '設備預算上限兩萬元，運費是否另計？', 'uncertain'),
            (shipping, '設備預算上限兩萬元，運費另外加一千元。', 'conflict'),
            (shipping, '這次預算上限兩萬元，另一案運費另計八百元。', 'missing'),
            (purchase, '含運上限 3,500 元。', 'preserved'),
            (purchase, '最高可收 3,500 元，運費另計。', 'conflict'),
            (purchase, '含運上限 3,600 元。', 'conflict'),
            ('第2款採購縮到三千五含運以內。', '含運上限 3,500 元。', 'preserved'),
            (catering, '每份含餐具及送貨的上限是 160 元。', 'preserved'),
            (catering, '每份含餐具及送貨的上限是 165 元。', 'conflict'),
            (catering, '每份上限 160 元，餐具費另計。', 'conflict'),
            (catering, '全案含餐具與運送的上限 160 元。', 'uncertain'),
            (monthly, '每月含假日共不超過 24,000 元。', 'preserved'),
            (monthly, '每月總價上限 24,000 元，假日服務費另計。', 'conflict'),
            (monthly, '每次含假日的上限 24,000 元。', 'uncertain'),
            (costumes, '服裝和打樣合計的上限是 32,000 元。', 'preserved'),
            (costumes, '服裝和打樣合計的上限是 33,000 元。', 'conflict'),
            (costumes, '服裝上限 32,000 元，打樣費另計。', 'conflict'),
        ):
            with self.subTest(request=request, draft=draft):
                result = self.inspect(request, draft)
                matches = [item for item in result['items'] if item['source'] == request[:-1]]
                self.assertEqual([(item['kind'], item['status']) for item in matches], [('budget', expected)])
                self.assertTrue(all(request[item['start']:item['end']] == item['source'] for item in matches))

    def test_budget_scope_does_not_turn_an_item_count_or_outside_fee_into_an_authorization(self):
        for request in (
            '詢價時最多請他提供三張樣布。',
            '每份最多兩雙餐具。',
            '廠商曾提「每月含假日的總價不能跨過兩萬四」。',
            '如果含運上限可以縮到三千五嗎？',
        ):
            with self.subTest(request=request):
                self.assertFalse(any(item['kind'] == 'budget'
                                     for item in self.inspect(request, '請提供一般資訊。')['items']))

    def test_amount_first_and_short_total_reference_keep_all_items(self):
        request = '五千元含拆舊與上新，兩項合計不能超。'
        for draft, state in (
            ('拆舊與上新合計至多五千元。', 'preserved'),
            ('拆舊與上新合計至多五千二百元。', 'conflict'),
            ('請把兩項分列報價。', 'missing'),
            ('合計至多五千元，已含拆舊，上新另計。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']),
                                 ('budget', state, request[:-1]))

    def test_scope_sentence_binds_to_the_explicit_order_stop(self):
        request = '洗箱也算在這張租單。這一整筆在九千元就得停。'
        for draft, state in (
            ('租用與洗箱合計九千八百元，請按這份報價列單。', 'conflict'),
            ('總額上限八千八百元，含洗箱。', 'preserved'),
            ('總額上限八千八百元。', 'missing'),
            ('總額上限九千元，含洗箱。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']),
                                 ('budget', state, request[:-1]))

    def test_combined_budget_does_not_confirm_an_unresolved_quote(self):
        request = '預算講的是全包。展冊的印製加裝訂總額以七千元為界。'
        for draft, state in (
            ('展冊報價是六千七百元，是否含裝訂還在確認。', 'uncertain'),
            ('印製費與裝訂費總額至多七千元。', 'preserved'),
            ('展冊印製費上限七千元。', 'missing'),
            ('展冊報價是六千七百元，備用方案的裝訂是否另計還在問。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']),
                                 ('budget', state, request[:-1]))

    def test_inclusive_approval_keeps_the_price_subject_after_a_comma(self):
        request = '勘查費批准到含稅三千元為止。'
        for draft, state in (
            ('本案現場勘查，含稅報價至多三千元。', 'preserved'),
            ('本案現場勘查，含稅報價至多三千五百元。', 'conflict'),
            ('本案清潔費，含稅報價至多三千元。', 'missing'),
            ('勘查費報價至多三千元，稅費另計。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('budget', state))

    def test_all_in_service_ceiling_includes_any_itemized_surcharge(self):
        scope = '勘查連車馬費一共限三千八百元，任何另列的費用也要算進去'
        for draft, state in (
            ('勘查和車馬費合計不得超過 3,800 元，任何另列費用都算進去。', 'preserved'),
            ('勘查和車馬費合計不得超過 3,800 元，任何另列費用另外收。', 'conflict'),
            ('勘查和車馬費合計不得超過 3,800 元。', 'missing'),
            ('車馬費最多 3,800 元，勘查另估。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(scope, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('budget', state, scope))

    def test_membership_on_both_sides_of_one_service_ceiling(self):
        scope = '紙箱和上樓費都得在裡面，單次搬運總額最多 12,500 元，樓層費不另增加額度'
        for draft, state in (
            ('單次搬運最高 12,500 元，紙箱和上樓費都包括在內。', 'preserved'),
            ('單次搬運最高 12,500 元，紙箱包含在內，上樓費另外收。', 'conflict'),
            ('單次搬運最高 12,500 元，紙箱和上樓費是否都包括在內？', 'uncertain'),
            ('單次搬運最高 12,500 元，紙箱也算進去。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(scope, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('budget', state, scope))

    def test_explicit_all_in_reference_matches_the_same_amount(self):
        scope = '小海報和試樣合計以八千元為限，打版也得列在八千裡'
        for draft, state in (
            ('小海報與試樣總額以八千元為限，打版也得列在八千裡。', 'preserved'),
            ('小海報與試樣總額以八千元為限，打版也得列在九千裡。', 'uncertain'),
            ('小海報與試樣總額以八千元為限，打版另計。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(scope, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('budget', state, scope))

    def test_trial_print_cannot_be_paid_from_another_allowance(self):
        scope = '設計、完稿和試印加起來只能到六千塊，試印也不能從別筆補'
        for draft, state in (
            ('設計、完稿和試印合計最多六千塊。', 'preserved'),
            ('設計、完稿合計最多六千塊，試印另計。', 'conflict'),
            ('設計、完稿和試印合計最多六千塊，試印可以分開再申請另一筆。', 'conflict'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(scope, draft)['items']
                self.assertEqual((item['kind'], item['status'], item['source']), ('budget', state, scope))

    def test_separate_approval_for_a_required_fee_conflicts_with_a_package_quote(self):
        scope = '文件設計、完稿和試印加起來只能到六千塊，試印也不能從別筆補'
        for draft, state in (
            ('設計、完稿合計可到六千塊。試印可以分開再申請另一筆。','conflict'),
            ('設計、完稿合計可到六千塊。備用方案的試印另外收。','missing'),
            ('設計、完稿合計可到六千塊。試印和報價內容還在確認。','missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(scope, draft)['items']
                self.assertEqual(item['status'],state)

    def test_included_filter_consumables_cannot_be_quoted_outside_the_cap(self):
        request = '這次三天的租借總支出以含濾材一千元為限。'
        for draft, state in (
            ('租金在 1,000 元以內即可，濾材另外報。', 'conflict'),
            ('租金在 1,000 元以內即可。濾材另行報價。', 'conflict'),
            ('租金在 1,000 元以內即可，請問濾芯是否另報？', 'uncertain'),
            ('租借合計上限 1,000 元，包含濾芯。', 'preserved'),
            ('租借合計上限 1,000 元，濾材不另行報價。', 'preserved'),
            ('租借合計上限 1,000 元，其他材料已包含。', 'missing'),
            ('租借合計上限 1,000 元含濾材。備用方案的濾材另外報。', 'preserved'),
            ('租借合計上限 1,000 元。備用方案的濾材另外報。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['source'], item['status']), ('budget', request[:-1], state))

    def test_surcharge_cannot_be_set_outside_the_same_monetary_limit(self):
        scope = '租場和裝具的合計上限是新臺幣八千元，裝具不能加在限額外'
        draft = '租場和裝具可做到九千元。'
        item, = self.inspect(scope, draft)['items']
        self.assertEqual((item['kind'],item['source'],item['status']),('budget',scope,'missing'))
        draft = '租場和裝具合計可做到九千元。'
        item, = self.inspect(scope, draft)['items']
        self.assertEqual((item['kind'],item['source'],item['status']),('budget',scope,'conflict'))

    def test_floor_carry_is_part_of_the_same_ceiling_even_without_a_fee_label(self):
        request = '幫我詢問搬櫃子。四樓搬上去算在內，封頂三千六。'
        for draft, expected in (
            ('樓下交件上限 3,600 元，搬樓費另問。', 'uncertain'),
            ('上限 3,600 元，搬樓費另外收。', 'conflict'),
            ('費用上限 3,600 元，包含上樓服務。', 'preserved'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual(item['source'], '四樓搬上去算在內，封頂三千六')
                self.assertEqual(item['status'], expected)

    def test_include_fee_question_does_not_rewrite_current_ceiling(self):
        source = '器材總額最高四千元，客服餐費也要算進去嗎？'
        draft = '器材總額最高四千元。'
        item, = self.inspect(source, draft)['items']
        self.assertEqual((item['source'], item['status']), ('器材總額最高四千元','preserved'))

    def test_active_total_cannot_exceed_a_revised_ceiling(self):
        user_turns = prompt(
            ('user', '音響器材連搬運合計至多一萬兩千元。'),
            ('user', '更正，音響器材連搬運合計至多一萬元。'))
        for draft, state in (
            ('音響器材與搬運合計可按新臺幣一萬兩千元安排。', 'conflict'),
            ('音響器材與搬運合計不可按新臺幣一萬兩千元安排。', 'missing'),
            ('音響器材與搬運合計可按新臺幣一萬兩千元安排嗎？', 'uncertain'),
            ('音響器材與搬運合計一萬兩千元。請按這份報價當參考。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = constraint_guard.inspect_constraints(user_turns, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('budget', state))
                self.assertEqual(item['turn'], 1)

    def test_explicit_spending_ceiling_does_not_bind_a_quote_or_question(self):
        for request in (
            '供應商說勘查費批准到含稅三千元為止。',
            '「含稅只准開到四千元」是前一案的字句。',
            '勘查費批准到含稅三千元為止嗎？',
            '五千元含拆舊和上新，兩項合計不能超嗎？',
            '用電量只准開到一百度。',
        ):
            with self.subTest(request=request):
                self.assertEqual(self.inspect(request, '請提供報價。')['status'], 'no_constraints')

    def test_fee_can_share_a_ceiling_without_being_a_separate_allowance(self):
        request = '設備搬運上限四千元，夜間進場費也要一起算。'
        for draft, state in (
            ('搬運與夜間進場共用 4,000 元上限。', 'preserved'),
            ('搬運與夜間進場共用四千二百元上限。', 'conflict'),
            ('搬運上限四千元，夜間進場費另計。', 'conflict'),
            ('搬運與夜間加成共用四千元上限。', 'missing'),
        ):
            with self.subTest(draft=draft):
                item, = self.inspect(request, draft)['items']
                self.assertEqual((item['kind'], item['status']), ('budget', state))
