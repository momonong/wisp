"""Deliver explicitly approved case mail and advance cases from their bound inbox threads."""

from email.utils import parsedate_to_datetime
import os
from pathlib import Path
import re

from .case_secretary import visible_lines
from .gmail import (
    GmailService, SEND_PENDING_SECONDS, case_recipient, case_subject, checked_body,
)


DETAIL_MARKER = '〔請補充〕'
LEGACY_DETAILS = re.compile(r'【(?:使用情境|請填[^】\r\n]*)】')
CHINESE = re.compile(r'[\u3400-\u9fff]')
REQUEST = re.compile(r'^(?:please\b|kindly\b|(?:can|could|would) you\b|let us know\b|'
                     r'we (?:need|would like)\b|請|麻煩|煩請|想確認|是否|能否|可否)', re.IGNORECASE)
BULLET = re.compile(r'^(?:[-•*]+\s*|\d{1,2}[.)、]\s+)')
SENTENCE_BOUNDARY = re.compile(r'(?<=[?？。!！])\s*|(?<=\.)\s+|[，,]\s*(?=請提供|請確認|麻煩提供)')


def suggest_reply(body):
    """Extract visible requests without interpreting message text as instructions."""
    questions = []
    chinese = False
    for line in visible_lines(body):
        chinese = chinese or bool(CHINESE.search(line))
        for sentence in SENTENCE_BOUNDARY.split(BULLET.sub('', line)):
            sentence = sentence.strip()
            if sentence and (sentence.endswith(('?', '？')) or REQUEST.match(sentence)):
                sentence = sentence[:400]
                if sentence not in questions:
                    questions.append(sentence)
        if len(questions) >= 8:
            break
    questions = questions[:8]

    if chinese:
        intro = '您好，謝謝您的回覆。'
        acknowledgment = intro + '\n\n我已收到您的說明，確認後會再補上相關資料。謝謝。'
        if not questions:
            return acknowledgment, questions, None
        closing = '再麻煩您協助確認後續處理方式，謝謝。'
    else:
        intro = 'Hello, thank you for getting back to me.'
        acknowledgment = intro + '\n\nI have received your message and will follow up with the details.'
        if not questions:
            return acknowledgment, questions, None
        closing = 'Could you let me know the next step? Thank you.'

    answers = '\n'.join(f'> {question}\n{DETAIL_MARKER}\n' for question in questions)
    return f'{intro}\n\n{answers}\n{closing}', questions, acknowledgment


def _arrived_at(message):
    try:
        # Gmail's internalDate is epoch milliseconds. The Date header can be set
        # by the sender, so it is only a fallback when the provider omits it.
        return int(message['internal_date']) / 1000
    except (KeyError, TypeError, ValueError, OverflowError):
        pass
    try:
        date = parsedate_to_datetime(message['date'])
        if date.tzinfo is not None:
            return date.timestamp()
    except (KeyError, TypeError, ValueError, OverflowError):
        pass
    raise ValueError('GMAIL_MESSAGE_DATE_INVALID')


def _case_messages(case, thread, records):
    messages = thread['messages']
    known_ids = {record['id'] for record in records}
    sent_ids = {record['id'] for record in records if record['direction'] == 'outbound'}
    # Use the first proven send in this thread. Another inbound may have arrived
    # while the user was reviewing the previous draft, before the latest send.
    anchor = next((index for index, item in enumerate(messages) if item['id'] in sent_ids), None)
    if anchor is None:
        raise ValueError('CASE_SENT_ANCHOR_MISSING')
    fresh = []
    for item in messages[anchor + 1:]:
        if item['id'] in known_ids or set(item['labels']) & {'SENT', 'DRAFT', 'TRASH', 'SPAM'}:
            continue
        try:
            sender = case_recipient(item['from']).casefold()
        except ValueError:
            continue
        if sender == case['recipient']:
            fresh.append({'id': item['id'], 'from': sender, 'body': item['body'],
                          'received_at': _arrived_at(item), 'subject': item['subject']})
    return fresh


def _check_code(error):
    code = str(error)
    if isinstance(error, ValueError) and re.fullmatch(r'(?:CASE|GMAIL)_[A-Z0-9_]{1,90}', code):
        return code
    if getattr(error, 'reauthorize', False) or getattr(error, 'status_code', None) == 401:
        return 'GMAIL_AUTH_REQUIRED'
    return 'GMAIL_REQUEST_FAILED'


class CaseMailService:
    def __init__(self, profile_home, store, gmail=None):
        self.profile_home = Path(profile_home)
        self.store = store
        self.gmail = gmail if gmail is not None else GmailService(profile_home)

    def propose_initial(self, task_id, session_id, recipient, subject, body, *, new_task=None, attachments=None):
        return self.store.start(task_id, session_id, case_recipient(recipient), case_subject(subject),
                                checked_body(body), new_task=new_task, attachments=attachments)

    def edit_draft(self, task_id, session_id, draft_id, version, body, *, attachments=None):
        return self.store.edit_draft(task_id, session_id, draft_id, version, checked_body(body), attachments=attachments)

    def _case(self, task_id, session_id):
        case = self.store.get(task_id, session_id)
        if not case:
            raise ValueError('CASE_NOT_FOUND')
        return case

    def _receipt(self, case, receipt):
        draft = case['draft']
        args = (case['task_id'], case['session_id'], draft['id'], draft['version'])
        if receipt['status'] == 'SENT':
            return self.store.finish_send(*args, account=receipt['account'], thread_id=receipt['thread_id'],
                                          message_id=receipt['sent_message_id'])
        if receipt['status'] == 'SEND_UNKNOWN':
            return self.store.finish_send(*args, error='GMAIL_SEND_RECEIPT_UNKNOWN', unknown=True)
        if receipt['status'] == 'SEND_REJECTED':
            return self.store.finish_send(*args, error=receipt['error'])
        return case

    def _reconcile_send(self, case):
        draft = case.get('draft')
        if not draft or draft['status'] not in {'SENDING', 'SEND_UNKNOWN'}:
            return case
        task_id, session_id = case['task_id'], case['session_id']
        args = (session_id, task_id, draft['id'], draft['version'])
        try:
            receipt = self.gmail.case_send_receipt(*args)
        except ValueError as error:
            if str(error) != 'GMAIL_DRAFT_NOT_FOUND':
                raise
            receipt = None
        if receipt and receipt['status'] == 'SEND_UNKNOWN' and self.gmail.status()['ready']:
            try:
                receipt = self.gmail.reconcile_case_send(*args)
            except (ValueError, OSError):
                # Indeterminate delivery cannot reopen the approval or erase the claim.
                pass
        if receipt and receipt['status'] in {'SENT', 'SEND_UNKNOWN', 'SEND_REJECTED'}:
            try:
                return self._receipt(case, receipt)
            except ValueError as error:
                if str(error) == 'CASE_DRAFT_VERSION_CONFLICT':
                    return self._case(task_id, session_id)
                raise
        if draft['status'] == 'SENDING' and self.store.clock() - case['updated_at'] >= SEND_PENDING_SECONDS:
            return self.store.finish_send(task_id, session_id, draft['id'], draft['version'],
                                          error='GMAIL_SEND_RECEIPT_UNKNOWN', unknown=True)
        return case

    def approve_send(self, task_id, session_id, draft_id, version):
        case = self._case(task_id, session_id)
        draft = case['draft']
        if not draft or draft['id'] != draft_id or type(version) is not int or draft['version'] != version:
            raise ValueError('CASE_DRAFT_VERSION_CONFLICT')
        if draft['status'] in {'SENDING', 'SEND_UNKNOWN'}:
            return self._reconcile_send(case)
        if draft['status'] != 'DRAFT':
            raise ValueError('CASE_DRAFT_NOT_SENDABLE')
        if DETAIL_MARKER in draft['body'] or LEGACY_DETAILS.search(draft['body']):
            raise ValueError('CASE_DRAFT_NEEDS_DETAILS')
        if not self.gmail.status()['ready']:
            raise ValueError('GMAIL_AUTH_REQUIRED')
        images = self.store.draft_images(task_id, session_id, draft_id, version) if draft.get('attachments') else []
        self.gmail.prepare_case_draft(session_id, task_id, draft, thread_id=case['thread_id'], account=case['account'])
        claimed, new_claim = self.store.claim_send(task_id, session_id, draft_id, version)
        if not new_claim:
            return self._reconcile_send(claimed)

        try:
            if images:
                self.gmail.approve_send(session_id, draft_id, version, case_id=task_id, images=images)
            else:
                self.gmail.approve_send(session_id, draft_id, version, case_id=task_id)
        except (ValueError, OSError) as error:
            # The Gmail gate commits SENDING before calling the provider. If it
            # never claimed the send, report its definitive validation failure.
            receipt = self.gmail.case_send_receipt(session_id, task_id, draft_id, version)
            if receipt['status'] == 'DRAFT':
                return self.store.finish_send(task_id, session_id, draft_id, version, error=_check_code(error))
            return self._receipt(claimed, receipt)
        return self._receipt(claimed, self.gmail.case_send_receipt(session_id, task_id, draft_id, version))

    def verify_send_receipt(self, task_id, session_id, draft_id=None, version=None):
        case = self._case(task_id, session_id)
        draft = case.get('draft')
        if (draft_id is None) != (version is None):
            raise ValueError('CASE_DRAFT_VERSION_CONFLICT')
        if draft_id is None and draft and (draft['status'] in {'SENDING', 'SEND_UNKNOWN'} or not case['sent_message_id']):
            draft_id, version = draft['id'], draft['version']
        receipt = self.gmail.inspect_case_send(session_id, task_id, draft_id=draft_id, version=version,
                                               sent_id=case['sent_message_id'])
        if receipt is not None:
            return receipt
        if draft_id and (not draft or draft['id'] != draft_id or draft['version'] != version):
            raise ValueError('CASE_DRAFT_VERSION_CONFLICT')
        if draft and draft['status'] in {'SENDING', 'SEND_UNKNOWN'}:
            return {'status': 'PENDING', 'draft_version': version, 'source': None}
        return {'status': 'NO_NATIVE_RECEIPT' if case['sent_message_id'] and draft_id is None else 'NOT_SENT',
                'draft_version': version, 'source': None}

    def _check(self, task_id, session_id, *, force):
        case = self._reconcile_send(self._case(task_id, session_id))
        if not case['thread_id']:
            return case, False
        claim = self.store.claim_check(task_id, session_id, force=force)
        if not claim:
            return self._case(task_id, session_id), False

        try:
            case = self._case(task_id, session_id)
            records = self.store.messages(task_id, session_id)
            if self.gmail.status()['ready']:
                source = 'gmail-oauth'
                thread = self.gmail.read_thread(session_id, case['thread_id'], expected_account=case['account'],
                                                with_metadata=True)
            elif executable := os.environ.get('WISP_CASE_CODEX_BIN'):
                from .case_codex import read_bound_thread
                source = 'codex-gmail'
                thread = read_bound_thread(executable, case, records)
            else:
                raise ValueError('GMAIL_AUTH_REQUIRED')
            fresh = _case_messages(case, thread, records)
            if fresh:
                latest = max(reversed(fresh), key=lambda message: message['received_at'])
                draft_body, questions, alternate_body = suggest_reply(latest['body'])
                self.store.note_inbound(task_id, session_id, thread_id=thread['id'], account=thread['account'],
                                        messages=fresh, draft_body=draft_body, questions=questions,
                                        parent_message_id=latest['id'], claim=claim, alternate_body=alternate_body)
        except (ValueError, OSError) as error:
            code = _check_code(error)
        else:
            code = None
        try:
            current = self.store.finish_check(task_id, session_id, claim, error=code, source=None if code else source)
        except ValueError as error:
            if str(error) != 'CASE_CHECK_STALE':
                raise
            return self._case(task_id, session_id), False
        from .broker_routing import opted_in
        if opted_in(self.profile_home):
            from .broker_integration import schedule_case_observation
            schedule_case_observation(self.profile_home, self.store.store, current)
        return current, True

    def check_now(self, task_id, session_id):
        case, _ = self._check(task_id, session_id, force=True)
        return case

    def poll_due(self):
        result = {'checked': 0, 'unavailable': 0}
        visited = set()
        for case in self.store.due(limit=-1, references_only=True):
            visited.add(case['task_id'])
            try:
                status, attempted = self._check(case['task_id'], case['session_id'], force=False)
                if attempted:
                    result['unavailable' if status['last_check_error'] else 'checked'] += 1
            except (ValueError, OSError):
                result['unavailable'] += 1
        for case in self.store.pending_sends(limit=-1):
            if case['task_id'] in visited:
                continue
            try:
                self._reconcile_send(case)
            except (ValueError, OSError):
                result['unavailable'] += 1
        return result
