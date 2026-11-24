"""Profile-local Gmail inbox context and a versioned reply authorization gate."""
import base64
import binascii
from contextlib import contextmanager
from email import policy
from email.message import EmailMessage
from email.parser import HeaderParser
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


MAX_THREAD_CHARS = 150_000
MAX_REPLY_CHARS = 32_000
# Longer than a normal transport request. The original caller can still record a
# valid late receipt, but a reopening client never replays a claimed attempt.
SEND_PENDING_SECONDS = 120
GMAIL_ID = re.compile(r'[A-Za-z0-9_-]{1,128}')
MESSAGE_ID = re.compile(r'<[^<>\s@]+@[^<>\s@]+>')
DRAFT_ID = re.compile(r'[a-f0-9]{32}')
HEADER_PARSER = HeaderParser(policy=policy.default)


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


class MailHTML(HTMLParser):
    BLOCK = {'br', 'div', 'hr', 'li', 'p', 'table', 'tr', 'blockquote', 'h1', 'h2', 'h3', 'pre'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = set()
        self.text = []

    def handle_starttag(self, tag, attrs):
        if tag in {'script', 'style', 'head', 'template'}:
            self.skip.add(tag)
        if not self.skip and tag in self.BLOCK:
            self.text.append('\n')

    def handle_endtag(self, tag):
        self.skip.discard(tag)
        if not self.skip and tag in self.BLOCK:
            self.text.append('\n')

    def handle_data(self, data):
        if not self.skip:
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
            from .gmail_oauth import GmailClient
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

    def read_thread(self, session_id, thread_id):
        self.enter_session(session_id)
        identifier(thread_id)
        account = self._account()
        result = self.client.request('GET', f'/users/me/threads/{thread_id}?format=full')
        raw_messages = result.get('messages')
        if result.get('id') != thread_id or not isinstance(raw_messages, list) or not raw_messages:
            raise ValueError('GMAIL_THREAD_UNAVAILABLE')
        if len(raw_messages) > 200:
            raise ValueError('GMAIL_THREAD_TOO_LARGE')
        messages, parents = [], {}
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
            try:
                parent = reply_headers(values, account, message.get('labelIds', []))
            except ValueError:
                parent = None
            if parent:
                parents[message_id] = parent
        subject = messages[0]['subject']
        source = {'account': account, 'subject': subject, 'parents': parents}
        with self.transaction() as conn:
            conn.execute('INSERT INTO mail_threads VALUES (?,?,?) ON CONFLICT(session,thread) DO UPDATE '
                         'SET source=excluded.source', (session_id, thread_id, json.dumps(source)))
        return {'id': thread_id, 'subject': subject, 'messages': messages,
                'reply_message_id': next(reversed(parents), None)}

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

    def _load(self, conn, session_id, draft_id, version=None):
        checked_session(session_id)
        if not isinstance(draft_id, str) or not DRAFT_ID.fullmatch(draft_id):
            raise ValueError('GMAIL_DRAFT_NOT_FOUND')
        match = conn.execute('SELECT draft FROM mail_drafts WHERE id=? AND session=?', (draft_id, session_id)).fetchone()
        if not match:
            raise ValueError('GMAIL_DRAFT_NOT_FOUND')
        result = json.loads(match[0])
        if version is not None and (type(version) is not int or result['version'] != version):
            raise ValueError('GMAIL_DRAFT_VERSION_CONFLICT')
        return self._view(conn, result)

    def list_drafts(self, session_id):
        checked_session(session_id)
        with self.transaction() as conn:
            matches = conn.execute('SELECT draft FROM mail_drafts WHERE session=? ORDER BY rowid DESC LIMIT 50', (session_id,)).fetchall()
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
                return self._public(self._view(conn, json.loads(existing[0])))
            draft = {**parent, 'id': uuid4().hex, 'session_id': session_id, 'version': 1, 'status': 'DRAFT',
                     'thread_id': thread_id, 'message_id': message_id, 'body': body, 'account': source['account'],
                     'subject': source['subject'] or parent['parent_subject'], 'sent_message_id': None,
                     'outgoing_message_id': None, 'error': None}
            conn.execute('INSERT INTO mail_drafts VALUES (?,?,?,?,?,?)',
                         (draft['id'], session_id, draft['account'], thread_id, message_id, json.dumps(draft)))
            return self._public(draft)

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
    def _encode(draft, outgoing_id):
        message = EmailMessage(policy=policy.SMTP)
        message['From'] = draft['account']
        message['To'] = draft['recipient']
        message['Subject'] = draft['parent_subject']
        message['In-Reply-To'] = draft['parent_message_id']
        message['References'] = ' '.join(draft['references'])
        message['Message-ID'] = outgoing_id
        message['Date'] = formatdate(usegmt=True)
        message.set_content(draft['body'])
        return {'threadId': draft['thread_id'], 'raw': base64.urlsafe_b64encode(message.as_bytes()).decode('ascii')}

    def approve_send(self, session_id, draft_id, version):
        if type(version) is not int:
            raise ValueError('GMAIL_DRAFT_VERSION_CONFLICT')
        with self.transaction() as conn:
            draft = self._load(conn, session_id, draft_id, version)
            if draft['status'] != 'DRAFT':
                raise ValueError('GMAIL_DRAFT_NOT_SENDABLE')
        self.enter_session(session_id)
        if self._account() != draft['account']:
            raise ValueError('GMAIL_ACCOUNT_CHANGED')
        outgoing_id = f'<{uuid4().hex}@wisp.local>'
        body = self._encode(draft, outgoing_id)
        with self.transaction() as conn:
            current = self._load(conn, session_id, draft_id, version)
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

        status, sent_id, error_code = 'SEND_UNKNOWN', None, 'GMAIL_SEND_RECEIPT_UNKNOWN'
        try:
            response = self.client.request('POST', '/users/me/messages/send', body)
            if isinstance(response, dict) and response.get('threadId') == current['thread_id']:
                sent_id = identifier(response.get('id'))
                status, error_code = 'SENT', None
        except (ValueError, OSError) as error:
            if getattr(error, 'dispatched', True) is False:
                status, error_code = 'SEND_REJECTED', 'GMAIL_SEND_NOT_DISPATCHED'
            elif getattr(error, 'status_code', None) in {400, 401, 403, 404, 413, 429}:
                status, error_code = 'SEND_REJECTED', 'GMAIL_SEND_PROVIDER_REJECTED'
        with self.transaction() as conn:
            current = self._load(conn, session_id, draft_id, version)
            current.update(status=status, error=error_code, sent_message_id=sent_id)
            self._save(conn, current)
            return self._public(current)
