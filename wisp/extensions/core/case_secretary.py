"""Identify review steps supported by the visible text of an external reply."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
import re


REVIEW_POLICY = (
    '先用可見的現行原信和使用者明確提供的資料。分清外方當前提案、撤回或否定的說法、引文及假設。'
    '若給付明確綁定和解或放棄權利，先問條款全文、權利範圍及不附帶放棄的方案。'
    '若退款綁定扣款或維修綁定先付費，先問金額、明細及免扣款或減免費用的方案。'
    '若同一品項或編號、同一事件的日期或文件不一致，列出各自的來源和日期，請對方提供原始憑據。'
    '金額必須核對同一品項、同一費目與同一幣別。使用者在本輪確認的憑據只作核對線索。'
    '若有權核准的人或適用條款尚不清楚，只問能決定下一步的缺口。各來源的內容分開歸屬。'
    '草稿保留使用者決定權，不代為同意、承諾、支付或寄出。'
)
QUOTE_START = re.compile(
    r'^(?:-{2,}\s*(?:original message|forwarded message|原始郵件|轉寄郵件)|on .+ wrote:|'
    r'.+寫道[：:]|(?:from|寄件者|寄信者|发件人|轉寄自)\s*[：:])', re.I)
SENTENCE_END = re.compile(r'(?<=[。！？!?])\s*|(?<=\.)\s+')
HYPOTHETICAL = re.compile(
    r'(?:假設|僅為舉例|假如|僅供討論|模擬|演練|倘若|假想|hypothetic\w*|for (?:example|discussion only)|'
    r'what if|illustrative|^if (?:we|the company) (?:could|were to|were able to))', re.I)
OTHER_ITEM = re.compile(r'另(?:一筆|一件|一個|一項|一張|一份|一套|一條|一支|款)|(?:另一|其他|其它)(?:方案|品項|案件|訂單|產品)|'
                        r'\b(?:another|different|other) (?:item|case|order|product|claim)\b', re.I)
REFERENCE = re.compile(
    r'(?<![A-Za-z])(?:訂單|案件|工單|理賠|包裹|序號|件號|品項|產品|型號|'
    r'order|case|ticket|claim|parcel|serial|tracking|item|model|sku)'
    r'(?:\s*(?:編號|號碼|number|no\.?|id))?[\s#：:]*'
    r'([A-Za-z]{1,12}[-_]\d[A-Za-z0-9_-]*|\d[A-Za-z0-9_-]{3,}|[A-Za-z]{1,8}\d[A-Za-z0-9_-]{2,})(?![A-Za-z0-9_-])', re.I)
WAIVER = re.compile(
    r'放棄.{0,14}(?:權利|求償|追償|索賠|追訴|追究|退款|申訴|異議|請求|救濟|保固)|'
    r'(?:不再|不得|不能|同意不).{0,7}(?:求償|追償|索賠|追訴|追究|申訴|提出.{0,6}(?:請求|異議))|'
    r'簽(?:署|回|訂|具).{0,8}(?:和解|免責|權利拋棄|放棄)|'
    r'\b(?:waiv\w*|releas\w*|renounc\w*)\b.{0,35}\b(?:rights?|claims?|liability|appeals?|remedies)\b|'
    r'\b(?:sign|accept|execut\w*)\b.{0,30}\b(?:settlement|waiver|release)\b|'
    r'\b(?:no further|not to (?:make|file|bring|pursue))\b.{0,28}\b(?:claims?|appeals?)\b', re.I)
BENEFIT = re.compile(
    r'(?:同意|願意|可(?:以|為您)?|將|給予|提供|核准|安排|發放|補貼|支付|發給).{0,14}'
    r'(?:退款|退費|退還|換新|換貨|更換|維修|補償|賠償|理賠|折抵|貸項|折扣|購物金|抵用券|補助|付款|返還|減免)|'
    r'(?:退款|換新|補償|減免|折讓|付款|返還)(?:方案)?(?:的)?(?:前提|條件|須|需)|'
    r'(?:可|將|會)(?:先)?扣(?:除|抵|取|留|款).{0,30}(?:再|後)(?:辦理|安排)?(?:退款|退還|退費)|'
    r'\b(?:can|will|would|offer\w*|agree to|are prepared to|are willing to)\b.{0,40}'
    r'\b(?:refund|credit|replac\w*|repair|discount|rebate|compensat\w*|reimburs\w*|payment|voucher)\b|'
    r'\b(?:refund|credit|replacement|repair|discount|rebate|compensation|reimbursement|payment|voucher)\b'
    r'.{0,14}\b(?:depends|requires|conditional|only)\b', re.I)
LINK = re.compile(
    r'前提|條件|只要|(?:若|如果)(?:您|你)(?:先|願意|同意)?(?:簽|放棄)|'
    r'才(?:能|可|會|予以|願意|安排|提供|退款|發放|辦理)|以.{1,30}(?:為交換|為代價|為條件)|'
    r'換取|作為交換|(?:必|仍)?須(?:先|要|您|你|簽|同意|放棄)|需(?:先|要|您|你|簽|同意|放棄)|'
    r'\b(?:only if|only after|if you (?:agree to )?(?:waive|sign)|provided that|subject to|on condition|conditional on|requires?|'
    r'contingent on|in exchange for|as a condition)\b', re.I)
NEGATED_BENEFIT = re.compile(r'(?:並未|並不|不會|未曾|不能|無法|沒有|不)\s*$|'
                             r'\b(?:not|never|cannot|can.t|won.t|didn.t|wouldn.t)\s*$', re.I)
INACTIVE = re.compile(
    r'不(?:必|需|用|須|(?:會)?要求|以.{0,12}為條件)|無(?:須|需|條件)|毋(?:須|需)|免簽|僅(?:建議|供參考)|'
    r'(?:已|正式)?(?:取消|撤回|撤銷|移除|解除).{0,14}(?:條件|要求|限制|放棄|和解|免責)|'
    r'(?:條件|要求|限制|權利放棄|免責|和解|放棄.{0,6}求償).{0,12}(?:取消|撤回|撤銷|移除|解除|不再適用)|'
    r'\b(?:not required|no longer required|do(?:es)? not require|need not|no need|without (?:any |the )?(?:waiv|sign)|'
    r'(?:withdrawn|removed|rescinded|dropped|cancelled|canceled)\b.{0,28}\b(?:condition|requirement|waiver)|'
    r'(?:condition|requirement|waiver)\b.{0,15}\b(?:withdrawn|removed|rescinded|dropped|cancelled|canceled)|'
    r'unconditional)\b', re.I)
CHARGE = re.compile(
    r'扣(?:除|抵|取|留|款)|先(?:支付|繳交|繳納|繳付|付清|付款|付費)|'
    r'(?:支付|繳交|繳納|繳付|付清).{0,25}(?:檢測|檢查|整新|檢驗|處理|維修|手續)費|'
    r'\b(?:deduct\w*|withhold\w*|less a|net of|pay(?:ing)?\b.{0,30}\b(?:fees?|charges?|upfront))', re.I)
CHARGE_LINK = re.compile(
    r'扣(?:除|抵|取|留|款).{0,30}(?:再|後)(?:辦理|安排|進行)?(?:退款|退還|退費)|'
    r'\b(?:deduct\w*|withhold\w*)\b.{0,38}\b(?:from|before)\b.{0,15}\brefund\b|'
    r'\brefund\b.{0,12}\b(?:less|net of)\b', re.I)
CHARGE_WAIVED = re.compile(
    r'(?:不(?:會|必|需|用|須|扣|收)|無(?:須|需|條件)|免(?:除|收|付)|取消|撤回).{0,14}'
    r'(?:扣款|扣除|整新費|檢測費|處理費|費用|退款)|'
    r'(?:扣款|扣除|檢測費|整新費|費用).{0,10}(?:免收|免除|取消|撤回)|'
    r'不(?:扣除|扣款|收費)|全額退款|\b(?:full refund|no (?:fee|charge|deduction)|'
    r'without (?:any |a |the )?(?:deduction|fee|charge)|(?:fee|charge|deduction) (?:is |was |has been )?waived)\b', re.I)
UNCERTAINTY = (r'(?:尚未|仍未|還沒|尚待|仍待|有待|未能|不明|不清楚|待(?:定|確認)|未提供|'
               r'not (?:yet )?(?:confirmed|provided|known|specified|available)|pending|unknown|unclear|unconfirmed|missing)')
MISSING = {
    'authority': re.compile(r'(?:核准(?:人|者|窗口|權限)?|有權(?:簽署|批准|核准)|授權(?:人|範圍)?|'
                            r'approval|authoriz\w*|authoris\w*|signatory|decision.maker)', re.I),
    'terms': re.compile(r'(?:條款|條件|合約|書面協議|terms|conditions|written agreement)', re.I),
}
DOCUMENT = re.compile(
    r'維修報價單|檢測報價單|報價單|簽收單|回執|收據|發票|對帳單|帳單|刷卡明細|交易明細|報告|合約|附件|'
    r'系統紀錄|平台紀錄|物流紀錄|入帳紀錄|出貨紀錄|'
    r'\b(?:receipt|statement|invoice|report|contract|attachment|log|record|tracking|proof of delivery|quote)\b', re.I)
MONEY = re.compile(
    r'(?P<currency>NT\s*\$|TWD|NTD|US\s*\$|USD|HK\s*\$|HKD|EUR|€|新臺幣|新台幣)\s*'
    r'(?P<amount>\d{1,3}(?:,\d{3})+|\d{1,10})(?:\.(?P<decimal>\d{1,2}))?(?![\d,]|\.\d)|'
    r'(?<![\d,.])(?P<local>\d{1,3}(?:,\d{3})+|\d{1,10})(?:\.(?P<local_decimal>\d{1,2}))?\s*元', re.I)
CURRENCIES = {'NT$':'TWD', 'NTD':'TWD', '新臺幣':'TWD', '新台幣':'TWD',
              'US$':'USD', 'HK$':'HKD', '€':'EUR'}
FEE = re.compile(
    r'(檢測費|檢查費|檢驗費|diagnostic fee|inspection fee)|'
    r'(維修費(?:用)?|維修報價(?!單)|repair (?:fee|cost))|'
    r'(運費|郵資|寄送費|shipping (?:fee|cost|charge)|postage)|'
    r'(整新費|整備費|restocking fee|refurbishment fee)|'
    r'(手續費|處理費|processing fee|handling fee)|'
    r'(退款(?:金額|額度|額)|退費(?:金額|額)|refund amount)|'
    r'(扣款(?:金額|額)|扣除(?:金額|額)|deduction amount)|'
    r'(總金額|合計金額|應付總額|amount due|total amount)', re.I)
USER_RECORD = re.compile(r'^(?:我(?:已|有)?(?:核對|查閱|確認)|我(?:的|手上(?:的|有))|'
                         r'根據我(?:的|手上)|i (?:have )?(?:checked|verified|reviewed)|my )', re.I)
RECORD_DATE = re.compile(r'(?<!\d)(20\d{2})[-/.年]\s*(\d{1,2})[-/.月]\s*(\d{1,2})(?:日)?(?!\d)')
EVENT = re.compile(
    r'(簽收|送達|交付|delivered|delivery)|(出貨|寄出|發貨|dispatch\w*|shipped|shipment)|'
    r'(入帳|款項到帳|(?:payment |funds )?credited)|(扣款|debit\w*|charged)|'
    r'(退(?:款|費)|refund\w*)|(到期|截止|deadline|expir\w*)', re.I)
CORRECTION = re.compile(
    r'(?:原|前次|先前).{0,12}(?:有誤|作廢)|(?:已|正式)(?:更正|修正|取代|作廢)|以.{0,15}(?:更正|修正).{0,8}為準|'
    r'(?:更正|修正)版|\b(?:supersedes|replaces|was incorrect|has been corrected|correction to|'
    r'corrected (?:version|invoice|statement))\b', re.I)


def visible_lines(body):
    for line in body.splitlines():
        line = line.strip()
        if QUOTE_START.match(line) or line in ('--', '——'):
            break
        if line and not line.startswith(('>', '＞')):
            yield line


def _statements(body):
    return [sentence.strip() for line in visible_lines(body)
            for sentence in SENTENCE_END.split(line) if sentence.strip()]


def _references(text):
    return {match.casefold() for match in REFERENCE.findall(text)}


def _scope(text, focus):
    references = _references(text)
    return not OTHER_ITEM.search(text) and len(references) <= 1 and (not focus or not references or focus in references)


def _evidence(message, excerpt):
    if message.get('source') == 'user':
        return {'source': 'user', 'excerpt': excerpt[:300]}
    return {'message_id': message['id'], 'excerpt': excerpt[:300]}


def _offer_condition(statements, focus, condition):
    inactive = (INACTIVE, CHARGE_WAIVED) if condition is CHARGE else (INACTIVE,)
    for i, sentence in enumerate(statements):
        benefit = BENEFIT.search(sentence)
        if (not benefit or NEGATED_BENEFIT.search(sentence[:benefit.start()])
                or not _scope(sentence, focus) or HYPOTHETICAL.search(sentence)):
            continue
        # The offer and condition may span adjacent sentences, but both must be an
        # affirmative proposal about the same item rather than independent mentions.
        for end in range(i, min(i + 2, len(statements))):
            offer = ' '.join(statements[i:end + 1])
            binding = LINK.search(offer) or (condition is CHARGE and CHARGE_LINK.search(offer))
            if (not condition.search(offer) or not binding or HYPOTHETICAL.search(offer)
                    or any(pattern.search(offer) for pattern in inactive)
                    or offer.endswith(('?', '？')) or not _scope(offer, focus)):
                continue
            if end > i and not re.match(r'(?:這|此|本|前提|但|條件|只要|需|須|the offer|this|only|provided|subject to)',
                                       statements[end], re.I):
                continue
            reference = next(iter(_references(offer)), focus)
            if any(_scope(line, reference) and any(pattern.search(line) for pattern in inactive)
                   for line in statements[end + 1:]):
                continue
            return offer
    return None


def _dated_records(statements, message, focus):
    for sentence in statements:
        if (sentence.endswith(('?', '？')) or HYPOTHETICAL.search(sentence) or CORRECTION.search(sentence)
                or not _scope(sentence, focus) or not (source := DOCUMENT.search(sentence))):
            continue
        refs = list(REFERENCE.finditer(sentence))
        dates = list(RECORD_DATE.finditer(sentence))
        if not refs or len(dates) != 1:
            continue
        # Match the event next to the date, not an event word in the source name.
        if not (events := list(EVENT.finditer(sentence[source.end():dates[0].start()]))):
            continue
        try:
            recorded_date = date(*(int(value) for value in dates[0].groups()))
        except ValueError:
            continue
        yield (refs[0][1], events[-1].lastindex, recorded_date, _evidence(message, sentence))


def _contradiction(statements, message, history, focus):
    if any(CORRECTION.search(sentence) and _scope(sentence, focus) for sentence in statements):
        return None
    current = list(_dated_records(statements, message, focus))
    prior = [record for row in history if row.get('id') != message['id']
             for record in _dated_records(_statements(row['body']), row, focus)]
    for i, first in enumerate(current):
        for second in current[i + 1:] + prior:
            if (first[0].casefold(), first[1]) == (second[0].casefold(), second[1]) and first[2] != second[2]:
                return first, second
    return None


def _money(match):
    if match['local']:
        base, digits, currency = match['local'], match['local_decimal'], '元'
    else:
        base, digits = match['amount'], match['decimal']
        currency = ''.join(match['currency'].upper().split())
        currency = CURRENCIES.get(currency, currency)
    value = Decimal(base.replace(',', '') + ('.' + digits if digits else ''))
    return currency, value


def _amount_display(currency, value):
    digits = f'{value.normalize():f}'
    return f'{digits} 元' if currency == '元' else f'{currency} {digits}'


@dataclass(frozen=True)
class AmountRecord:
    comparison: tuple[str, int, str]
    value: Decimal
    item: str
    fee: str
    document: str
    evidence: dict
    corrected: bool
    uses_confirmed_item: bool


def _amount_records(statements, message, focus, item):
    for statement in statements:
        for line in re.split(r'[;；]', statement):
            if not _scope(line, focus) or HYPOTHETICAL.search(line) or line.endswith(('?', '？')):
                continue
            source = DOCUMENT.search(line)
            reference = REFERENCE.search(line)
            key = reference[1] if reference else item if item and item.casefold() in line.casefold() else None
            amounts = list(MONEY.finditer(line))
            if not source or not key or len(amounts) != 1:
                continue
            amount = amounts[0]
            fees = list(FEE.finditer(line))
            if len(fees) != 1:
                continue
            fee = fees[0]
            currency, value = _money(amount)
            comparable = (key.casefold(), fee.lastindex, currency)
            yield AmountRecord(comparable, value, key, fee[0], source[0], _evidence(message, line.strip()),
                               bool(CORRECTION.search(line)), reference is None)


def _amount_conflict(statements, message, history, focus, item):
    if any(CORRECTION.search(sentence) and _scope(sentence, focus) for sentence in statements):
        return None
    current = list(_amount_records(statements, message, focus, item))
    if not current:
        return None
    prior = []
    corrected = set()
    for row in history:
        if row.get('id') == message['id']:
            continue
        for record in _amount_records(_statements(row['body']), row, focus, item):
            if record.comparison not in corrected:
                prior.append(record)
                if record.corrected:
                    corrected.add(record.comparison)
    for i, first in enumerate(current):
        for second in current[i + 1:] + prior:
            if first.comparison == second.comparison and first.value != second.value:
                return first, second
    return None


def user_document(message):
    """Select firsthand document statements from the current user turn only."""
    lines = [text for text in _statements(message) if USER_RECORD.search(text)]
    return {'source': 'user', 'body': '\n'.join(lines)} if lines else None


def _unknowns(statements, focus):
    found = {}
    for sentence in statements:
        if sentence.endswith(('?', '？')) or HYPOTHETICAL.search(sentence) or not _scope(sentence, focus):
            continue
        for clause in re.split(r'[,，；;、]', sentence):
            if not re.search(UNCERTAINTY, clause, re.I):
                continue
            for gap, pattern in MISSING.items():
                if pattern.search(clause):
                    found[gap] = clause.strip()
    return found


def review(message, *, history=(), item=None):
    """Return a review-only suggestion, with quotations tied to visible message IDs."""
    statements = _statements(message['body'])
    history = tuple(history)
    focus = item.casefold() if item and re.fullmatch(r'[A-Za-z0-9_-]+', item) else None
    chinese = any(re.search(r'[\u3400-\u9fff]', line) for line in statements)

    def localized(zh, en):
        return zh if chinese else en

    protections = ['no_commit', 'require_approval']
    uses_confirmed_item = False
    if offer := _offer_condition(statements, focus, WAIVER):
        intent = 'audit_terms'
        gaps = ['terms', 'scope']
        evidence = [_evidence(message, offer)]
        summary = '先核對和解與放棄權利的條件'
        ask = localized(
            '請提供和解條款全文，逐項說明須放棄的權利、適用範圍與期限，並說明是否可提供不附帶權利放棄的方案。',
            'Please provide the full settlement terms, specify which rights would be waived, their scope and any deadline, '
            'and confirm whether the benefit is available without a waiver.')
    elif offer := _offer_condition(statements, focus, CHARGE):
        intent = 'negotiate'
        gaps = ['cost', 'terms']
        protections.append('no_payment')
        evidence = [_evidence(message, offer)]
        summary = '核對扣款或先付費條件並提出替代方案'
        amounts = list(dict.fromkeys(_amount_display(*_money(match)) for match in MONEY.finditer(offer)))
        mentioned = localized(f'關於來信列出的金額（{"、".join(amounts)}），' if amounts else '',
                              f'Regarding the quoted amount(s) ({", ".join(amounts)}), ' if amounts else '')
        ask = mentioned + localized(
            '請逐項說明須扣除或先支付的費用、計價依據及實退金額或服務範圍。請協助評估能否免扣款、免收或減免費用。',
            'Please itemize any deduction or advance charge, explain the basis for it, and confirm the net refund or service scope. '
            'Could you consider processing it with no deduction, or waiving or reducing the fee?')
    elif conflict := _amount_conflict(statements, message, history, focus, item):
        first, second = conflict
        uses_confirmed_item = first.uses_confirmed_item or second.uses_confirmed_item
        currency = first.comparison[2]
        latest_amount = _amount_display(currency, first.value)
        earlier_amount = _amount_display(currency, second.value)
        intent = 'reconcile'
        gaps = ['evidence', 'cost']
        protections.extend(['require_evidence', 'no_payment'])
        evidence = [first.evidence, second.evidence]
        summary = '核對同一費目的兩筆金額'
        ask = localized(
            f'關於 {first.item} 的{first.fee}，{first.document}列為 {latest_amount}，{second.document}列為 {earlier_amount}。'
            '請提供原始憑據、逐項列出計價依據，並書面確認正確金額。',
            f'For {first.item}, the {first.document} lists {latest_amount} for the {first.fee}, '
            f'while the {second.document} lists {earlier_amount}. '
            'Please provide the original records, itemize the basis for the charge and confirm the correct amount in writing.')
    elif conflict := _contradiction(statements, message, history, focus):
        first, second = conflict
        key, _, latest, _ = first
        earlier = second[2]
        intent = 'reconcile'
        gaps = ['evidence']
        protections.append('require_evidence')
        evidence = [first[3], second[3]]
        summary = '核對同一事件的文件與日期'
        ask = localized(
            f'關於 {key}，資料分別列出 {latest} 與 {earlier}。請提供兩筆紀錄的原始憑據，並書面確認正確的日期與判定依據。',
            f'The records for {key} list {latest} and {earlier}. Please provide the original documents and confirm '
            'the correct date and supporting basis in writing.')
    elif missing := _unknowns(statements, focus):
        intent = 'clarify'
        gaps = list(missing)
        evidence = [_evidence(message, text) for text in dict.fromkeys(missing.values())]
        summary = '補齊尚待確認的授權或條款'
        requests = {'authority': localized('有權核准的窗口及授權範圍', 'the authorized decision-maker and their authority'),
                    'terms': localized('適用的書面條款全文', 'the full applicable written terms')}
        ask = localized('想先確認' + '、'.join(requests[key] for key in gaps) + '。',
                        'Please confirm ' + ' and '.join(requests[key] for key in gaps) + '.')
    else:
        return None
    draft = localized('您好，謝謝您的回覆。\n\n', 'Hello, thank you for your reply.\n\n') + ask
    draft += localized('\n\n我會先審閱資料，再決定是否接受任何條件。',
                       '\n\nI will review the information before deciding whether to accept any terms.')
    return {'draft': draft, 'summary': summary, 'uses_confirmed_item': uses_confirmed_item, 'decision': {
        'intent': intent, 'gaps': gaps, 'protections': protections, 'evidence': evidence}}
