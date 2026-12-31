"""Profile-local transactional task state. No credentials or chat transcripts."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sqlite3
import time

from . import conversation_briefs, general_goal, goal_alignment, history_evidence, memories


def _decode_task(body):
    task = json.loads(body)
    # v8 chat drafts could omit the implicit scope. Reads must show the same
    # specification that the next human action locks, without changing its version.
    if task.get('workspace_mode') == 'general' and task['status'] == 'DRAFT':
        general_goal.fill_delivery_scope(task['mode'], task['spec'])
    return task


class Store:
    def __init__(self, root):
        self.root = Path(root).absolute()
        for path in (self.root, *self.root.parents):
            if path.is_symlink():
                raise ValueError('STATE_SYMLINK_REJECTED')
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = self.root / 'tasks.sqlite3'
        if self.db.is_symlink():
            raise ValueError('STATE_SYMLINK_REJECTED')
        with self.connection() as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, session TEXT NOT NULL, body TEXT NOT NULL)')
            conn.execute('CREATE INDEX IF NOT EXISTS tasks_by_session ON tasks(session)')
            conn.execute('CREATE TABLE IF NOT EXISTS conversation_projects (session TEXT PRIMARY KEY, label TEXT)')
            conn.execute('CREATE TABLE IF NOT EXISTS conversation_project_choices (session TEXT PRIMARY KEY, group_id TEXT)')
            conn.execute('CREATE TABLE IF NOT EXISTS conversation_project_reservations (session TEXT PRIMARY KEY, '
                         'label TEXT, group_id TEXT, created_at REAL NOT NULL)')
            conn.execute('CREATE TABLE IF NOT EXISTS project_categories (category_key TEXT PRIMARY KEY, category TEXT NOT NULL)')
            conn.execute('CREATE TABLE IF NOT EXISTS project_folds (category TEXT PRIMARY KEY, '
                         'collapsed INTEGER NOT NULL, revision INTEGER NOT NULL)')
            # A paired phone can encounter a different profile at the same gateway.
            conn.execute('CREATE TABLE IF NOT EXISTS project_fold_scope AS '
                         'SELECT lower(hex(randomblob(16))) AS id')
            conn.execute(conversation_briefs.SCHEMA)
            conn.execute('CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY, task TEXT NOT NULL, at REAL NOT NULL, kind TEXT NOT NULL, body TEXT NOT NULL)')
            conn.execute('CREATE TABLE IF NOT EXISTS project_sharing (repo TEXT PRIMARY KEY, body TEXT NOT NULL)')
            conn.execute('CREATE TABLE IF NOT EXISTS task_notes (task TEXT NOT NULL, note_id TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY(task,note_id))')
            conn.execute('CREATE TABLE IF NOT EXISTS worker_pulse (task TEXT PRIMARY KEY, version INTEGER NOT NULL, pid INTEGER NOT NULL, observed REAL NOT NULL)')
            conn.execute('CREATE TABLE IF NOT EXISTS chat_model_requests (request_key TEXT NOT NULL, session TEXT NOT NULL, '
                         'provider TEXT NOT NULL, committed_at REAL, status TEXT NOT NULL, usage TEXT, '
                         'broker_request_id TEXT, broker_project_id TEXT, broker_usage_id TEXT)')
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS chat_model_inflight ON chat_model_requests(request_key) "
                         "WHERE status='inflight'")
            conn.execute(memories.SCHEMA)
            conn.execute(goal_alignment.SCHEMA)
            conn.execute(history_evidence.SCHEMA)
            if conn.execute('PRAGMA user_version').fetchone()[0] == 0:
                self._upgrade_waiting_clocks(conn)
                conn.execute('PRAGMA user_version=1')
        os.chmod(self.db, 0o600)

    @staticmethod
    def _upgrade_waiting_clocks(conn):
        # v4 kept the deadline live during an approval. Use the recorded request time,
        # never the current time: an old permission may have waited overnight.
        from . import execution_clock
        rows = conn.execute("SELECT id,body FROM tasks WHERE json_extract(body,'$.status')='WAITING_APPROVAL' "
                            "AND json_type(body,'$.active_since') IS NULL").fetchall()
        for ident, body in rows:
            task = json.loads(body)
            event = conn.execute("SELECT at FROM events WHERE task=? AND kind='check-awaiting-approval' "
                                 "AND json_extract(body,'$.version')=? ORDER BY seq DESC LIMIT 1",
                                 (ident, task['approval_version'])).fetchone()
            stopped_at = event[0] if event else task.get('started_at')
            if stopped_at is not None:
                task['status'] = 'RUNNING'
                execution_clock.freeze(task, stopped_at)
                task['status'] = 'WAITING_APPROVAL'
            else:
                task.update(active_since=None, deadline=None)
            conn.execute('UPDATE tasks SET body=? WHERE id=?', (json.dumps(task), ident))

    @contextmanager
    def connection(self, *, immediate=True):
        conn = sqlite3.connect(self.db, timeout=10, isolation_level=None)
        try:
            conn.execute('PRAGMA busy_timeout=10000')
            conn.execute('PRAGMA synchronous=FULL')
            conn.execute('BEGIN IMMEDIATE' if immediate else 'BEGIN')
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def conversation_brief_facts(self, roots, segments):
        saved, locked = {}, {}
        with self.connection(immediate=False) as conn:
            for chunk in conversation_briefs._chunks(roots):
                params = ','.join('?' for _ in chunk)
                saved.update((key, (title, summary)) for key, title, summary in conn.execute(
                    f'SELECT session,title,summary FROM conversation_briefs WHERE session IN ({params})', chunk))
            for chunk in conversation_briefs._chunks(segments):
                params = ','.join('?' for _ in chunk)
                for session, locked_at, seq, objective in conn.execute(
                        "SELECT session, coalesce(json_extract(body,'$.locked_at'),0), rowid, "
                        "substr(json_extract(body,'$.objective'),1,800) FROM tasks "
                        f"WHERE session IN ({params}) AND json_type(body,'$.locked_spec')='object' "
                        "AND coalesce(json_extract(body,'$.approval_actor'),'human')='human' "
                        "AND json_extract(body,'$.objective')<>'' "
                        "ORDER BY coalesce(json_extract(body,'$.locked_at'),0), rowid", chunk):
                    locked.setdefault(session, (locked_at, seq, objective))
        return saved, locked

    def save_conversation_brief(self, root, title, summary):
        with self.connection() as conn:
            result = conn.execute('INSERT INTO conversation_briefs (session,title,summary) VALUES (?,?,?) '
                                  'ON CONFLICT(session) DO NOTHING', (root, title, summary))
            return result.rowcount == 1

    def create(self, task):
        with self.connection() as conn:
            self.insert_task(conn, task)

    @staticmethod
    def insert_task(conn, task):
        # Check and insert under one write transaction. A second model turn
        # cannot open a runnable side card while the user is discussing a draft.
        if conn.execute("SELECT 1 FROM tasks WHERE session=? AND json_extract(body,'$.status')='DRAFT' LIMIT 1",
                        (task['session_id'],)).fetchone():
            raise ValueError('UPDATE_EXISTING_DRAFT')
        if Store._waiting_checkpoint(conn, task['session_id']):
            raise ValueError('CHECKPOINT_DECISION_REQUIRED')
        if Store._scope_waiter(conn, task['session_id']):
            raise ValueError('SCOPE_DECISION_PENDING')
        conn.execute('INSERT INTO tasks VALUES (?,?,?)', (task['objective_id'], task['session_id'], json.dumps(task)))
        Store.event(conn, task['objective_id'], 'draft-created' if task['status']=='DRAFT' else 'proposed', {'version': 1})

    @staticmethod
    def event(conn, ident, kind, data):
        conn.execute('INSERT INTO events(task,at,kind,body) VALUES (?,?,?,?)', (ident, time.time(), kind, json.dumps(data)))

    @staticmethod
    def _load(conn, ident, session=None):
        row = conn.execute('SELECT session,body FROM tasks WHERE id=?', (ident,)).fetchone()
        if not row:
            raise ValueError('TASK_NOT_FOUND')
        if session is not None and row[0] != session:
            raise ValueError('SESSION_MISMATCH')
        return _decode_task(row[1])

    def load(self, ident, session=None):
        with self.connection() as conn:
            return self._load(conn, ident, session)

    def update(self, ident, change, *, session=None, version=None, event=None):
        with self.connection() as conn:
            return self.update_in_transaction(conn, ident, change, session=session, version=version, event=event)

    def update_in_transaction(self, conn, ident, change, *, session=None, version=None, event=None):
        task = self._load(conn, ident, session)
        if version is not None and task['approval_version'] != version:
            raise ValueError('VERSION_CONFLICT')
        if change(task) is False:  # Explicit idempotent replay of a committed decision.
            return task
        task['updated_at'] = time.time()
        conn.execute('UPDATE tasks SET body=? WHERE id=?', (json.dumps(task), ident))
        if event:
            self.event(conn, ident, event(task) if callable(event) else event,
                       {'version': task['approval_version'], 'status': task['status']})
        return task

    def list(self, session):
        with self.connection() as conn:
            rows = conn.execute('SELECT body FROM tasks WHERE session=? ORDER BY rowid DESC LIMIT 50', (session,)).fetchall()
            return [_decode_task(row[0]) for row in rows]

    def conversation_tasks(self, sessions, limit, offset=0, *, include_notes=True):
        # Read a page and any requested notes at one point in time, including pre-compaction
        # sessions resolved by the server. Never reconcile or launch a worker here.
        with self.connection(immediate=False) as conn:
            rows = conn.execute("""SELECT id, session, body FROM tasks
                WHERE session IN (SELECT value FROM json_each(?))
                ORDER BY json_extract(body, '$.updated_at') DESC, rowid DESC LIMIT ? OFFSET ?""",
                (json.dumps(sessions), limit + 1, offset)).fetchall()
            tasks = []
            for ident, session, body in rows[:limit]:
                task = _decode_task(body)
                if task['session_id'] != session or task['objective_id'] != ident:
                    raise ValueError('TASK_SCOPE_CHANGED')
                notes = ()
                if include_notes:
                    notes = conn.execute('SELECT body FROM task_notes WHERE task=? ORDER BY rowid', (ident,))
                task['notes'] = [json.loads(row[0]) for row in notes]
                tasks.append(task)
        return tasks, len(rows) > limit

    def open_draft(self, session):
        with self.connection() as conn:
            return self.draft_in_transaction(conn, session)

    @staticmethod
    def draft_in_transaction(conn, session):
        row = conn.execute("SELECT id FROM tasks WHERE session=? AND json_extract(body,'$.status')='DRAFT' LIMIT 1",
                           (session,)).fetchone()
        return row[0] if row else None

    @staticmethod
    def _scope_waiter(conn, session):
        row = conn.execute("SELECT id FROM tasks WHERE session=? AND json_extract(body,'$.status')='WAITING_SCOPE_APPROVAL' "
                           "LIMIT 1", (session,)).fetchone()
        return row[0] if row else None

    def open_scope_decision(self, session):
        with self.connection() as conn:
            return self._scope_waiter(conn, session)

    @staticmethod
    def _waiting_checkpoint(conn, session):
        row = conn.execute("SELECT id FROM tasks WHERE session=? AND json_extract(body,'$.status')='WAITING_CHECKPOINT' "
                           "LIMIT 1", (session,)).fetchone()
        return row[0] if row else None

    def open_checkpoint(self, session):
        with self.connection() as conn:
            return self._waiting_checkpoint(conn, session)

    def events(self, ident, session):
        with self.connection() as conn:
            self._load(conn, ident, session)
            return [dict(seq=r[0], at=r[1], kind=r[2], data=json.loads(r[3])) for r in conn.execute(
                'SELECT seq,at,kind,body FROM events WHERE task=? ORDER BY seq DESC LIMIT 80', (ident,)).fetchall()][::-1]

    def notes(self, ident, session):
        with self.connection() as conn:
            self._load(conn, ident, session)
            return [json.loads(row[0]) for row in conn.execute('SELECT body FROM task_notes WHERE task=? ORDER BY rowid', (ident,))]

    def change_note(self, ident, session, version, note_id, change, event):
        with self.connection() as conn:
            task = self._load(conn, ident, session)
            if task['approval_version'] != version: raise ValueError('VERSION_CONFLICT')
            row = conn.execute('SELECT body FROM task_notes WHERE task=? AND note_id=?', (ident, note_id)).fetchone()
            old = json.loads(row[0]) if row else None
            previous_status = old['status'] if old else None
            value = change(task, old)
            body = json.dumps(value)
            if row and body == row[0]: return value
            if not row:
                count = conn.execute('SELECT count(*) FROM task_notes WHERE task=?', (ident,)).fetchone()[0]
                if count >= 32: raise ValueError('NOTE_LIMIT')
            conn.execute('INSERT INTO task_notes VALUES (?,?,?) ON CONFLICT(task,note_id) DO UPDATE SET body=excluded.body', (ident, note_id, body))
            self.event(conn, ident, event, {'version': version, 'note_id': note_id, 'note_revision': value['revision'],
                'status': value['status'], 'previous_status': previous_status, 'channel': value['last_updated_source']['channel']})
            return value

    def observe_worker(self, ident, version, pid, observed):
        # A compact receipt avoids rewriting the candidate baseline on every heartbeat.
        with self.connection() as conn:
            conn.execute("INSERT OR REPLACE INTO worker_pulse SELECT id,?,?,? FROM tasks WHERE id=? "
                         "AND json_extract(body,'$.approval_version')=? AND json_extract(body,'$.worker.pid')=? "
                         "AND json_extract(body,'$.status')='RUNNING'", (version, pid, observed, ident, version, pid))

    def last_worker_observation(self, ident, version, pid):
        with self.connection() as conn:
            row = conn.execute('SELECT observed FROM worker_pulse WHERE task=? AND version=? AND pid=?',
                               (ident, version, pid)).fetchone()
        return row[0] if row else None

    def usage_rows(self, session):
        # All of this session's history, not just the most recent 50 cards.
        # Project files, prompts, auth and other conversations are not selected.
        with self.connection() as conn:
            return conn.execute("SELECT json_extract(body,'$.provider'), json_extract(body,'$.model'), "
                "json_extract(body,'$.status'), json_extract(body,'$.requests_used'), json_extract(body,'$.requests') "
                "FROM tasks WHERE session=?", (session,)).fetchall()

    def append(self, ident, kind, data):
        with self.connection() as conn:
            self._load(conn, ident)
            self.event(conn, ident, kind, data)

    def project(self, repo, session):
        with self.connection() as conn:
            row = conn.execute('SELECT body FROM project_sharing WHERE repo=?', (repo,)).fetchone()
            sharing = json.loads(row[0]) if row else {'enabled': False, 'source': None}
            rows = conn.execute("SELECT body FROM tasks WHERE json_extract(body,'$.repo')=? AND (? OR session=?) "
                "ORDER BY json_extract(body,'$.updated_at') DESC LIMIT 21", (repo, sharing['enabled'], session)).fetchall()
            return sharing, [json.loads(row[0]) for row in rows[:20]], len(rows) > 20

    def set_project_sharing(self, ident, session, version, enabled, actor):
        with self.connection() as conn:
            task = self._load(conn, ident, session)
            if task['approval_version'] != version:
                raise ValueError('VERSION_CONFLICT')
            sharing = {'enabled': enabled, 'actor': actor, 'updated_at': time.time(),
                'source': {**task['source'], 'objective_id': ident, 'approval_version': version}}
            conn.execute('INSERT INTO project_sharing VALUES (?,?) ON CONFLICT(repo) DO UPDATE SET body=excluded.body',
                (task['repo'], json.dumps(sharing)))
            self.event(conn, ident, 'project-sharing-changed', {'enabled': enabled, 'actor': actor, 'version': version})
            return task['repo']
