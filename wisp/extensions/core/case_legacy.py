"""Adopt a locally bound historical case from a verified Gmail thread export."""
from contextlib import closing
import json
import re
import sqlite3
import uuid

from .case_mail import suggest_reply
from .gmail import case_recipient


def _draft_from_original(home, session, message_id):
    uid = uuid.uuid5(uuid.NAMESPACE_URL, 'gmail/wisp/' + session + '/' + message_id).hex
    db = home / 'state.db'
    with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as conn:
        row = conn.execute("SELECT content FROM messages WHERE session_id=? AND message_uid=? AND role='assistant'",
                           (session, uid)).fetchone()
    if row:
        match = re.search(r'^### 建議回覆草稿[^\n]*\n(.*?)(?=^### |\Z)', row[0], re.M | re.S)
        if match and match[1].strip():
            return match[1].strip()
    return None


def adopt(store, home, task_id, envelope, *, relay_verified=False):
    if not re.fullmatch('[a-f0-9]{32}', task_id):
        raise ValueError('CASE_TASK_ID_INVALID')
    folder = home / 'plugin-data/wisp-core/gmail/cases' / task_id
    binding = json.loads((folder / 'binding.json').read_text())
    anchor = json.loads((folder / 'sent-thread.json').read_text())
    sent, thread_id = envelope['sent'], envelope['thread_id']
    recipient = case_recipient(binding['recipient']).casefold()
    account = case_recipient(sent['from']).casefold()
    session = binding['session_id']
    if (binding['task_id'] != task_id or anchor != {'thread_id':thread_id,'sent_id':sent['id']}
            or sent['thread_id'] != thread_id or case_recipient(sent['to']).casefold() != recipient
            or sent['subject'] != binding['subject'] or recipient == account):
        raise ValueError('CASE_HISTORICAL_RECEIPT_MISMATCH')
    task = store.store.load(task_id, session)
    if task.get('workspace_mode') != 'general':
        raise ValueError('CASE_GENERAL_TASK_REQUIRED')
    inbound = []
    for message in envelope['inbound']:
        sender = case_recipient(message['from']).casefold()
        if (message['thread_id'] != thread_id or message['id'] == sent['id'] or sender != recipient
                or case_recipient(message['to']).casefold() != account):
            raise ValueError('CASE_HISTORICAL_RECEIPT_MISMATCH')
        inbound.append({**message, 'from':sender})
    initial_inbound = None
    if inbound:
        newest = max(reversed(inbound), key=lambda m: m['received_at'])
        body, questions, alternative = suggest_reply(newest['body'])
        body = _draft_from_original(home, session, newest['id']) or body
        initial_inbound = dict(messages=inbound, draft_body=body, parent_message_id=newest['id'],
                               questions=questions, alternate_body=alternative)
    return store.bind_sent(task_id, session, account=account, thread_id=thread_id, message_id=sent['id'],
                           recipient=recipient, subject=sent['subject'], received_at=sent['received_at'],
                           initial_inbound=initial_inbound, relay_verified=relay_verified)


def _connector_text(part, depth=0):
    from .gmail import MailHTML
    if depth > 30:
        raise ValueError('CASE_MESSAGE_NESTING_INVALID')
    if part.get('filename'):
        return '', False
    kind = part.get('mime_type', '').lower()
    if kind in ('text/plain','text/html'):
        body = part['body']
        text = body.get('content')
        if not isinstance(text, str) and body.get('size'):
            raise ValueError('CASE_THREAD_EXPORT_INCOMPLETE')
        if kind == 'text/html':
            parser = MailHTML()
            parser.feed(text or '')
            return ''.join(parser.text).strip(), False
        return text or '', True
    texts = [_connector_text(item, depth+1) for item in part.get('parts') or []]
    texts = [(text, plain) for text, plain in texts if text]
    if kind == 'multipart/alternative':
        return next(((t,p) for t,p in texts if p), texts[0] if texts else ('',False))
    return '\n'.join(t for t,_ in texts), any(p for _,p in texts)


def relay(store, home, task_id, thread):
    """Read-only connector input. Require the bound SENT anchor for every delivery."""
    if not re.fullmatch('[a-f0-9]{32}', task_id):
        raise ValueError('CASE_TASK_ID_INVALID')
    folder = home / 'plugin-data/wisp-core/gmail/cases' / task_id
    anchor = json.loads((folder / 'sent-thread.json').read_text())
    binding = json.loads((folder / 'binding.json').read_text())
    if thread['id'] != anchor['thread_id']:
        raise ValueError('CASE_HISTORICAL_RECEIPT_MISMATCH')
    messages = thread['messages']
    def envelope(message):
        headers = {h['name'].lower():h['value'] for h in message['payload']['headers']}
        return {'id':message['id'], 'thread_id':message['thread_id'], 'from':headers['from'],
                'to':headers['to'], 'subject':headers['subject'], 'rfc_message_id':headers.get('message-id'),
                'received_at':int(message['internal_date'])/1000}
    match = next((m for m in messages if m['id']==anchor['sent_id'] and 'SENT' in m['label_ids']), None)
    if match is None:
        raise ValueError('CASE_SENT_ANCHOR_MISSING')
    sent = envelope(match)
    incoming = []
    for message in messages:
        if set(message['label_ids']) & {'SENT','DRAFT','SPAM','TRASH'}:
            continue
        item = envelope(message)
        if case_recipient(item['from']).casefold() != case_recipient(binding['recipient']).casefold():
            continue
        item['body'] = _connector_text(message['payload'])[0]
        incoming.append(item)
    return adopt(store, home, task_id, {'sent':sent,'thread_id':thread['id'],'inbound':incoming},
                 relay_verified=True)
