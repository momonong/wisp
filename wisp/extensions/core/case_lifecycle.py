"""Profile-local mail case state, independent of the task worker's lifetime."""

from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import time
from uuid import uuid4

from . import case_advocacy
from .case_schedule import next_check
from .store import Store


WAITING_EXTERNAL = 'WAITING_EXTERNAL'
ACTION_REQUIRED_USER = 'ACTION_REQUIRED_USER'
ACTION_REQUIRED_ASSISTANT = 'ACTION_REQUIRED_ASSISTANT'
RESOLVED = 'RESOLVED'

CHECK_LEASE_SECONDS = 240
ID = re.compile(r'[A-Za-z0-9._-]{1,128}')
ERROR_CODE = re.compile(r'[A-Z][A-Z0-9_]{0,99}')


def _text(value, limit, error):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or '\0' in value:
        raise ValueError(error)
    return value


def _identifier(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError('CASE_MAIL_ID_INVALID')
    return value


def _address(value):
    email = _text(value, 254, 'CASE_ADDRESS_INVALID').strip().casefold()
    if not re.fullmatch(r"[^\s@<>(),;:\\]+@[^\s@<>(),;:\\]+", email):
        raise ValueError('CASE_ADDRESS_INVALID')
    return email


def _subject(value):
    value = _text(value, 998, 'CASE_SUBJECT_INVALID')
    if '\r' in value or '\n' in value:
        raise ValueError('CASE_SUBJECT_INVALID')
    return value


def _body(value):
    return _text(value, 60_000, 'CASE_BODY_INVALID')


def _error(value):
    if value is not None and (not isinstance(value, str) or not ERROR_CODE.fullmatch(value)):
        raise ValueError('CASE_ERROR_CODE_INVALID')
    return value


def _new_case(task_id, session_id, recipient, subject, now):
    return dict(task_id=task_id, session_id=session_id, version=0, recipient=_address(recipient),
                subject=_subject(subject), account=None, thread_id=None,
                lifecycle_state=ACTION_REQUIRED_USER, next_action='CONFIRM_DRAFT',
                updated_at=now, next_check_at=None, last_checked_at=None,
                last_check_attempt_at=None, last_check_error=None,
                sent_message_id=None, latest_inbound=None, questions=[], draft=None)


def _draft(case, body, parent=None):
    return dict(id=uuid4().hex, version=1, status='DRAFT', body=_body(body), error=None,
                parent_message_id=parent, recipient=case['recipient'], subject=case['subject'])


def _timestamp(date):
    if type(date) not in (int, float) or not 0 <= date <= 253402300799:
        raise ValueError('CASE_RECEIVED_AT_INVALID')
    return date


def _mail_record(message):
    body = message.get('body', '')
    if not isinstance(body, str) or len(body) > 210_000 or '\0' in body:
        raise ValueError('CASE_INBOUND_BODY_INVALID')
    record = dict(id=_identifier(message.get('id')), direction='inbound', body=body,
                  received_at=_timestamp(message.get('received_at')),
                  subject=_subject(message.get('subject') or '(No subject)'),
                  **{'from': _address(message.get('from'))})
    rfc_id = message.get('rfc_message_id')
    if rfc_id:
        if (not isinstance(rfc_id, str) or len(rfc_id) > 998
                or not re.fullmatch(r'<[^<>\s]+@[^<>\s]+>', rfc_id)):
            raise ValueError('CASE_RFC_MESSAGE_ID_INVALID')
        record['rfc_message_id'] = rfc_id
    return record


def _public(case):
    case.setdefault('version', 1)
    draft = case['draft']
    if draft and (draft['status'] == 'SENT' or case['lifecycle_state'] == RESOLVED):
        return {**case, 'draft': None}
    return case


class CaseStore:
    def __init__(self, path, *, clock=time.time):
        if isinstance(path, Store):
            self.store = path
        else:
            path = self._db_path(path)
            self.store = Store(path.parent)
        self.clock = clock
        with self.store.connection() as conn:
            conn.execute('''CREATE TABLE IF NOT EXISTS case_lifecycles (
                task_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, account TEXT, thread_id TEXT,
                next_check_at REAL, lease TEXT, lease_until REAL, body TEXT NOT NULL,
                UNIQUE(account, thread_id))''')
            conn.execute('CREATE UNIQUE INDEX IF NOT EXISTS case_session_unique ON case_lifecycles(session_id)')
            conn.execute('''CREATE INDEX IF NOT EXISTS case_due ON case_lifecycles(next_check_at)
                            WHERE next_check_at IS NOT NULL''')
            conn.execute('''CREATE TABLE IF NOT EXISTS case_mail_records (
                task_id TEXT NOT NULL, message_id TEXT NOT NULL, body TEXT NOT NULL,
                PRIMARY KEY(task_id, message_id))''')
            conn.execute('''CREATE TABLE IF NOT EXISTS case_draft_history (
                task_id TEXT NOT NULL, draft_id TEXT NOT NULL, body TEXT NOT NULL,
                PRIMARY KEY(task_id, draft_id))''')

            conn.execute("CREATE TABLE IF NOT EXISTS case_migrations (name TEXT PRIMARY KEY)")
            if conn.execute("INSERT OR IGNORE INTO case_migrations VALUES ('taipei-checks-v11')").rowcount:
                now = self.clock()
                slot = next_check(now)
                conn.execute("""UPDATE case_lifecycles SET next_check_at=?,
                    body=json_set(body,'$.next_check_at',?)
                    WHERE next_check_at>? AND (lease_until IS NULL OR lease_until<=?)""", (slot, slot, now, now))
            self._init_notices(conn)

    @staticmethod
    def _init_notices(conn):
        if conn.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='case_notice_events'").fetchone():
            return
        conn.execute("""CREATE TABLE case_notice_events (
            task_id TEXT NOT NULL, case_version INTEGER NOT NULL, occurred_at REAL NOT NULL,
            kind TEXT NOT NULL CHECK(kind IN ('DRAFT_READY','REPLY_RECEIVED','SEND_REJECTED')),
            PRIMARY KEY(task_id, case_version))""")
        conn.execute("""INSERT INTO case_notice_events
            SELECT task_id, coalesce(json_extract(body,'$.version'), 1), json_extract(body,'$.updated_at'),
                   CASE WHEN json_extract(body,'$.draft.status')='SEND_REJECTED' THEN 'SEND_REJECTED'
                        WHEN json_extract(body,'$.latest_inbound.id') IS NOT NULL THEN 'REPLY_RECEIVED'
                        ELSE 'DRAFT_READY' END
            FROM case_lifecycles WHERE json_extract(body,'$.lifecycle_state')=?""", (ACTION_REQUIRED_USER,))

    def notifications(self):
        """Only the latest pending action per case for this profile. Keep earlier events in the database."""
        with self.store.connection(immediate=False) as conn:
            rows = conn.execute("""SELECT notice.task_id, c.session_id, notice.case_version, notice.kind,
                         notice.occurred_at, count(*) OVER()
                FROM case_lifecycles c JOIN case_notice_events notice ON c.task_id=notice.task_id
                WHERE json_extract(c.body,'$.lifecycle_state')=?
                  AND notice.case_version=(SELECT max(n.case_version) FROM case_notice_events n WHERE n.task_id=c.task_id)
                ORDER BY notice.occurred_at DESC, notice.task_id LIMIT 30""", (ACTION_REQUIRED_USER,)).fetchall()
        return {'count': rows[0][5] if rows else 0,
                'pending': [dict(task_id=task, session_id=session, case_version=version, kind=kind, occurred_at=at)
                            for task, session, version, kind, at, _ in rows]}

    @staticmethod
    def _db_path(path):
        db = Path(path).absolute()
        if db.name != 'tasks.sqlite3':
            raise ValueError('CASE_DATABASE_INVALID')
        if any(part.is_symlink() for part in (db, *db.parents)):
            raise ValueError('STATE_SYMLINK_REJECTED')
        return db

    @staticmethod
    def _by_session(conn, session_id):
        row = conn.execute('SELECT body FROM case_lifecycles WHERE session_id=?', (session_id,)).fetchone()
        return _public(json.loads(row[0])) if row else None

    @classmethod
    def read_session(cls, path, session_id):
        """Read the durable case without initializing the store for ordinary chats."""
        db = cls._db_path(path)
        if not db.exists():
            return None
        with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True, timeout=10)) as conn:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='case_lifecycles'").fetchone():
                return cls._by_session(conn, session_id)
        return None

    @staticmethod
    def _read(conn, task_id, session_id):
        return conn.execute('SELECT body,lease,lease_until FROM case_lifecycles WHERE task_id=? AND session_id=?',
                            (task_id, session_id)).fetchone()

    @classmethod
    def _load(cls, conn, task_id, session_id):
        row = cls._read(conn, task_id, session_id)
        if not row:
            raise ValueError('CASE_NOT_FOUND')
        return json.loads(row[0])

    @staticmethod
    def _save(conn, case, *, advance=True, notice=None):
        if case['lifecycle_state'] != WAITING_EXTERNAL:
            case.pop('waiting_label', None)
        case['version'] = case.get('version', 1) + int(advance)
        try:
            conn.execute('''INSERT INTO case_lifecycles (task_id,session_id,account,thread_id,next_check_at,body)
                            VALUES (?,?,?,?,?,?) ON CONFLICT(task_id) DO UPDATE SET account=excluded.account,
                            thread_id=excluded.thread_id,next_check_at=excluded.next_check_at,body=excluded.body''',
                         (case['task_id'], case['session_id'], case['account'], case['thread_id'],
                          case['next_check_at'], json.dumps(case, ensure_ascii=False)))
        except sqlite3.IntegrityError as error:
            if error.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_UNIQUE:
                raise ValueError('CASE_THREAD_ALREADY_BOUND') from None
            raise

        if notice is not None:
            conn.execute('INSERT INTO case_notice_events(task_id,case_version,occurred_at,kind) VALUES (?,?,?,?)',
                         (case['task_id'], case['version'], case['updated_at'], notice))

    @staticmethod
    def _record(conn, task_id, record):
        return bool(conn.execute('''INSERT INTO case_mail_records (task_id,message_id,body) VALUES (?,?,?)
                                   ON CONFLICT(task_id,message_id) DO NOTHING''',
                                 (task_id, record['id'], json.dumps(record, ensure_ascii=False))).rowcount)

    @staticmethod
    def _open(case):
        if case['lifecycle_state'] == RESOLVED:
            raise ValueError('CASE_CLOSED')

    @staticmethod
    def _current_draft(case, draft_id, version):
        draft = case['draft']
        if not draft or draft['id'] != draft_id or type(version) is not int or draft['version'] != version:
            raise ValueError('CASE_DRAFT_VERSION_CONFLICT')
        return draft

    def get(self, task_id, session_id):
        with self.store.connection(immediate=False) as conn:
            row = self._read(conn, task_id, session_id)
            return _public(json.loads(row[0])) if row else None

    def for_session(self, session_id):
        with self.store.connection(immediate=False) as conn:
            return self._by_session(conn, session_id)

    @staticmethod
    def _require_unbound_session(conn, session_id):
        if conn.execute('SELECT 1 FROM case_lifecycles WHERE session_id=?', (session_id,)).fetchone():
            raise ValueError('CASE_SESSION_ALREADY_BOUND')

    def messages(self, task_id, session_id):
        with self.store.connection(immediate=False) as conn:
            self._load(conn, task_id, session_id)
            rows = conn.execute('SELECT body FROM case_mail_records WHERE task_id=? ORDER BY rowid', (task_id,))
            return [json.loads(row[0]) for row in rows]

    def draft_history(self, task_id, session_id):
        with self.store.connection(immediate=False) as conn:
            self._load(conn, task_id, session_id)
            rows = conn.execute('SELECT body FROM case_draft_history WHERE task_id=? ORDER BY rowid', (task_id,))
            return [json.loads(row[0]) for row in rows]

    def start(self, task_id, session_id, recipient, subject, body, *, new_task=None):
        case = _new_case(task_id, session_id, recipient, subject, self.clock())
        case['draft'] = _draft(case, body)
        with self.store.connection() as conn:
            row = self._read(conn, task_id, session_id)
            if row:
                existing = json.loads(row[0])
                if (not existing['thread_id'] and existing['draft'] and existing['draft']['status'] == 'DRAFT'
                        and existing['draft']['version'] == 1 and existing['subject'] == case['subject']
                        and existing['recipient'] == case['recipient'] and existing['draft']['body'] == body):
                    return _public(existing)
                raise ValueError('CASE_ALREADY_EXISTS')
            self._require_unbound_session(conn, session_id)
            if new_task is None:
                Store._load(conn, task_id, session_id)
            else:
                source = new_task.get('source') or {}
                if (new_task.get('objective_id') != task_id or new_task.get('session_id') != session_id
                        or new_task.get('workspace_mode') != 'general' or new_task.get('status') != 'DRAFT'
                        or source.get('session_id') != session_id or new_task.get('repo') is not None
                        or new_task.get('read_paths') != [] or new_task.get('allowed_commands') != []):
                    raise ValueError('CASE_TASK_INVALID')
                Store.insert_task(conn, new_task)
            self._save(conn, case, notice='DRAFT_READY')
        return _public(case)

    def edit_draft(self, task_id, session_id, draft_id, version, body):
        body = _body(body)
        with self.store.connection() as conn:
            case = self._load(conn, task_id, session_id)
            self._open(case)
            draft = self._current_draft(case, draft_id, version)
            if draft['status'] not in {'DRAFT', 'SEND_REJECTED'}:
                raise ValueError('CASE_DRAFT_NOT_EDITABLE')
            draft.update(body=body, version=version + 1, status='DRAFT', error=None)
            case['updated_at'] = self.clock()
            self._save(conn, case)
        return _public(case)

    def revise_advocacy(self, task_id, session_id, draft_id, version, facts):
        """Apply facts confirmed on the original card without granting send authority."""
        facts = case_advocacy.checked_facts(facts)
        with self.store.connection() as conn:
            case = self._load(conn, task_id, session_id)
            self._open(case)
            draft = self._current_draft(case, draft_id, version)
            inbound = case['latest_inbound']
            if (draft['status'] not in {'DRAFT', 'SEND_REJECTED'} or not inbound
                    or draft['parent_message_id'] != inbound['id']):
                raise ValueError('CASE_DRAFT_NOT_EDITABLE')
            evidence = {'source':'user', 'message_id':inbound['id'], 'facts':facts} if facts else None
            advice = case_advocacy.recommend(inbound, evidence, case['questions'])
            updated = dict(draft)
            if advice:
                updated.update(advice)
                updated.pop('alternate_body', None)
            elif updated.pop('advocacy', None):
                from .case_mail import suggest_reply
                updated['body'], _, alternative = suggest_reply(inbound['body'])
                if alternative:
                    updated['alternate_body'] = alternative
            if evidence != case.get('advocacy_evidence') or updated != draft:
                if evidence:
                    case['advocacy_evidence'] = evidence
                else:
                    case.pop('advocacy_evidence', None)
                updated.update(version=version + 1, status='DRAFT', error=None)
                case.update(draft=updated, updated_at=self.clock())
                self._save(conn, case)
        return _public(case)

    def claim_send(self, task_id, session_id, draft_id, version):
        with self.store.connection() as conn:
            case = self._load(conn, task_id, session_id)
            self._open(case)
            draft = self._current_draft(case, draft_id, version)
            if draft['status'] in {'SENDING', 'SEND_UNKNOWN', 'SENT'}:
                return _public(case), False
            if draft['status'] != 'DRAFT':
                raise ValueError('CASE_DRAFT_NOT_SENDABLE')
            draft.update(status='SENDING', error=None)
            case.update(lifecycle_state=ACTION_REQUIRED_ASSISTANT, next_action='SEND_IN_PROGRESS',
                        updated_at=self.clock())
            self._save(conn, case)
        return _public(case), True

    def _record_send(self, conn, case, account, thread_id, message_id, now, *, draft=None, received_at=None):
        account, thread_id, message_id = _address(account), _identifier(thread_id), _identifier(message_id)
        if case['thread_id'] and (case['thread_id'], case['account']) != (thread_id, account):
            raise ValueError('CASE_THREAD_MISMATCH')
        if not self._record(conn, case['task_id'], dict(id=message_id, direction='outbound',
                            body=draft['body'] if draft else None,
                            received_at=now if received_at is None else _timestamp(received_at),
                            subject=draft['subject'] if draft else case['subject'], **{'from': account})):
            raise ValueError('CASE_RECEIPT_CONFLICT')
        case.pop('waiting_label', None)
        case.update(account=account, thread_id=thread_id, sent_message_id=message_id, updated_at=now,
                    lifecycle_state=WAITING_EXTERNAL, next_action='WAIT_FOR_REPLY', next_check_at=next_check(now))

    def set_waiting_label(self, task_id, session_id, *, sent_message_id, label):
        """Label only the active waiting period for the given outbound receipt."""
        _identifier(sent_message_id)
        label = _text(label, 120, 'CASE_WAITING_LABEL_INVALID')
        if not label.isprintable():
            raise ValueError('CASE_WAITING_LABEL_INVALID')
        with self.store.connection() as conn:
            case = self._load(conn, task_id, session_id)
            if case['lifecycle_state'] != WAITING_EXTERNAL or case['sent_message_id'] != sent_message_id:
                raise ValueError('CASE_WAITING_LABEL_CONFLICT')
            if case.get('waiting_label') != label:
                case['waiting_label'] = label
                self._save(conn, case)
        return _public(case)

    def finish_send(self, task_id, session_id, draft_id, version, *,
                    account=None, thread_id=None, message_id=None, error=None, unknown=False):
        error = _error(error)
        if error is not None and any(value is not None for value in (account, thread_id, message_id)):
            raise ValueError('CASE_RECEIPT_CONFLICT')
        with self.store.connection() as conn:
            case = self._load(conn, task_id, session_id)
            draft = self._current_draft(case, draft_id, version)
            if draft['status'] == 'SENT':
                if error is None and (case['account'], case['thread_id'], case['sent_message_id']) != (
                        account, thread_id, message_id):
                    raise ValueError('CASE_RECEIPT_CONFLICT')
                return _public(case)
            self._open(case)
            if draft['status'] not in {'SENDING', 'SEND_UNKNOWN', 'SEND_REJECTED'}:
                raise ValueError('CASE_SEND_NOT_CLAIMED')
            if error is not None and (draft['status'] == 'SEND_REJECTED'
                                      or (draft['status'] == 'SEND_UNKNOWN' and unknown)):
                return _public(case)
            now = self.clock()
            if error is None:
                self._record_send(conn, case, account, thread_id, message_id, now, draft=draft)
                draft.update(status='SENT', error=None)
            elif unknown:
                draft.update(status='SEND_UNKNOWN', error=error)
                case.update(next_action='CHECK_SEND_RECEIPT', updated_at=now)
            else:
                draft.update(status='SEND_REJECTED', error=error)
                case.update(lifecycle_state=ACTION_REQUIRED_USER, next_action='CONFIRM_DRAFT', updated_at=now)
            self._save(conn, case, notice='SEND_REJECTED' if error and not unknown else None)
        return _public(case)

    def bind_sent(self, task_id, session_id, *, account, thread_id, message_id, recipient, subject,
                  received_at=None, initial_inbound=None, relay_verified=False):
        """Attach a verified historical send and any already received replies together."""
        now = self.clock()
        case = _new_case(task_id, session_id, recipient, subject, now)
        with self.store.connection() as conn:
            Store._load(conn, task_id, session_id)
            row = self._read(conn, task_id, session_id)
            if row:
                existing = json.loads(row[0])
                receipt = conn.execute('SELECT body FROM case_mail_records WHERE task_id=? AND message_id=?',
                                       (task_id, message_id)).fetchone()
                if ((existing['account'], existing['thread_id'], existing['recipient'])
                        != (_address(account), thread_id, case['recipient'])
                        or not receipt or json.loads(receipt[0])['direction'] != 'outbound'):
                    raise ValueError('CASE_ALREADY_EXISTS')
                case = existing
            else:
                self._require_unbound_session(conn, session_id)
                self._record_send(conn, case, account, thread_id, message_id, now, received_at=received_at)
                self._save(conn, case)
            if initial_inbound and case['lifecycle_state'] != RESOLVED:
                self._apply_inbound(conn, case, now, **initial_inbound)
            if relay_verified and case['lifecycle_state'] != RESOLVED:
                case['last_relay_check_at'] = now
                self._save(conn, case, advance=False)
        return _public(case)

    def due(self, *, limit=20, references_only=False):
        now = self.clock()
        with self.store.connection(immediate=False) as conn:
            columns = 'task_id,session_id' if references_only else 'body'
            rows = conn.execute(f'''SELECT {columns} FROM case_lifecycles WHERE next_check_at<=?
                                   AND (lease_until IS NULL OR lease_until<=?)
                                   ORDER BY next_check_at,task_id LIMIT ?''', (now, now, limit))
            if references_only:
                return [dict(task_id=task, session_id=session) for task, session in rows]
            return [_public(json.loads(row[0])) for row in rows]

    def pending_sends(self, *, limit=20):
        with self.store.connection(immediate=False) as conn:
            rows = conn.execute("""SELECT body FROM case_lifecycles
                                   WHERE json_extract(body,'$.draft.status') IN ('SENDING','SEND_UNKNOWN')
                                   ORDER BY json_extract(body,'$.updated_at'),task_id LIMIT ?""", (limit,))
            return [_public(json.loads(row[0])) for row in rows]

    def claim_check(self, task_id, session_id, *, force=False):
        now = self.clock()
        with self.store.connection() as conn:
            token = uuid4().hex
            result = conn.execute('''UPDATE case_lifecycles SET lease=?,lease_until=?
                                     WHERE task_id=? AND session_id=? AND next_check_at IS NOT NULL
                                     AND (? OR next_check_at<=?) AND (lease_until IS NULL OR lease_until<=?)''',
                                  (token, now + CHECK_LEASE_SECONDS, task_id, session_id, force, now, now))
            return token if result.rowcount else None

    def _check_claim(self, conn, task_id, session_id, claim, now):
        row = self._read(conn, task_id, session_id)
        if not row or not claim or row[1] != claim or row[2] <= now:
            raise ValueError('CASE_CHECK_STALE')
        return json.loads(row[0])

    def finish_check(self, task_id, session_id, claim, *, error=None, source=None):
        now, error = self.clock(), _error(error)
        with self.store.connection() as conn:
            case = self._check_claim(conn, task_id, session_id, claim, now)
            case.update(last_check_attempt_at=now, last_check_error=error,
                        next_check_at=next_check(now))
            if error is None:
                case['last_checked_at'] = now
                if source is not None:
                    case['last_check_source'] = source
            self._save(conn, case, advance=False)
            conn.execute('UPDATE case_lifecycles SET lease=NULL,lease_until=NULL WHERE task_id=?', (task_id,))
        return _public(case)

    def note_inbound(self, task_id, session_id, *, thread_id, account, messages, draft_body, questions,
                     parent_message_id, claim=None, alternate_body=None):
        now = self.clock()
        with self.store.connection() as conn:
            if claim is None:
                case = self._load(conn, task_id, session_id)
            else:
                case = self._check_claim(conn, task_id, session_id, claim, now)
            self._open(case)
            if not case['thread_id'] or (case['thread_id'], case['account']) != (thread_id, _address(account)):
                raise ValueError('CASE_THREAD_MISMATCH')
            self._apply_inbound(conn, case, now, messages=messages, draft_body=draft_body, questions=questions,
                                parent_message_id=parent_message_id, alternate_body=alternate_body)
        return _public(case)

    def _apply_inbound(self, conn, case, now, *, messages, draft_body, questions, parent_message_id,
                       alternate_body=None):
        records = [_mail_record(message) for message in messages]
        if any(record['from'] != case['recipient'] or record['from'] == case['account'] for record in records):
            raise ValueError('CASE_INBOUND_SENDER_INVALID')
        task_id = case['task_id']
        fresh = [record for record in records if self._record(conn, task_id, record)]
        if not fresh:
            return
        draft = case['draft']
        if draft and draft['status'] in {'SENDING', 'SEND_UNKNOWN'}:
            raise ValueError('CASE_SEND_PENDING')
        latest = max(reversed(fresh), key=lambda record: record['received_at'])
        previous = case['latest_inbound']
        if previous and latest['received_at'] < previous['received_at']:
            return
        if latest['id'] != parent_message_id:
            raise ValueError('CASE_INBOUND_PARENT_MISMATCH')
        if not isinstance(questions, list) or len(questions) > 25:
            raise ValueError('CASE_QUESTIONS_INVALID')
        questions = [_text(question, 1500, 'CASE_QUESTIONS_INVALID') for question in questions]
        advice = case_advocacy.recommend(latest, case.get('advocacy_evidence'), questions)
        suggestion = _draft(case, advice['body'] if advice else draft_body, latest['id'])
        suggestion['subject'] = latest['subject']
        if advice:
            suggestion['advocacy'] = advice['advocacy']
        elif alternate_body is not None:
            suggestion['alternate_body'] = _body(alternate_body)
        if draft and draft['status'] in {'DRAFT', 'SEND_REJECTED'} and draft['version'] > 1:
            archived = {**draft, 'superseded_by_message_id': latest['id'], 'superseded_at': now}
            conn.execute('INSERT INTO case_draft_history VALUES (?,?,?)',
                         (task_id, draft['id'], json.dumps(archived, ensure_ascii=False)))
        case.update(lifecycle_state=ACTION_REQUIRED_USER, next_action='CONFIRM_DRAFT',
                    latest_inbound=latest, draft=suggestion,
                    questions=questions,
                    updated_at=now)
        self._save(conn, case, notice='REPLY_RECEIVED')

    def resolve(self, task_id, session_id, *, expected_version):
        with self.store.connection() as conn:
            case = self._load(conn, task_id, session_id)
            if type(expected_version) is not int or expected_version != case.get('version', 1):
                raise ValueError('CASE_VERSION_CONFLICT')
            if case['lifecycle_state'] == RESOLVED:
                return _public(case)
            if case['draft'] and case['draft']['status'] in {'SENDING', 'SEND_UNKNOWN'}:
                raise ValueError('CASE_SEND_PENDING')
            case.update(lifecycle_state=RESOLVED, next_action='CLOSED', updated_at=self.clock(), next_check_at=None)
            self._save(conn, case)
            conn.execute('UPDATE case_lifecycles SET lease=NULL,lease_until=NULL WHERE task_id=?', (task_id,))
        return _public(case)
