"""Turn adverse service decisions and case-owner evidence into review-only replies."""
import re

from . import case_secretary
from .case_secretary import visible_lines

DENIAL = re.compile(
    r'(?:拒保|(?:拒絕|拒予|不予)(?:提供)?(?:保固|保修))|不(?:在|屬於?)(?:本公司)?保固範圍|'
    r'(?:過保|保固期滿).{0,18}(?:不予|不受理|無法)(?:更換|換新|維修)|'
    r'(?:無法|不能|不能夠|不(?:能|再)?提供|不受理|恕難).{0,14}(?:保固|免費(?:更換|換新|維修))|'
    r'(?:僅能|只能|僅可|必須|須由您)自費(?:更換|維修)|'
    r'\b(?:warranty (?:claim|coverage) (?:is |was )?(?:denied|declined)|not covered (?:by|under) (?:the |our )?warranty|'
    r'(?:cannot|can.t|unable to|will not) (?:offer |provide |approve )?(?:a |the )?(?:warranty|free|complimentary) (?:replacement|repair|coverage))', re.I)
REPLACEMENT = re.compile(
    r'(?:同意|願意|可(?:以)?|核准|將(?:為您)?|仍(?:為您)?|例外提供|專案提供|協助您|為您提供)(?:專案|個案)?免費(?:換新|更換)|'
    r'(?:can|will|approved to) replace .{0,25}(?:free of charge|at no (?:cost|charge))', re.I)
REFUND = re.compile(r'(?:拒絕|恕不|不予|無法辦理)(?:退款|退費)|(?:退款|退費)(?:申請)?.{0,5}(?:遭拒|被拒|不予受理)|'
                    r'\b(?:refund (?:request )?(?:was |is )?(?:denied|declined)|cannot (?:issue|offer) a refund)', re.I)
CLAIM = re.compile(r'(?:拒賠|(?:不予|拒絕)(?:提供)?理賠)|\b(?:insurance claim (?:was |is )?(?:denied|declined))', re.I)
REVERSAL = re.compile(r'(?:同意|核准|接受|已辦理)(?:此筆|本次|全額)?(?:退款|退費|理賠)|'
                      r'(?:issued|approved) (?:your |the )?(?:refund|claim)', re.I)
EXCESS_FEE = re.compile(
    r'(?:檢測費|維修費|報價|收費).{0,8}(?:高於|超過|高過)(?:新品|換新|原購|購買|商品原價)|'
    r'(?:repair (?:fee|cost)|quote) (?:is |will be )?(?:higher than|exceeds|more than) .{0,15}(?:new|replacement)', re.I)
DEFLECTION = re.compile(
    r'不(?:歸|屬於?)(?:我們|本公司|本部門|本單位)(?:負責|權責|處理)|'
    r'(?:請自行|只能自己)(?:洽詢|聯(?:絡|繫)|找)(?:經銷商|製造商|原廠|代理商)|'
    r'(?:we are not responsible|not our responsibility).{0,85}(?:contact|deal with)|'
    r'(?:you must|you.ll have to) (?:contact|deal with) (?:the )?(?:retailer|manufacturer) (?:yourself|directly)', re.I)
HYPOTHETICAL = re.compile(r'^(?:假如|如果|若|倘若|倘|if\b|in the event\b)', re.I)
NEGATED = re.compile(r'(?:並未|並非|沒有|未曾|不會|不曾)\s*$')
OFFER_TRANSITION = re.compile(r'^(?:(?:不過|但是?|但|這次|本次|此次|仍|我們|已經?|特別|例外|專案)\s*)*[，,]?\s*$', re.I)
FEE_TWD = re.compile(
    r'(?:維修(?:報價|費用|費)|檢測費|處理費|(?:維修)?報價|repair (?:quote|fee|cost))'
    r'\s*(?:(?:為|是|共計|合計|is|of|:)\s*)?(?:NT\s*\$|TWD|新臺幣|新台幣)\s*'
    r'(\d{1,3}(?:,\d{3}){1,2}|\d{1,9})(?![\d,]|\.\d)', re.I)
PAYMENT_QUESTION = re.compile(r'(?:同意|接受|願意).{0,7}(?:自費|報價|付款)|(?:agree to pay|accept the quote)', re.I)
COMMITMENT_QUESTION = re.compile(
    r'(?:同意|接受|願意|確認|請).{0,7}(?:和解|放棄|簽署|承諾|扣款|扣除|先(?:付|繳))|'
    r'(?:accept|agree to|confirm|sign).{0,25}(?:offer|settlement|waiv\w*|release|deduction|advance charge)', re.I)
SUMMARIES = {'coverage_denied':'爭取個案免費檢驗與換新', 'refund_denied':'請求退款複核與條款依據',
             'claim_denied':'請求理賠複核與書面依據', 'fee_disputed':'要求費用明細與重新評估',
             'responsibility_deflected':'要求承辦窗口接手並追蹤'}


def checked_facts(raw):
    fields = {'item', 'months', 'no_pull', 'separation', 'other_faults', 'fee_limit_twd'}
    if not isinstance(raw, dict) or raw.keys() - fields:
        raise ValueError('CASE_ADVOCACY_FACTS_INVALID')
    facts = {}
    for name, limit in (('item', 80), ('other_faults', 240)):
        value = raw.get(name, '')
        if not isinstance(value, str) or len(value) > limit or (value and not value.isprintable()):
            raise ValueError('CASE_ADVOCACY_FACTS_INVALID')
        if value.strip():
            facts[name] = value.strip()
    months = raw.get('months', '')
    if months:
        match = re.fullmatch(r'([1-9][0-9]{0,2})(?:\s*[-–~至]\s*([1-9][0-9]{0,2}))?', months) if isinstance(months, str) else None
        if not match or int(match[2] or match[1]) < int(match[1]):
            raise ValueError('CASE_ADVOCACY_DURATION_INVALID')
        facts['months'] = '–'.join(match.groups()) if match[2] and match[1] != match[2] else match[1]
    for name in ('no_pull', 'separation'):
        value = raw.get(name, False)
        if type(value) is not bool:
            raise ValueError('CASE_ADVOCACY_FACTS_INVALID')
        if value:
            facts[name] = True
    limit = raw.get('fee_limit_twd')
    if limit is not None:
        if type(limit) is not int or not 0 <= limit <= 100000000:
            raise ValueError('CASE_ADVOCACY_FACTS_INVALID')
        facts['fee_limit_twd'] = limit
    if facts and 'item' not in facts:
        raise ValueError('CASE_ADVOCACY_ITEM_REQUIRED')
    return facts


def conflict_types(visible, facts, same_message):
    found = set()
    use_facts = same_message
    sentences = [s.strip() for line in visible for s in re.split(r'(?<=[。！？!?])|(?<=\.)\s+', line) if s.strip()]
    for i, sentence in enumerate(sentences):
        if HYPOTHETICAL.match(sentence) or sentence.endswith(('？', '?')):
            continue
        decisions = set()
        # A later explicit exception can reverse the stated policy. An offer for a
        # different named item must not cancel the denial or inherit its evidence.
        denial = DENIAL.search(sentence)
        offer = REPLACEMENT.search(sentence)
        scope = sentence
        if denial and not NEGATED.search(sentence[:denial.start()]):
            next_line = sentences[i+1] if i+1 < len(sentences) else ''
            following = REPLACEMENT.search(next_line)
            waived = following and OFFER_TRANSITION.fullmatch(next_line[:following.start()])
            if offer and offer.start() > denial.start():
                after = sentence[denial.end():offer.start()]
                clauses = re.split('[，,；;]', after)
                waived = len(clauses) == 1 or OFFER_TRANSITION.fullmatch(clauses[-1])
                scope = sentence[:denial.end()]
            elif offer:
                scope = sentence[offer.end():]
            if not waived:
                decisions.add('coverage_denied')
        related = same_message or bool(facts.get('item') and facts['item'].casefold() in scope.casefold())
        if DEFLECTION.search(sentence):
            decisions.add('responsibility_deflected')
        for pattern, kind in ((REFUND, 'refund_denied'), (CLAIM, 'claim_denied')):
            match = pattern.search(sentence)
            if match and not NEGATED.search(sentence[:match.start()]) and not REVERSAL.search(sentence[match.end():]):
                decisions.add(kind)
        if EXCESS_FEE.search(sentence):
            decisions.add('fee_disputed')
        limit = facts.get('fee_limit_twd') if related else None
        if limit is not None and any(int(n.replace(',', '')) > limit for n in FEE_TWD.findall(sentence)):
            decisions.add('fee_disputed')
        if decisions and related:
            use_facts = True
        found.update(decisions)
    return [kind for kind in SUMMARIES if kind in found], use_facts


def recommend(inbound, evidence, questions, *, history=()):
    visible = list(visible_lines(inbound['body']))
    facts = (evidence or {}).get('facts', {})
    if review := case_secretary.review(inbound, history=history, item=facts.get('item')):
        paragraphs = [review['draft']]
        for question in questions:
            if not PAYMENT_QUESTION.search(question) and not COMMITMENT_QUESTION.search(question):
                paragraphs.append(f'> {question}\n〔請補充〕')
        return {'body':'\n\n'.join(paragraphs), 'advocacy':{
            'conflicts':[], 'uses_confirmed_facts':review['uses_confirmed_item'],
            'summary':review['summary'], 'decision':review['decision']}}
    conflicts, use_facts = conflict_types(visible, facts, bool(evidence and evidence['message_id'] == inbound['id']))
    if not conflicts:
        return None
    if not use_facts:
        facts = {}
    chinese = any(re.search(r'[\u3400-\u9fff]', line) for line in visible)
    text = lambda zh, en: zh if chinese else en
    paragraphs = [text('您好，謝謝您的回覆。', 'Hello, thank you for your reply.')]
    item = facts.get('item')
    details = []
    if months := facts.get('months'):
        details.append(text(f'我實際使用這項產品約 {months} 個月。', f'I used this item for about {months} months.'))
    if facts.get('no_pull'):
        details.append(text('使用期間沒有外力拉扯。', 'The item was not subjected to pulling.'))
    if facts.get('separation'):
        part = '線身' if '線' in item else '本體'
        details.append(text(f'我發現接頭與{part}分離。', 'I observed that the connector had separated from the body.'))
    if details:
        paragraphs.append(f'關於{item}，' + ''.join(details) if chinese else f'Regarding {item}, ' + ' '.join(details))
    if months and int(months.split('–')[-1]) <= 3 and facts.get('separation'):
        paragraphs.append(text('實際使用這麼短就出現分離，與我對產品耐用度的合理品質預期有落差。',
                               'I expected the item to hold together for longer under these conditions.'))
    if 'coverage_denied' in conflicts:
        paragraphs.append(text('想請貴公司協助個案複核，安排免費工程檢驗，釐清異常原因，並評估能否免費換新。'
                               '若需要寄回，請告知收件方式。若複核後仍無法受理，也請說明檢驗依據與判定理由。',
                               'Could you review my case individually, arrange a free engineering inspection to determine the cause, '
                               'and consider a free replacement? Please provide return instructions or the findings and reasons for your decision.'))
    for kind, zh, en in (
        ('refund_denied', '退款', 'refund'), ('claim_denied', '理賠', 'claim'),
    ):
        if kind in conflicts:
            paragraphs.append(text(f'請協助就這筆{zh}申請進行個案複核，提供適用的條款、判定理由，以及我可以補交的資料。',
                                   f'Please review my {en} request individually and explain the applicable terms, the reasons for the decision, '
                                   'and any supporting information I can provide.'))
    if 'fee_disputed' in conflicts:
        paragraphs.append(text('請提供報價明細、必要工項與計價依據，並協助重新評估費用。請先提供可行方案，待我確認後再進行收費處理。',
                               'Please itemize the quote, explain the necessary work, and review the fee. Please wait for my approval before any chargeable work.'))
    if 'responsibility_deflected' in conflicts:
        paragraphs.append(text('請協助轉交有權處理的窗口，告知承辦單位、案件編號與預計回覆時間，讓我能在同一案件追蹤。',
                               'Please refer this case to the responsible team and confirm the contact, case reference and expected response time.'))
    if other := facts.get('other_faults'):
        paragraphs.append(text(f'同一案件另有「{other}」的情形。也請分項登記，並告知是否可以一併送檢。',
                               f'This case also includes the following reported issue: {other}. Please record it separately and advise whether the items can be inspected together.'))
    for question in questions:
        if not PAYMENT_QUESTION.search(question):
            paragraphs.append(f'> {question}\n〔請補充〕')
    paragraphs.append(text('謝謝您協助。', 'Thank you for your help.'))
    return {'body':'\n\n'.join(paragraphs), 'advocacy':{
        'conflicts':conflicts, 'uses_confirmed_facts':bool(facts), 'summary':'、'.join(SUMMARIES[kind] for kind in conflicts)}}
