"""Validate read-only suggestions against a durable case state."""

TEXT = {
    'check_local_gmail':'先核對 Wisp 的 Gmail 授權與查信連線。',
    'open_original_thread':'從原郵件串查看目前的往來紀錄。',
    'wait_scheduled_check':'等到下次排程查信，再查看有無新回覆。',
    'review_inbound':'先核對最近來信，再檢閱回覆草稿。',
    'review_draft':'先檢閱草稿正文及已附資料。',
    'review_recipient':'先核對草稿的收件人與主旨。',
    'wait_send_result':'等待原寄件操作的結果，留意原案件卡更新。',
    'verify_receipt':'先用原案件卡核對 Gmail 寄件收據。',
    'review_closed':'從原案件卡查看已結案的往來紀錄。',
}

STATE_ACTIONS = {
    'WAITING_EXTERNAL':{'WAIT_FOR_REPLY'},
    'ACTION_REQUIRED_USER':{'CONFIRM_DRAFT'},
    'ACTION_REQUIRED_ASSISTANT':{'SEND_IN_PROGRESS','CHECK_SEND_RECEIPT'},
    'RESOLVED':{'CLOSED'},
}


def facts(case):
    state, action = case.get('lifecycle_state'), case.get('next_action')
    if action not in STATE_ACTIONS.get(state,()):
        raise ValueError('BROKER_CASE_FACTS_INVALID')
    return {'state':state,'next_action':action,'reply_detected':case.get('latest_inbound') is not None,
            'check_failed':bool(case.get('last_check_error'))}


def choices(known):
    action = known['next_action']
    if action == 'WAIT_FOR_REPLY':
        return (('check_local_gmail','open_original_thread') if known['check_failed']
                else ('wait_scheduled_check','open_original_thread'))
    if action == 'CONFIRM_DRAFT':
        return (('review_inbound','review_draft') if known['reply_detected']
                else ('review_recipient','review_draft'))
    if action == 'SEND_IN_PROGRESS':
        return ('wait_send_result','verify_receipt')
    if action == 'CHECK_SEND_RECEIPT':
        return ('verify_receipt','open_original_thread')
    return ('review_closed','open_original_thread')


def selected(result, known):
    text = result['text'] if isinstance(result,dict) and result.keys() == {'text'} else None
    options = choices(known)
    if isinstance(text,str) and text.strip() in ('1','2'):
        return options[int(text.strip())-1]
    return None
