"""Profile-local Gmail inbox context and a versioned send authorization gate."""
import base64
import binascii
from contextlib import closing, contextmanager
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser, HeaderParser
from email.utils import formatdate
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from urllib.parse import urlencode
from uuid import uuid4

from .case_images import MAX_IMAGE_MAIL_RAW, image_descriptor
from .gmail_oauth import GmailClient, GmailRequestError


MAX_THREAD_CHARS = 150_000
MAX_REPLY_CHARS = 32_000
# Longer than a normal transport request. The original caller can still record a
# valid late receipt, but a reopening client never replays a claimed attempt.
SEND_PENDING_SECONDS = 120
GMAIL_ID = re.compile(r'[A-Za-z0-9_-]{1,128}')
MESSAGE_ID = re.compile(r'<[^<>\s@]+@[^<>\s@]+>')
DRAFT_ID = re.compile(r'[a-f0-9]{32}')
HEADER_PARSER = HeaderParser(policy=policy.default)
RECEIPT_CHECKS = ('account', 'thread', 'unique_sent_message', 'recipient',
                  'no_cc_or_bcc', 'in_reply_to', 'references', 'approved_plaintext', 'subject')
RECEIPT_PENDING = 'GMAIL_RECEIPT_PENDING'
RECEIPT_MISMATCH = 'GMAIL_RECEIPT_MISMATCH'


def identifier(value):
    if not isinstance(value, str) or not GMAIL_ID.fullmatch(value):
        raise ValueError('GMAIL_ID_INVALID')
    return value


def checked_session(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 256 or '\x00' in value:
        raise ValueError('GMAIL_SESSION_REQUIRED')
    return value


def checked_body(value):
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_REPLY_CHARS or '\x00' in value:
        raise ValueError('GMAIL_REPLY_BODY_INVALID')
    try:
        value.encode('utf-8')
    except UnicodeError:
        raise ValueError('GMAIL_REPLY_BODY_INVALID') from None
    return value


def headers(payload):
    values = {}
    for item in payload.get('headers', []):
        name, value = item.get('name'), item.get('value')
        if isinstance(name, str) and isinstance(value, str):
            values.setdefault(name.lower(), re.sub(r'\r?\n[ \t]+', ' ', value))
    return values


def clean_header(name, value):
    if any(char in value for char in '\r\n\x00'):
        raise ValueError('GMAIL_INVALID_REPLY_HEADERS')
    return HEADER_PARSER.parsestr(f'{name}: {value}\n\n')[name]


def addresses(value):
    parsed = clean_header('To', value)
    if parsed.defects or not parsed.addresses or any(not row.domain or not row.username for row in parsed.addresses):
        raise ValueError('GMAIL_INVALID_RECIPIENT')
    return tuple(row.addr_spec for row in parsed.addresses)


def mail_line_endings(body):
    return body.replace('\r\n', '\n').replace('\r', '\n')


def case_recipient(value):
    if not isinstance(value, str) or len(value) > 320:
        raise ValueError('GMAIL_INVALID_RECIPIENT')
    mailbox = addresses(value)
    if len(mailbox) != 1:
        raise ValueError('GMAIL_INVALID_RECIPIENT')
    return mailbox[0]


def case_subject(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 240:
        raise ValueError('GMAIL_INVALID_SUBJECT')
    return str(clean_header('Subject', value.strip()))


class MailHTML(HTMLParser):
    BLOCK = {'br', 'div', 'hr', 'li', 'p', 'table', 'tr', 'blockquote', 'h1', 'h2', 'h3', 'pre'}
    VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = set()
        self.text = []
        self.quote_tags = []

    def handle_starttag(self, tag, attrs):
        if tag in {'script', 'style', 'head', 'template'}:
            self.skip.add(tag)
        classes = (dict(attrs).get('class') or '').split()
        starts_quote = tag == 'blockquote' or bool({'gmail_quote', 'gmail_quote_container'}.intersection(classes))
        if not self.skip and (self.quote_tags or starts_quote) and tag not in self.VOID:
            if not self.quote_tags:
                self.text.append('\n')
            self.quote_tags.append(tag)
        if not self.skip and tag in self.BLOCK:
            self.text.append('\n')

    def handle_endtag(self, tag):
        self.skip.discard(tag)
        if not self.skip and tag in self.BLOCK:
            self.text.append('\n')
        if tag in self.quote_tags and not self.skip:
            while self.quote_tags.pop() != tag:
                pass
            if not self.quote_tags:
                self.text.append('\n')

    def handle_data(self, data):
        if self.skip:
            return
        if self.quote_tags:
            for line in data.splitlines(keepends=True):
                if not self.text or self.text[-1].endswith('\n'):
                    self.text.append('> ')
                self.text.append(line)
        else:
            self.text.append(data)


def decoded_body(blob, content_type):
    if not isinstance(blob, str) or len(blob) > MAX_THREAD_CHARS * 8:
        raise ValueError('GMAIL_THREAD_TOO_LARGE')
    try:
        raw = base64.b64decode(blob + '=' * (-len(blob) % 4), altchars=b'-_', validate=True)
    except (ValueError, binascii.Error):
        raise ValueError('GMAIL_MESSAGE_BODY_INVALID') from None
    charset = (clean_header('Content-Type', content_type).params.get('charset') or 'utf-8')
    try:
        return raw.decode(charset, errors='replace')
    except (LookupError, TypeError):
        raise ValueError('GMAIL_MESSAGE_CHARSET_UNSUPPORTED') from None


def mime_content(client, message_id, part, attachments, depth=0):
    if depth > 30:
        raise ValueError('GMAIL_MESSAGE_NESTING_TOO_DEEP')
    mime_type = part.get('mimeType', '').lower()
    meta = headers(part)
    details = part.get('body', {})
    filename = part.get('filename')
    disposition = meta.get('content-disposition', '').partition(';')[0].strip().lower()
    if filename or disposition == 'attachment':
        attachments.append({'filename': filename or '', 'mime_type': mime_type, 'size': details.get('size', 0)})
        return '', False
    if mime_type in {'text/plain', 'text/html'}:
        attachment_id = details.get('attachmentId')
        if 'data' not in details and attachment_id:
            relative = f'/users/me/messages/{message_id}/attachments/{identifier(attachment_id)}'
            details = client.request('GET', relative)
            if 'data' not in details:
                raise ValueError('GMAIL_MESSAGE_BODY_INVALID')
        value = decoded_body(details.get('data', ''), meta.get('content-type', mime_type))
        if mime_type == 'text/html':
            parser = MailHTML()
            parser.feed(value)
            parser.close()
            return ''.join(parser.text).strip(), False
        return value, True
    children = part.get('parts', [])
    if mime_type == 'multipart/alternative':
        fallback, plain = '', False
        for child in children:
            text, is_plain = mime_content(client, message_id, child, attachments, depth + 1)
            if text and (is_plain or not fallback):
                fallback, plain = text, is_plain
            if plain:
                break
        return fallback, plain
    values = [mime_content(client, message_id, child, attachments, depth + 1) for child in children]
    return '\n\n'.join(value for value, _ in values if value), any(plain for _, plain in values)


def reply_headers(values, account, labels):
    if 'SENT' in labels or 'DRAFT' in labels:
        return None
    sender = addresses(values.get('from', ''))
    if account in {row.casefold() for row in sender}:
        return None
    parent_id = values.get('message-id', '').strip()
    if not MESSAGE_ID.fullmatch(parent_id):
        return None
    subject = str(clean_header('Subject', values.get('subject', '')))
    if not subject.strip():
        return None
    references = values.get('references', '')
    if not references:
        in_reply_to = values.get('in-reply-to', '').strip()
        references = in_reply_to if MESSAGE_ID.fullmatch(in_reply_to) else ''
    if MESSAGE_ID.sub('', references).strip():
        return None
    chain = MESSAGE_ID.findall(references) + [parent_id]
    recipient = ', '.join(addresses(values.get('reply-to') or values.get('from', '')))
    return {'recipient': recipient, 'parent_subject': subject, 'parent_message_id': parent_id, 'references': chain}


class GmailService:
    def __init__(self, profile_home, client=None):
        self.profile_home = Path(profile_home)
        self.root = self.profile_home / 'plugin-data' / 'wisp-core' / 'gmail'
        self.db = self.root / 'mail.sqlite3'
        self._client = client

    @property
    def client(self):
        if self._client is None:
            self._client = GmailClient(self.profile_home)
        return self._client

    @contextmanager
    def transaction(self):
        if any(path.is_symlink() for path in (self.db, *self.db.parents)):
            raise ValueError('GMAIL_STATE_SYMLINK_REJECTED')
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Secure the initial creation as well as databases opened by older releases.
        fd = os.open(self.db, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        os.chmod(self.db, 0o600)
        conn = sqlite3.connect(self.db, timeout=10, isolation_level=None)
        try:
            conn.execute('PRAGMA busy_timeout=10000')
            conn.execute('PRAGMA synchronous=FULL')
            conn.execute('BEGIN IMMEDIATE')
            conn.execute('CREATE TABLE IF NOT EXISTS mail_sessions (session TEXT PRIMARY KEY)')
            conn.execute('CREATE TABLE IF NOT EXISTS mail_threads (session TEXT, thread TEXT, source TEXT, '
                         'PRIMARY KEY (session, thread))')
            conn.execute('CREATE TABLE IF NOT EXISTS mail_drafts (id TEXT PRIMARY KEY, session TEXT, account TEXT, '
                         'thread TEXT, parent TEXT, draft TEXT, UNIQUE (session, account, thread, parent))')
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def status(self):
        return self.client.status()

    def enter_session(self, session_id):
        checked_session(session_id)
        with self.transaction() as conn:
            conn.execute('INSERT OR IGNORE INTO mail_sessions VALUES (?)', (session_id,))

    def is_mail_session(self, session_id):
        checked_session(session_id)
        if not self.db.exists():
            return False
        with self.transaction() as conn:
            return conn.execute('SELECT 1 FROM mail_sessions WHERE session=?', (session_id,)).fetchone() is not None

    def _account(self):
        profile = self.client.request('GET', '/users/me/profile')
        value = profile.get('emailAddress') if isinstance(profile, dict) else None
        if not isinstance(value, str):
            raise ValueError('GMAIL_ACCOUNT_UNAVAILABLE')
        mailbox = addresses(value)
        if len(mailbox) != 1:
            raise ValueError('GMAIL_ACCOUNT_UNAVAILABLE')
        return mailbox[0].casefold()

    def search(self, session_id, query):
        self.enter_session(session_id)
        if not isinstance(query, str) or not query.strip() or len(query) > 500:
            raise ValueError('GMAIL_SEARCH_QUERY_INVALID')
        params = urlencode({'q': query, 'maxResults': 20})
        result = self.client.request('GET', f'/users/me/threads?{params}')
        return {'threads': [{'id': identifier(item.get('id')), 'snippet': str(item.get('snippet', ''))[:1000]}
                           for item in result.get('threads', [])], 'next_page_token': result.get('nextPageToken')}

    def read_thread(self, session_id, thread_id, *, expected_account=None, with_metadata=False):
        if with_metadata:
            checked_session(session_id)
        else:
            self.enter_session(session_id)
        identifier(thread_id)
        account = self._account()
        if expected_account is not None and account != expected_account:
            raise ValueError('GMAIL_ACCOUNT_CHANGED')
        result = self.client.request('GET', f'/users/me/threads/{thread_id}?format=full')
        raw_messages = result.get('messages')
        if result.get('id') != thread_id or not isinstance(raw_messages, list) or not raw_messages:
            raise ValueError('GMAIL_THREAD_UNAVAILABLE')
        if len(raw_messages) > 200:
            raise ValueError('GMAIL_THREAD_TOO_LARGE')
        messages, parents, reviewable = [], {}, []
        size = 0
        for message in raw_messages:
            message_id = identifier(message.get('id'))
            if message.get('threadId') != thread_id or not isinstance(message.get('payload'), dict):
                raise ValueError('GMAIL_THREAD_RESPONSE_INVALID')
            payload = message['payload']
            values = headers(payload)
            attachments = []
            body, _ = mime_content(self.client, message_id, payload, attachments)
            size += len(body) + sum(len(value) for value in values.values())
            if size > MAX_THREAD_CHARS:
                raise ValueError('GMAIL_THREAD_TOO_LARGE')
            messages.append({'id': message_id, 'from': str(clean_header('From', values.get('from', ''))),
                'to': str(clean_header('To', values.get('to', ''))), 'reply_to': str(clean_header('Reply-To', values.get('reply-to', ''))),
                'subject': str(clean_header('Subject', values.get('subject', ''))), 'date': values.get('date', ''),
                'body': body, 'attachments': attachments})
            if with_metadata:
                messages[-1].update(internal_date=message.get('internalDate'),
                                    labels=message.get('labelIds', []),
                                    rfc_message_id=values.get('message-id', '').strip())
            try:
                parent = reply_headers(values, account, message.get('labelIds', []))
            except ValueError:
                parent = None
            if parent:
                parents[message_id] = parent
                if not set(message.get('labelIds', [])) & {'SPAM', 'TRASH'}:
                    reviewable.append(messages[-1])
        subject = messages[0]['subject']
        view = {'id': thread_id, 'subject': subject, 'messages': messages,
                'reply_message_id': next(reversed(parents), None)}
        if with_metadata:
            # Background case reads never enable an unrelated standalone reply draft.
            return {**view, 'account': account, 'parents': parents}
        source = {'account': account, 'subject': subject, 'parents': parents}
        with self.transaction() as conn:
            conn.execute('INSERT INTO mail_threads VALUES (?,?,?) ON CONFLICT(session,thread) DO UPDATE '
                         'SET source=excluded.source', (session_id, thread_id, json.dumps(source)))
        if reviewable and view['reply_message_id'] == reviewable[-1]['id']:
            from .case_secretary import review
            latest = reviewable[-1]
            sender = addresses(latest['from'])
            history = [row for row in reversed(reviewable[:-1]) if addresses(row['from']) == sender][:12]
            if guidance := review(latest, history=history):
                view['secretary_review'] = guidance
        return view

    @staticmethod
    def _public(row):
        return {field: row[field] for field in ('id', 'session_id', 'version', 'status', 'recipient', 'subject', 'body',
            'thread_id', 'message_id', 'sent_message_id', 'outgoing_message_id', 'error')}

    @staticmethod
    def _save(conn, row):
        conn.execute('UPDATE mail_drafts SET draft=? WHERE id=?', (json.dumps(row), row['id']))

    def _view(self, conn, row):
        if row['status'] == 'SENDING' and time.time() - row['sending_at'] >= SEND_PENDING_SECONDS:
            row.update(status='SEND_UNKNOWN', error='GMAIL_SEND_RECEIPT_UNKNOWN')
            self._save(conn, row)
        return row

    def _load(self, conn, session_id, draft_id, version=None, *, case_id=None):
        checked_session(session_id)
        if not isinstance(draft_id, str) or not DRAFT_ID.fullmatch(draft_id):
            raise ValueError('GMAIL_DRAFT_NOT_FOUND')
        match = conn.execute('SELECT draft FROM mail_drafts WHERE id=? AND session=?', (draft_id, session_id)).fetchone()
        if not match:
            raise ValueError('GMAIL_DRAFT_NOT_FOUND')
        result = json.loads(match[0])
        if result.get('case_id') != case_id:
            raise ValueError('GMAIL_CASE_APPROVAL_REQUIRED')
        if version is not None and (type(version) is not int or result['version'] != version):
            raise ValueError('GMAIL_DRAFT_VERSION_CONFLICT')
        return self._view(conn, result)

    def list_drafts(self, session_id):
        checked_session(session_id)
        with self.transaction() as conn:
            matches = conn.execute("SELECT draft FROM mail_drafts WHERE session=? AND json_extract(draft,'$.case_id') IS NULL "
                                   "ORDER BY rowid DESC LIMIT 50", (session_id,)).fetchall()
            return [self._public(self._view(conn, json.loads(row[0]))) for row in matches]

    def get_draft(self, session_id, draft_id):
        with self.transaction() as conn:
            return self._public(self._load(conn, session_id, draft_id))

    def propose_reply(self, session_id, thread_id, message_id, body):
        self.enter_session(session_id)
        identifier(thread_id)
        identifier(message_id)
        checked_body(body)
        with self.transaction() as conn:
            match = conn.execute('SELECT source FROM mail_threads WHERE session=? AND thread=?', (session_id, thread_id)).fetchone()
            if not match:
                raise ValueError('GMAIL_READ_THREAD_FIRST')
            source = json.loads(match[0])
            parent = source['parents'].get(message_id)
            if not parent:
                raise ValueError('GMAIL_REPLY_TARGET_INVALID')
            existing = conn.execute('SELECT draft FROM mail_drafts WHERE session=? AND account=? AND thread=? AND parent=?',
                                    (session_id, source['account'], thread_id, message_id)).fetchone()
            if existing:
                result = json.loads(existing[0])
                if result.get('case_id') is not None:
                    raise ValueError('GMAIL_CASE_APPROVAL_REQUIRED')
                return self._public(self._view(conn, result))
            draft = {**parent, 'id': uuid4().hex, 'session_id': session_id, 'version': 1, 'status': 'DRAFT',
                     'thread_id': thread_id, 'message_id': message_id, 'body': body, 'account': source['account'],
                     'subject': source['subject'] or parent['parent_subject'], 'sent_message_id': None,
                     'outgoing_message_id': None, 'error': None}
            conn.execute('INSERT INTO mail_drafts VALUES (?,?,?,?,?,?)',
                         (draft['id'], session_id, draft['account'], thread_id, message_id, json.dumps(draft)))
            return self._public(draft)

    def prepare_case_draft(self, session_id, case_id, draft, *, thread_id, account):
        """Stage the exact revision owned by a case. Normal Gmail actions cannot send it."""
        draft_id, version = draft['id'], draft['version']
        if not isinstance(draft_id, str) or not DRAFT_ID.fullmatch(draft_id) or type(version) is not int:
            raise ValueError('GMAIL_DRAFT_VERSION_CONFLICT')
        identifier(case_id)
        recipient = case_recipient(draft['recipient'])
        checked_body(draft['body'])
        attachments = draft.get('attachments', [])
        if attachments and not isinstance(self.client, GmailClient):
            raise ValueError('GMAIL_CASE_ATTACHMENTS_REQUIRE_NATIVE')
        if thread_id:
            view = self.read_thread(session_id, thread_id, expected_account=account, with_metadata=True)
            mailbox = view['account']
            parent_id = identifier(draft['parent_message_id'])
            parent_message = next((row for row in view['messages'] if row['id'] == parent_id), None)
            if not parent_message or case_recipient(parent_message['from']).casefold() != recipient.casefold():
                raise ValueError('GMAIL_CASE_CORRESPONDENT_CHANGED')
            parent = view['parents'].get(parent_id)
            subject = str(clean_header('Subject', draft['subject']))
            if not parent:
                raise ValueError('GMAIL_REPLY_TARGET_INVALID')
            if parent['parent_subject'] != subject:
                raise ValueError('GMAIL_CASE_SUBJECT_CHANGED')
        else:
            self.enter_session(session_id)
            mailbox, parent_id = self._account(), None
            subject = case_subject(draft['subject'])
            parent = {'parent_subject': subject, 'parent_message_id': None, 'references': []}
        if account and account != mailbox:
            raise ValueError('GMAIL_ACCOUNT_CHANGED')

        with self.transaction() as conn:
            row = {**parent, 'id': draft_id, 'session_id': session_id, 'case_id': case_id, 'account': mailbox,
                   'recipient': recipient, 'subject': subject, 'version': version, 'status': 'DRAFT',
                   'thread_id': thread_id, 'message_id': parent_id, 'body': draft['body'], 'sent_message_id': None,
                   'outgoing_message_id': None, 'error': None}
            if attachments:
                row['attachments'] = attachments
            # The SQL columns retain the original send lock even after an initial
            # draft has acquired a provider thread id in the JSON receipt.
            existing = conn.execute('SELECT draft FROM mail_drafts WHERE id=?', (draft_id,)).fetchone()
            if existing:
                current = self._load(conn, session_id, draft_id, case_id=case_id)
                if current['account'] != mailbox:
                    raise ValueError('GMAIL_ACCOUNT_CHANGED')
                if current['version'] >= version:
                    if (current['version'] != version or current['body'] != row['body']
                            or current.get('attachments', []) != attachments):
                        raise ValueError('GMAIL_DRAFT_VERSION_CONFLICT')
                    return
                if current['status'] not in {'DRAFT', 'SEND_REJECTED'}:
                    raise ValueError('GMAIL_DRAFT_NOT_EDITABLE')
                self._save(conn, row)
                return
            if parent_id and conn.execute(
                'SELECT 1 FROM mail_drafts WHERE session=? AND account=? AND thread=? AND parent=?',
                (session_id, mailbox, thread_id, parent_id),
            ).fetchone():
                raise ValueError('GMAIL_REPLY_DRAFT_ALREADY_EXISTS')
            conn.execute('INSERT INTO mail_drafts VALUES (?,?,?,?,?,?)',
                         (draft_id, session_id, mailbox, thread_id, parent_id, json.dumps(row)))

    def case_send_receipt(self, session_id, case_id, draft_id, version):
        with self.transaction() as conn:
            row = self._load(conn, session_id, draft_id, version, case_id=case_id)
            return {**self._public(row), 'account': row['account']}

    def inspect_case_send(self, session_id, case_id, *, draft_id=None, version=None, sent_id=None):
        """Recheck provider evidence without changing the send state or authorizing a send."""
        if not self.db.exists():
            return None
        if any(path.is_symlink() for path in (self.db, *self.db.parents)):
            raise ValueError('GMAIL_STATE_SYMLINK_REJECTED')
        if draft_id is None and sent_id is None:
            return None
        with closing(sqlite3.connect(self.db.absolute().as_uri() + '?mode=ro', uri=True, timeout=10)) as conn:
            if draft_id is not None:
                rows = conn.execute('SELECT draft FROM mail_drafts WHERE id=? AND session=? '
                                    "AND json_extract(draft,'$.case_id')=?", (draft_id, session_id, case_id))
            else:
                rows = conn.execute('SELECT draft FROM mail_drafts WHERE session=? '
                                    "AND json_extract(draft,'$.case_id')=? "
                                    "AND json_extract(draft,'$.sent_message_id')=?", (session_id, case_id, sent_id))
            matches = rows.fetchmany(2)
        if not matches:
            return None
        if len(matches) != 1:
            raise ValueError('GMAIL_SEND_RECEIPT_CONFLICT')
        row = json.loads(matches[0][0])
        if version is not None and row['version'] != version:
            raise ValueError('GMAIL_DRAFT_VERSION_CONFLICT')
        report = {'draft_version': row['version'], 'source': None}
        if not isinstance(self.client, GmailClient) or not row.get('outgoing_message_id'):
            return {**report, 'status': 'NOT_SENT' if row['status'] == 'DRAFT' else 'NO_NATIVE_RECEIPT'}
        if row['status'] == 'SEND_REJECTED':
            return {**report, 'status': 'NOT_SENT'}
        report['source'] = 'gmail-oauth'
        try:
            self._verify_native_case_send(row)
        except (GmailRequestError, OSError):
            return {**report, 'status': 'UNAVAILABLE'}
        except ValueError as error:
            return {**report, 'status': 'PENDING' if str(error) == RECEIPT_PENDING else 'MISMATCH'}
        checks = dict.fromkeys(RECEIPT_CHECKS, True)
        if row.get('attachments'):
            checks['approved_attachments'] = True
        return {**report, 'status': 'VERIFIED', 'checks': checks}

    def _verify_native_case_send(self, row):
        outgoing_id = row['outgoing_message_id']
        if not MESSAGE_ID.fullmatch(outgoing_id or ''):
            raise ValueError(RECEIPT_MISMATCH)
        account = row['account']
        if self._account() != account:
            raise ValueError('GMAIL_ACCOUNT_CHANGED')
        thread_id = row['thread_id']
        if thread_id is None:
            # Only an initial message missing its POST acknowledgement needs
            # Gmail search. Known threads can be read before search is indexed.
            query = urlencode({'q': f'in:sent rfc822msgid:{outgoing_id[1:-1]}', 'maxResults': 2})
            matches = self.client.request('GET', f'/users/me/threads?{query}')
            threads = matches.get('threads', [])
            if (not isinstance(threads, list) or matches.get('nextPageToken') or len(threads) > 1
                    or (threads and not isinstance(threads[0], dict))):
                raise ValueError(RECEIPT_MISMATCH)
            if not threads:
                raise ValueError(RECEIPT_PENDING)
            thread_id = threads[0].get('id')
        identifier(thread_id)
        query = urlencode({'format': 'metadata', 'metadataHeaders': 'Message-ID'})
        thread = self.client.request('GET', f'/users/me/threads/{thread_id}?{query}')
        messages = thread.get('messages')
        if thread.get('id') != thread_id or not isinstance(messages, list) or len(messages) > 200:
            raise ValueError(RECEIPT_MISMATCH)
        rfc_ids = {}
        for message in messages:
            if not isinstance(message, dict) or message.get('threadId') != thread_id:
                raise ValueError(RECEIPT_MISMATCH)
            mid = identifier(message.get('id'))
            payload = message.get('payload')
            if mid in rfc_ids or not isinstance(payload, dict):
                raise ValueError(RECEIPT_MISMATCH)
            fields = payload.get('headers', [])
            if not isinstance(fields, list) or any(not isinstance(field, dict) for field in fields):
                raise ValueError(RECEIPT_MISMATCH)
            ids = [field.get('value') for field in fields if str(field.get('name')).casefold() == 'message-id']
            if len(ids) > 1 or (ids and not isinstance(ids[0], str)):
                raise ValueError(RECEIPT_MISMATCH)
            rfc_ids[mid] = (ids[0].strip() if ids else None, message.get('labelIds', []))
        candidates = [(mid, labels) for mid, (rfc_id, labels) in rfc_ids.items() if rfc_id == outgoing_id]
        expected_id = row['sent_message_id']
        if not candidates and expected_id not in rfc_ids:
            raise ValueError(RECEIPT_PENDING)
        if len(candidates) != 1:
            raise ValueError(RECEIPT_MISMATCH)
        mid, labels = candidates[0]
        if (not isinstance(labels, list) or 'SENT' not in labels or 'DRAFT' in labels
                or (expected_id and expected_id != mid)):
            raise ValueError(RECEIPT_MISMATCH)
        parent_id = row['parent_message_id']
        if parent_id:
            parent = rfc_ids.get(row['message_id'])
            if not parent or parent[0] != parent_id:
                raise ValueError(RECEIPT_MISMATCH)

        response = self.client.request('GET', f'/users/me/messages/{mid}?format=raw')
        raw = response.get('raw')
        labels = response.get('labelIds')
        if (response.get('id') != mid or response.get('threadId') != thread_id
                or not isinstance(labels, list) or 'SENT' not in labels or 'DRAFT' in labels
                or not isinstance(raw, str)):
            raise ValueError(RECEIPT_MISMATCH)
        data = base64.b64decode(raw + '=' * (-len(raw) % 4), altchars=b'-_', validate=True)
        message = BytesParser(policy=policy.default).parsebytes(data)
        expected_headers = {'From': account, 'To': row['recipient']}
        for field, expected in expected_headers.items():
            values = message.get_all(field, [])
            if len(values) != 1 or case_recipient(str(values[0])).casefold() != expected.casefold():
                raise ValueError(RECEIPT_MISMATCH)
        if any(field in message for field in ('Cc', 'Bcc', 'Resent-To', 'Resent-Cc', 'Resent-Bcc')):
            raise ValueError(RECEIPT_MISMATCH)
        for field, expected in (('Message-ID', outgoing_id), ('Subject', row['parent_subject']),
                                ('In-Reply-To', parent_id)):
            if [str(value) for value in message.get_all(field, [])] != ([] if expected is None else [expected]):
                raise ValueError(RECEIPT_MISMATCH)
        references = [str(value).split() for value in message.get_all('References', [])]
        if references != ([row['references']] if parent_id else []):
            raise ValueError(RECEIPT_MISMATCH)
        approved = row.get('attachments', [])
        body = message
        if approved:
            if (message.get_content_type() != 'multipart/mixed' or not message.is_multipart()
                    or len(message.get_all('Content-Type', [])) != 1 or message.get_filename() is not None
                    or 'Content-Disposition' in message or 'Content-Transfer-Encoding' in message
                    or (message.preamble or '').strip() or (message.epilogue or '').strip()):
                raise ValueError(RECEIPT_MISMATCH)
            body, *parts = message.iter_parts()
            if len(parts) != len(approved):
                raise ValueError(RECEIPT_MISMATCH)
            for part, expected in zip(parts, approved):
                if (part.is_multipart() or len(part.get_all('Content-Type', [])) != 1
                        or len(part.get_all('Content-Disposition', [])) != 1
                        or part.get_content_disposition() != 'attachment'
                        or len(part.get_all('Content-Transfer-Encoding', [])) > 1):
                    raise ValueError(RECEIPT_MISMATCH)
                data = part.get_payload(decode=True)
                if (not isinstance(data, bytes) or part.defects
                        or any(value.defects for _, value in part.items())
                        or image_descriptor(part.get_filename(), part.get_content_type(), data) != expected):
                    raise ValueError(RECEIPT_MISMATCH)
        if (body.get_content_type() != 'text/plain' or len(body.get_all('Content-Type', [])) != 1
                or body.is_multipart() or body.get_filename() is not None or 'Content-Disposition' in body
                or len(body.get_all('Content-Transfer-Encoding', [])) > 1):
            raise ValueError(RECEIPT_MISMATCH)
        # SMTP serializes line endings as CRLF and appends a terminal line
        # ending when absent. No trimming, whitespace folding or HTML fallback.
        expected = mail_line_endings(row['body'])
        if not expected.endswith('\n'):
            expected += '\n'
        try:
            actual = body.get_content(errors='strict')
        except (LookupError, UnicodeError, TypeError):
            raise ValueError(RECEIPT_MISMATCH) from None
        if message.defects or body.defects or mail_line_endings(actual) != expected:
            raise ValueError(RECEIPT_MISMATCH)
        return thread_id, mid

    def _persist_native_case_verification(self, row):
        # Provider reads stay outside the SQLite write transaction.
        try:
            thread_id, sent_id = self._verify_native_case_send(row)
        except (ValueError, OSError):
            return self.case_send_receipt(row['session_id'], row['case_id'], row['id'], row['version'])
        with self.transaction() as conn:
            current = self._load(conn, row['session_id'], row['id'], row['version'], case_id=row['case_id'])
            if current['status'] == 'SEND_UNKNOWN' and current['outgoing_message_id'] == row['outgoing_message_id']:
                current.update(status='SENT', error=None, thread_id=thread_id, sent_message_id=sent_id)
                self._save(conn, current)
            return {**self._public(current), 'account': current['account']}

    def reconcile_case_send(self, session_id, case_id, draft_id, version):
        if isinstance(self.client, GmailClient):
            with self.transaction() as conn:
                row = self._load(conn, session_id, draft_id, version, case_id=case_id)
            if row['status'] == 'SEND_UNKNOWN':
                return self._persist_native_case_verification(row)
            return {**self._public(row), 'account': row['account']}

        receipt = self.case_send_receipt(session_id, case_id, draft_id, version)
        outgoing_id = receipt['outgoing_message_id']
        if receipt['status'] != 'SEND_UNKNOWN' or not outgoing_id or not MESSAGE_ID.fullmatch(outgoing_id):
            return receipt
        account = receipt['account']
        if receipt['thread_id']:
            thread_id = receipt['thread_id']
        else:
            if self._account() != account:
                raise ValueError('GMAIL_ACCOUNT_CHANGED')
            matches = self.search(session_id, f'in:sent rfc822msgid:{outgoing_id[1:-1]}')
            if len(matches['threads']) != 1 or matches['next_page_token']:
                return receipt
            thread_id = matches['threads'][0]['id']

        thread = self.read_thread(session_id, thread_id, expected_account=account, with_metadata=True)
        matching = [row for row in thread['messages']
                    if 'SENT' in row['labels'] and row['rfc_message_id'] == outgoing_id
                    and case_recipient(row['from']).casefold() == account
                    and case_recipient(row['to']).casefold() == receipt['recipient'].casefold()]
        if len(matching) != 1:
            return receipt
        with self.transaction() as conn:
            current = self._load(conn, session_id, draft_id, version, case_id=case_id)
            if current['status'] == 'SEND_UNKNOWN' and current['outgoing_message_id'] == outgoing_id:
                current.update(status='SENT', error=None, sent_message_id=matching[0]['id'], thread_id=thread_id)
                self._save(conn, current)
            return {**self._public(current), 'account': current['account']}

    def edit_draft(self, session_id, draft_id, version, body):
        self.enter_session(session_id)
        checked_body(body)
        if type(version) is not int:
            raise ValueError('GMAIL_DRAFT_VERSION_CONFLICT')
        with self.transaction() as conn:
            draft = self._load(conn, session_id, draft_id, version)
            if draft['status'] not in {'DRAFT', 'SEND_REJECTED'}:
                raise ValueError('GMAIL_DRAFT_NOT_EDITABLE')
            draft.update(body=body, version=version + 1, status='DRAFT', outgoing_message_id=None, error=None)
            self._save(conn, draft)
            return self._public(draft)

    @staticmethod
    def _encode(draft, outgoing_id, images):
        message = EmailMessage(policy=policy.SMTP)
        message['From'] = draft['account']
        message['To'] = draft['recipient']
        message['Subject'] = draft['parent_subject']
        if draft['parent_message_id']:
            message['In-Reply-To'] = draft['parent_message_id']
            message['References'] = ' '.join(draft['references'])
        message['Message-ID'] = outgoing_id
        message['Date'] = formatdate(usegmt=True)
        message.set_content(draft['body'])
        for image in images:
            maintype, subtype = image.mime_type.split('/')
            message.add_attachment(image.data, maintype=maintype, subtype=subtype, filename=image.filename)
        raw = base64.urlsafe_b64encode(message.as_bytes()).decode('ascii')
        if images and len(raw) > MAX_IMAGE_MAIL_RAW:
            raise ValueError('GMAIL_CASE_ATTACHMENT_MAIL_LIMIT')
        encoded = {'raw': raw}
        if draft['thread_id']:
            encoded['threadId'] = draft['thread_id']
        return encoded

    def approve_send(self, session_id, draft_id, version, *, case_id=None, images=()):
        if type(version) is not int:
            raise ValueError('GMAIL_DRAFT_VERSION_CONFLICT')
        with self.transaction() as conn:
            draft = self._load(conn, session_id, draft_id, version, case_id=case_id)
            if draft['status'] != 'DRAFT':
                raise ValueError('GMAIL_DRAFT_NOT_SENDABLE')
        if [image.descriptor() for image in images] != draft.get('attachments', []):
            raise ValueError('GMAIL_CASE_ATTACHMENT_CONTENT_MISMATCH')
        self.enter_session(session_id)
        if self._account() != draft['account']:
            raise ValueError('GMAIL_ACCOUNT_CHANGED')
        outgoing_id = f'<{uuid4().hex}@wisp.local>'
        body = self._encode(draft, outgoing_id, images)
        with self.transaction() as conn:
            current = self._load(conn, session_id, draft_id, version, case_id=case_id)
            if current['status'] != 'DRAFT':
                raise ValueError('GMAIL_DRAFT_NOT_SENDABLE')
            # Refuse another version or another chat's card whose reply to the same
            # original message might already be on its way to Gmail.
            candidates = conn.execute('SELECT draft FROM mail_drafts WHERE account=? AND thread=? AND parent=? AND id<>?',
                (current['account'], current['thread_id'], current['message_id'], draft_id)).fetchall()
            if any(json.loads(row[0])['status'] in {'SENDING', 'SENT', 'SEND_UNKNOWN'} for row in candidates):
                raise ValueError('GMAIL_REPLY_ALREADY_ATTEMPTED')
            current.update(status='SENDING', sending_at=time.time(), outgoing_message_id=outgoing_id, error=None)
            self._save(conn, current)

        native_case = case_id is not None and isinstance(self.client, GmailClient)
        status, sent_id, error_code = 'SEND_UNKNOWN', None, 'GMAIL_SEND_RECEIPT_UNKNOWN'
        thread_id = current['thread_id']
        try:
            response = self.client.request('POST', '/users/me/messages/send', body)
            if isinstance(response, dict) and (thread_id is None or response.get('threadId') == thread_id):
                candidate_thread = identifier(response.get('threadId'))
                sent_id = identifier(response.get('id'))
                thread_id = candidate_thread
                if not native_case:
                    status, error_code = 'SENT', None
        except (ValueError, OSError) as error:
            if getattr(error, 'dispatched', True) is False:
                status, error_code = 'SEND_REJECTED', 'GMAIL_SEND_NOT_DISPATCHED'
            elif getattr(error, 'status_code', None) in {400, 401, 403, 404, 413, 429}:
                status, error_code = 'SEND_REJECTED', 'GMAIL_SEND_PROVIDER_REJECTED'
        with self.transaction() as conn:
            current = self._load(conn, session_id, draft_id, version, case_id=case_id)
            if current['outgoing_message_id'] != outgoing_id:
                raise ValueError('GMAIL_SEND_RECEIPT_CONFLICT')
            if current['status'] == 'SENT':
                # An exact inbox reconciliation can finish while the original
                # POST is still pending. A later network error is weaker evidence.
                return self._public(current)
            current.update(status=status, error=error_code, sent_message_id=sent_id, thread_id=thread_id)
            self._save(conn, current)
        if native_case and sent_id is not None:
            return self._public(self._persist_native_case_verification(current))
        return self._public(current)
