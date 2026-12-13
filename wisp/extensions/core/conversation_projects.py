"""Project labels for existing conversations in the authenticated Wisp profile."""

from contextlib import contextmanager
from pathlib import PurePosixPath, PureWindowsPath
import sqlite3
from typing import Literal
import unicodedata

from fastapi import HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from .workspace_names import sensitive_component


MAX_LABEL = 80


def project_label(value):
    label = unicodedata.normalize('NFC', value).strip()
    if (not 1 <= len(label) <= MAX_LABEL or '/' in label or '\\' in label or
            any(unicodedata.category(char).startswith('C') for char in value)):
        raise ValueError('PROJECT_LABEL_INVALID')
    return label


def workspace_label(path):
    if not isinstance(path, str) or not path:
        return None
    directory = PureWindowsPath(path) if PureWindowsPath(path).drive else PurePosixPath(path)
    if not directory.is_absolute() or sensitive_component(directory.name):
        return None
    try:
        return project_label(directory.name)
    except ValueError:
        return None


def lineage(row):
    return list(dict.fromkeys([*(row.get('_lineage_ids') or ()), row['id']]))


def find_conversation(db, session):
    rows = db.list_sessions_rich(id_query=session, limit=20, order_by_last_active=True,
                                 compact_rows=True, exclude_sources=['cron'], include_archived=True)
    return next((row for row in rows if session in lineage(row)), None)


@contextmanager
def session_db(store):
    from hermes_state import SessionDB

    path = store.root.parent.parent / 'state.db'
    if not path.is_file():
        yield None
        return
    if path.is_symlink():
        raise ValueError('CONVERSATION_STORE_UNAVAILABLE')
    db = SessionDB(path, read_only=True)
    try:
        yield db
    finally:
        db.close()


def describe(store, rows):
    if not rows:
        return []
    ids = list(dict.fromkeys(session for row in rows for session in lineage(row)))
    manual, workspace, repos = {}, {}, {}
    with store.connection(immediate=False) as conn:
        has_picker = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                  "AND name='workspace_selection'").fetchone()
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            keys = ','.join('?' for _ in chunk)
            manual.update(conn.execute(f'SELECT session,label FROM conversation_projects WHERE session IN ({keys})', chunk))
            if has_picker:
                workspace.update(conn.execute("SELECT session,json_extract(body,'$.primary') FROM workspace_selection "
                                              f'WHERE session IN ({keys})', chunk))
            for session, path in conn.execute("SELECT session,json_extract(body,'$.repo') FROM tasks "
                    f"WHERE session IN ({keys}) AND json_extract(body,'$.repo') <> '' "
                    "ORDER BY json_extract(body,'$.updated_at') DESC, id DESC", chunk):
                repos.setdefault(session, path)

    entries = []
    for row in rows:
        segments = lineage(row)
        key = segments[0]
        if key in manual:
            label, source = manual[key], 'manual'
        else:
            recent = [row['id'], *reversed(segments)]
            paths = ([workspace.get(session) for session in recent] + [repos.get(session) for session in recent]
                     + [row.get('git_repo_root')])
            label = next((name for path in paths if (name := workspace_label(path))), None)
            source = 'workspace' if label else 'unfiled'
        entries.append({'id': row['id'], 'key': key, 'title': (row.get('title') or '').strip()[:240],
                        'project': label, 'group': label.casefold() if label else None, 'source': source})
    return entries


class Assignment(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    session_id: str = Field(min_length=1, max_length=256)
    mode: Literal['named', 'unfiled', 'workspace']
    label: str | None = Field(default=None, max_length=MAX_LABEL)


def mount(router, get_store):
    @router.get('/task-catalogue')
    def task_catalogue(offset: int = Query(default=0, ge=0),
                       limit: int = Query(default=40, ge=1, le=100)):
        # Keep cards reachable even after a conversation leaves the recent list.
        try:
            with get_store().connection(immediate=False) as conn:
                rows = conn.execute("""SELECT id, session, substr(json_extract(body, '$.objective'), 1, 240),
                        coalesce(json_extract(body, '$.integration.status'), json_extract(body, '$.status'))
                    FROM tasks ORDER BY rowid DESC LIMIT ? OFFSET ?""", (limit + 1, offset)).fetchall()
            return {'items': [dict(zip(('objective_id', 'session_id', 'objective', 'status'), row))
                              for row in rows[:limit]],
                    'next_offset': offset + limit if len(rows) > limit else None}
        except (sqlite3.Error, OSError, ValueError):
            raise HTTPException(503, 'TASK_STORE_UNAVAILABLE') from None

    @router.get('/conversation-projects')
    def list_projects(focused: str | None = Query(default=None, min_length=1, max_length=256),
                      offset: int = Query(default=0, ge=0), limit: int = Query(default=50, ge=1, le=100)):
        try:
            store = get_store()
            with session_db(store) as db:
                if db is None:
                    return {'items': [], 'focused': None, 'next_offset': None}
                rows = db.list_sessions_rich(limit=limit + 1, offset=offset, compact_rows=True,
                                             order_by_last_active=True, exclude_sources=['cron'])
                page = rows[:limit]
                current = next((row for row in page if focused in lineage(row)), None)
                if focused and current is None:
                    current = find_conversation(db, focused)
            items = describe(store, page + ([current] if current is not None else []))
            return {'items': items[:len(page)], 'focused': items[-1] if current is not None else None,
                    'next_offset': offset + limit if len(rows) > limit else None}
        except (sqlite3.Error, OSError, ValueError):
            raise HTTPException(503, 'CONVERSATION_STORE_UNAVAILABLE') from None

    @router.put('/conversation-projects')
    def assign_project(body: Assignment):
        try:
            if (body.mode == 'named') != (body.label is not None):
                raise ValueError('PROJECT_LABEL_INVALID')
            label = project_label(body.label) if body.label is not None else None
        except ValueError:
            raise HTTPException(422, 'PROJECT_LABEL_INVALID') from None
        try:
            store = get_store()
            with session_db(store) as db:
                row = find_conversation(db, body.session_id) if db is not None else None
            if row is None:
                raise HTTPException(404, 'CONVERSATION_NOT_FOUND')
            key = lineage(row)[0]
            with store.connection() as conn:
                if body.mode == 'workspace':
                    conn.execute('DELETE FROM conversation_projects WHERE session=?', (key,))
                else:
                    conn.execute('INSERT INTO conversation_projects VALUES (?,?) ON CONFLICT(session) '
                                 'DO UPDATE SET label=excluded.label', (key, label))
            return describe(store, [row])[0]
        except (sqlite3.Error, OSError, ValueError):
            raise HTTPException(503, 'CONVERSATION_STORE_UNAVAILABLE') from None
