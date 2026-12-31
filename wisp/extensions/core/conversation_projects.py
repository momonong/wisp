"""Project labels for existing conversations in the authenticated Wisp profile."""

from contextlib import closing, contextmanager
from hashlib import sha256
import json
import os
import re
import time
from pathlib import Path, PurePosixPath, PureWindowsPath
import sqlite3
from typing import Literal
import unicodedata

from fastapi import HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from . import memories
from .conversation_progress import LatestTasks, task_rows
from .workspace_names import sensitive_component


MAX_LABEL = 80
REVIEW_PAGE_SIZE = 6
CARD_READ_ERRORS = (sqlite3.Error, OSError, ValueError, TypeError, KeyError, AttributeError,
                    ImportError, RuntimeError, OverflowError)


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


def native_directory(store, rows):
    """Apply the installed Hermes ownership rules to this profile and this page only."""
    try:
        from hermes_cli import projects_db
        from tui_gateway import git_probe, project_tree
    except ImportError:
        # Hermes versions predating Projects still use Wisp labels and saved repository paths.
        return {}, {}
    profile = store.root.parent.parent
    path = profile / 'projects.db'
    projects = []
    if path.is_symlink():
        raise ValueError('PROJECT_STORE_UNAVAILABLE')
    if path.is_file():
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            projects = [p.to_dict() for p in projects_db.list_projects(db)]

    home = Path.home()
    excluded = {home, home.parent, profile, Path('/'), Path('/home'), Path('/Users')}
    def junk_cwd(value):
        return Path(value).resolve() in excluded or sensitive_component(Path(value).name)
    def junk_root(value):
        return junk_cwd(value) or Path(value).resolve().is_relative_to(profile)

    tree = project_tree.build_tree(projects, rows, [], git_probe.resolve, preview_limit=0,
                                   is_junk_root=junk_root, is_junk_cwd=junk_cwd, exists=os.path.isdir)
    owners, folders = {}, {}
    for item in tree['projects']:
        if item.get('isNoProject'):
            continue
        # An auto-project's native ID can be an absolute path. Keep it server-side.
        group = 'hermes:' + sha256(item['id'].encode()).hexdigest()
        label = item['label']
        if item.get('isAuto'):
            # Native disambiguation may prefix colliding names with parent components.
            parts = label.split('/')
            label = ' › '.join(parts) if all(part and not sensitive_component(part) for part in parts) else None
        if not label:
            continue
        folders[group] = label
        for sid in item['sessionIds']:
            owners[sid] = group
    return owners, folders


def apply_choice(conn, key, label, group):
    conn.execute('INSERT INTO conversation_projects VALUES (?,?) ON CONFLICT(session) '
                 'DO UPDATE SET label=excluded.label', (key, label))
    conn.execute('INSERT INTO conversation_project_choices VALUES (?,?) ON CONFLICT(session) '
                 'DO UPDATE SET group_id=excluded.group_id', (key, group))


def materialize(store, rows):
    # A new Hermes desktop session is lazy. Listing the real session consumes its reservation.
    keys = {sid: lineage(row)[0] for row in rows for sid in lineage(row)}
    if not keys:
        return
    with store.connection(immediate=False) as conn:
        pending = [sid for (sid,) in conn.execute('SELECT session FROM conversation_project_reservations')
                   if sid in keys]
    if pending:
        with store.connection() as conn:
            for sid in pending:
                item = conn.execute('SELECT label, group_id FROM conversation_project_reservations WHERE session=?',
                                    (sid,)).fetchone()
                if item:
                    apply_choice(conn, keys[sid], *item)
                    conn.execute('DELETE FROM conversation_project_reservations WHERE session=?', (sid,))


# Suggestions are display defaults only. Never create a project or open a folder
# based on its name. An explicit empty override takes precedence over a default.
_DEFAULT_CATEGORIES = {
    alias: category
    for category, aliases in {
        'AI 與開發': 'wisp agentworkspace agentplaybook tsaiiann 知影注音',
        '研究與寫作': 'notes slides latexworkspace knowledgehub',
        '系統與服務': 'selfhostmodels selfhostservers apiquotabroker htmlpreview momonong',
        '生活與財務': 'kaching pixelreceipt pixelreceiptassistant orderflow prizescout',
        '創作與興趣': 'makerstudio practiceroom highlightcraft pingpongautohighlight repairatlas '
                  'mk66lab archduel archduelandroid mlueyoutube fuchengplayerssystem ko3anguoonboarding',
    }.items() for alias in aliases.split()
}


def category_key(group):
    return sha256(group.encode()).hexdigest() if group else None


def categorize(conn, items):
    overrides = dict(conn.execute('SELECT category_key,category FROM project_categories'))
    for item in items:
        key = category_key(item['group'])
        alias = re.sub(r'[\s_-]+', '', (item['project'] or '').casefold())
        item['category_key'] = key
        item['category'] = overrides.get(key, _DEFAULT_CATEGORIES.get(alias, '')) if key else ''
    return items


def named_projects(conn):
    labels = conn.execute('SELECT DISTINCT p.label,c.group_id FROM conversation_projects p '
                          'LEFT JOIN conversation_project_choices c ON c.session=p.session '
                          'WHERE p.label IS NOT NULL UNION SELECT label,group_id '
                          'FROM conversation_project_reservations WHERE label IS NOT NULL')
    folders = {}
    for label, group in labels:
        folders.setdefault(group or label.casefold(), label)
    return folders


def known_project(store, key):
    # Resolve in this profile only. Never treat a digest (or a stale override)
    # as proof of ownership. Skip brief generation and lazy session materialization.
    with store.connection(immediate=False) as conn:
        if any(category_key(group) == key for group in named_projects(conn)):
            return True
    with session_db(store) as db:
        offset = 0
        while True:
            rows = [] if db is None else db.list_sessions_rich(
                include_archived=True, compact_rows=True, exclude_sources=['cron'],
                order_by_last_active=True, limit=100, offset=offset)
            native = native_directory(store, rows)
            if any(category_key(group) == key for group in native[1]):
                return True
            ids = list(dict.fromkeys(sid for row in rows for sid in lineage(row)))
            repos = {}
            with store.connection(immediate=False) as conn:
                for sid, path in conn.execute(
                    "SELECT session, json_extract(body,'$.repo') FROM tasks "
                    "WHERE session IN (SELECT value FROM json_each(?)) "
                    "ORDER BY coalesce(json_extract(body,'$.updated_at'),0) DESC, rowid DESC", (json.dumps(ids),)
                ):
                    if path:
                        repos.setdefault(sid, path)
                entries = project_entries(conn, rows, ids, native, repos, include_pending=True)
            if any(entry['category_key'] == key for entry in entries):
                return True
            if len(rows) < 100:
                return False
            offset += len(rows)


class ProjectCategory(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    category_key: str = Field(pattern='^[0-9a-f]{64}$')
    category: str = Field(max_length=MAX_LABEL)


class ProjectFolds(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    workspace: str = Field(pattern='^[0-9a-f]{32}$')
    revision: int = Field(ge=0, le=2**53 - 1)
    changes: dict[str, bool] = Field(min_length=1, max_length=256)
    initialize: bool = False


def project_folds(conn, update=None):
    # One transaction and one revision per gesture. Keep explicit expansions so a
    # delayed retry cannot re-collapse a category that another device opened.
    workspace, = conn.execute('SELECT id FROM project_fold_scope').fetchone()
    rows = {name: (closed, version) for name, closed, version in
            conn.execute('SELECT category, collapsed, revision FROM project_folds')}
    revision = max((version for _, version in rows.values()), default=0)
    accepted = []
    if update and update.workspace == workspace and update.revision <= revision and not (update.initialize and revision):
        # A project may have been recategorized while the device was offline.
        # Only keep names defined by this profile or built into the catalogue.
        allowed = {'', *_DEFAULT_CATEGORIES.values()}
        allowed.update(name for name, in conn.execute('SELECT DISTINCT category FROM project_categories'))
        accepted = [(name, closed, revision + 1) for name, closed in update.changes.items()
                    if name in allowed and rows.get(name, (False, 0))[1] <= update.revision]
        if accepted:
            conn.executemany('INSERT INTO project_folds VALUES (?,?,?) ON CONFLICT(category) '
                             'DO UPDATE SET collapsed=excluded.collapsed, revision=excluded.revision', accepted)
            revision += 1
            for name, closed, version in accepted:
                rows[name] = (closed, version)
    result = {'workspace': workspace, 'revision': revision,
              'collapsed': sorted(name for name, (closed, _) in rows.items() if closed)}
    if update:
        result['accepted'] = [name for name, _, _ in accepted]
    return result


def project_entries(conn, rows, ids, native, repos, *, include_pending=False):
    """Resolve conversation ownership independently of message excerpts and task hints."""
    owners, folders = native
    manual, choices, workspace = {}, {}, {}
    has_picker = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                              "AND name='workspace_selection'").fetchone()
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        keys = ','.join('?' for _ in chunk)
        manual.update(conn.execute(f'SELECT session,label FROM conversation_projects WHERE session IN ({keys})', chunk))
        choices.update(conn.execute(f'SELECT session,group_id FROM conversation_project_choices WHERE session IN ({keys})', chunk))
        if has_picker:
            workspace.update(conn.execute("SELECT session,json_extract(body,'$.primary') FROM workspace_selection "
                                          f'WHERE session IN ({keys})', chunk))
    if include_pending:
        # The read-only project overview must not consume a reservation.
        roots = {sid: lineage(row)[0] for row in rows for sid in lineage(row)}
        for sid, label, group in conn.execute('SELECT session,label,group_id FROM conversation_project_reservations'):
            if sid in roots:
                manual[roots[sid]], choices[roots[sid]] = label, group

    entries = []
    for row in rows:
        segments = lineage(row)
        key = segments[0]
        native_group = next((owners[sid] for sid in reversed(segments) if sid in owners), None)
        legacy = None
        if key in choices:
            label = folders.get(choices[key], manual.get(key))
            source = 'selected'
        elif native_group:
            label, source = folders[native_group], 'hermes'
            if key in manual:
                legacy = manual[key] or '未分類'
        elif key in manual:
            label, source = manual[key], 'manual'
        else:
            recent = [row['id'], *reversed(segments)]
            paths = ([workspace.get(session) for session in recent] + [repos.get(session) for session in recent]
                     + [row.get('git_repo_root')])
            label = next((name for path in paths if (name := workspace_label(path))), None)
            source = 'workspace' if label else 'unfiled'
        group = choices[key] if key in choices else native_group or (label.casefold() if label else None)
        entries.append({'id': row['id'], 'key': key, 'title': (row.get('title') or '').strip()[:240],
                        'project': label, 'group': group, 'source': source, 'legacyLabel': legacy, 'project_schema': 2})
    return categorize(conn, entries)


def describe(store, rows, native=None):
    if not rows:
        return []
    ids = list(dict.fromkeys(session for row in rows for session in lineage(row)))
    if native is None:
        native = native_directory(store, rows)
    materialize(store, rows)
    latest, repos = LatestTasks(), {}
    with store.connection(immediate=False) as conn:
        for start in range(0, len(ids), 500):
            for sid, path, at, seq, status, integration, kind, document, review in task_rows(conn, ids[start:start + 500]):
                if path:
                    repos.setdefault(sid, path)
                latest.add(sid, at, seq, status, integration, kind, document, review)
        entries = project_entries(conn, rows, ids, native, repos)
    from .conversation_briefs import enrich
    enrich(store, rows, entries, latest_by_session=latest.receipts)
    for row, entry in zip(rows, entries):
        if hint := latest.hint(lineage(row), entry['summary']):
            entry['task_hint'] = hint
    return entries


class Assignment(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    session_id: str = Field(min_length=1, max_length=256)
    mode: Literal['named', 'unfiled', 'workspace']
    label: str | None = Field(default=None, max_length=MAX_LABEL)
    group: str | None = Field(default=None, min_length=1, max_length=256)
    select: bool = False
    pending: bool = False


def current_lineage(store, session_id):
    with session_db(store) as db:
        row = find_conversation(db, session_id) if db is not None else None
    if row is None or row['id'] != session_id or row.get('source') == 'cron':
        raise HTTPException(404, 'CONVERSATION_NOT_FOUND')
    return lineage(row)


def card_item(task):
    from .service import Service
    from .conversation_briefs import compact_heading

    summary = Service.progress(task)
    # Only the index carries the original, store-verified identity for exact-session APIs.
    return {'objective_id': task['objective_id'], 'session_id': task['session_id'],
            'title': compact_heading(summary['objective']) or '任務卡',
            'status': summary['status'], 'integration_status': summary.get('integration_status'),
            'tests': summary['tests'], 'next_step': summary['next_step'],
            **{key: summary[key] for key in ('manual_acceptance', 'delivery') if key in summary}}


def review_card(task):
    # Share validation of candidate versions and manual acceptance with task recall.
    # Do not return workspaces, transcripts, command logs or approval tokens.
    from .service import Service
    from .conversation_briefs import compact_heading
    summary = Service.progress(task)
    files = summary['changed_files']
    diff = task.get('diff') or ''
    notes = [{'kind': note['kind'], 'text': note['text'],
              'source': note.get('source', {}).get('channel', 'unknown')} for note in summary['notes']]
    return {key: summary[key] for key in ('status', 'integration_status', 'tests', 'manual_acceptance',
            'next_step', 'notes_truncated', 'delivery') if key in summary} | {
        'title': compact_heading(summary['objective']) or '任務卡', 'notes': notes,
        'files': files[:12], 'file_count': len(files),
        'diff': diff[:8000], 'diff_truncated': len(diff) > 8000}


def mount(router, get_store):
    @router.get('/conversation-cards')
    def conversation_cards(session_id: str = Query(min_length=1, max_length=256),
                           offset: int = Query(default=0, ge=0), limit: int = Query(default=20, ge=1, le=40)):
        try:
            store = get_store()
            sessions = current_lineage(store, session_id)
            cards, more = store.conversation_tasks(sessions, limit=limit, offset=offset, include_notes=False)
            return {'session_id': session_id, 'items': [card_item(task) for task in cards],
                    'next_offset': offset + limit if more else None}
        except CARD_READ_ERRORS:
            raise HTTPException(503, 'CONVERSATION_CARDS_UNAVAILABLE') from None

    @router.get('/conversation-review')
    def conversation_review(session_id: str = Query(min_length=1, max_length=256),
                            offset: int = Query(default=0, ge=0)):
        try:
            store = get_store()
            sessions = current_lineage(store, session_id)
            cards, more = store.conversation_tasks(sessions, limit=REVIEW_PAGE_SIZE, offset=offset)
            history = []
            # A partial page cannot establish that the entire conversation has one repo.
            if offset == 0 and not more:
                repos = {card.get('repo') for card in cards}
                if len(repos) == 1 and (repo := next(iter(repos))):
                    from .history_evidence import recent
                    history = recent(store, repo)
            return {'session_id': session_id, 'tasks': [review_card(task) for task in cards], 'more': more,
                    'next_offset': offset + REVIEW_PAGE_SIZE if more else None,
                    **({'history_quotes': history} if history else {})}
        except CARD_READ_ERRORS:
            raise HTTPException(503, 'CONVERSATION_REVIEW_UNAVAILABLE') from None

    @router.get('/task-catalogue')
    def task_catalogue(offset: int = Query(default=0, ge=0),
                       limit: int = Query(default=40, ge=1, le=100)):
        # Keep cards reachable even after a conversation leaves the recent list.
        try:
            with get_store().connection(immediate=False) as conn:
                rows = conn.execute("""SELECT id, session, substr(json_extract(body, '$.objective'), 1, 240),
                        CASE WHEN json_extract(body, '$.integration.status')='APPLIED' AND
                            (json_extract(body, '$.integration.kind')='profile_delivery'
                             OR json_type(body, '$.completion.source_apply_required')='false')
                        THEN 'DOCUMENT_SAVED'
                        ELSE coalesce(json_extract(body, '$.integration.status'), json_extract(body, '$.status')) END
                    FROM tasks ORDER BY rowid DESC LIMIT ? OFFSET ?""", (limit + 1, offset)).fetchall()
            from .conversation_briefs import compact_heading
            items = [dict(zip(('objective_id', 'session_id', 'objective', 'status'), row)) for row in rows[:limit]]
            for item in items:
                item['title'] = compact_heading(item['objective'] or '') or '任務卡'
            return {'items': items, 'next_offset': offset + limit if len(rows) > limit else None}
        except (sqlite3.Error, OSError, ValueError):
            raise HTTPException(503, 'TASK_STORE_UNAVAILABLE') from None

    @router.get('/conversation-projects')
    def list_projects(archived: bool = False, focused: str | None = Query(default=None, min_length=1, max_length=256),
                      offset: int = Query(default=0, ge=0), limit: int = Query(default=50, ge=1, le=100)):
        try:
            store = get_store()
            with session_db(store) as db:
                rows = [] if db is None else db.list_sessions_rich(
                    archived_only=archived, include_archived=archived, limit=limit + 1, offset=offset,
                    compact_rows=True, order_by_last_active=True, exclude_sources=['cron'])
                page = rows[:limit]
                current = next((row for row in page if focused in lineage(row)), None)
                if focused and current is None and db is not None:
                    current = find_conversation(db, focused)
            combined = page + ([current] if current is not None else [])
            native = native_directory(store, combined)
            items = describe(store, combined, native)
            # Manually named projects remain reachable even if their chats are on a later page.
            with store.connection(immediate=False) as conn:
                folders = dict(native[1])
                for group, label in named_projects(conn).items():
                    folders.setdefault(group, label)
                for item in items:
                    if item['group'] is not None:
                        folders[item['group']] = item['project']
                directory = categorize(conn, [{'group':g, 'project':label} for g, label in folders.items()])
                folds = project_folds(conn)
            return {'projects': directory, 'project_folds': folds,
                    'project_schema': 2, 'items': items[:len(page)], 'focused': items[-1] if current is not None else None,
                    'next_offset': offset + limit if len(rows) > limit else None}
        except (sqlite3.Error, OSError, ValueError):
            raise HTTPException(503, 'CONVERSATION_STORE_UNAVAILABLE') from None

    @router.get('/project-folds')
    def read_folds():
        try:
            with get_store().connection(immediate=False) as conn:
                return project_folds(conn)
        except (sqlite3.Error, OSError, ValueError):
            raise HTTPException(503, 'PROJECT_FOLDS_UNAVAILABLE') from None

    @router.put('/project-folds')
    def update_folds(body: ProjectFolds):
        try:
            with get_store().connection() as conn:
                return project_folds(conn, body)
        except (sqlite3.Error, OSError, ValueError):
            raise HTTPException(503, 'PROJECT_FOLDS_UNAVAILABLE') from None

    @router.put('/project-category')
    def set_category(body: ProjectCategory):
        try:
            category = project_label(body.category) if body.category else ''
            if (len(category) > 20 or sensitive_component(category) or '@' in category or ':' in category or
                    len(body.category.splitlines()) > 1 or category in ('全部類別', '未設類別')):
                raise ValueError('PROJECT_CATEGORY_INVALID')
            memories.reject_sensitive(category)
        except ValueError:
            raise HTTPException(422, 'PROJECT_CATEGORY_INVALID') from None
        try:
            store = get_store()
            if not known_project(store, body.category_key):
                raise HTTPException(404, 'PROJECT_NOT_FOUND')
            with store.connection() as conn:
                conn.execute('INSERT INTO project_categories VALUES (?,?) ON CONFLICT(category_key) '
                             'DO UPDATE SET category=excluded.category', (body.category_key, category))
            return {'category_key': body.category_key, 'category': category}
        except CARD_READ_ERRORS:
            raise HTTPException(503, 'PROJECT_CATEGORY_UNAVAILABLE') from None

    @router.put('/conversation-projects')
    def assign_project(body: Assignment):
        try:
            if (body.mode == 'named') != (body.label is not None):
                raise ValueError('PROJECT_LABEL_INVALID')
            label = project_label(body.label) if body.label is not None else None
            if body.group is not None and (not body.select or body.mode != 'named'):
                raise ValueError('PROJECT_GROUP_INVALID')
            if body.pending and (not body.select or body.mode == 'workspace'):
                raise ValueError('PROJECT_RESERVATION_INVALID')
            group = body.group if body.group is not None else (label.casefold() if label else None)
            if body.group and body.group != label.casefold() and not re.fullmatch(r'hermes:[0-9a-f]{64}', body.group):
                raise ValueError('PROJECT_GROUP_INVALID')
        except ValueError:
            raise HTTPException(422, 'PROJECT_LABEL_INVALID') from None
        try:
            store = get_store()
            with session_db(store) as db:
                row = find_conversation(db, body.session_id) if db is not None else None
                if row is None and db is not None and body.pending:
                    saved = db.get_session(body.session_id)
                    if saved and (saved.get('source') == 'cron' or saved.get('hidden') or saved.get('parent_session_id')):
                        raise HTTPException(404, 'CONVERSATION_NOT_FOUND')
                    row = saved
            if row is None:
                if not body.pending or not re.fullmatch(r'\d{8}_\d{6}_[a-f0-9]{6,8}', body.session_id):
                    raise HTTPException(404, 'CONVERSATION_NOT_FOUND')
                with store.connection() as conn:
                    # Only a bounded set of local folder preferences can be reserved. No session is created or exposed.
                    now = time.time()
                    if conn.execute('SELECT count(*) FROM conversation_project_reservations').fetchone()[0] >= 256:
                        # Discard only abandoned reservations; retain assignments for chats that materialized
                        # without the user revisiting the project directory.
                        stale = conn.execute('SELECT session,label,group_id FROM conversation_project_reservations '
                                             'WHERE created_at < ?', (now - 7 * 86400,)).fetchall()
                        with session_db(store) as db:
                            for reserved, saved_label, saved_group in stale:
                                if db is not None and db.get_session(reserved) is not None:
                                    apply_choice(conn, reserved, saved_label, saved_group)
                                conn.execute('DELETE FROM conversation_project_reservations WHERE session=?', (reserved,))
                    if conn.execute('SELECT count(*) FROM conversation_project_reservations').fetchone()[0] >= 256:
                        existing = conn.execute('SELECT 1 FROM conversation_project_reservations WHERE session=?',
                                                (body.session_id,)).fetchone()
                        if not existing:
                            raise HTTPException(409, 'TOO_MANY_PENDING_CONVERSATIONS')
                    conn.execute('INSERT INTO conversation_project_reservations VALUES (?,?,?,?) '
                                 'ON CONFLICT(session) DO UPDATE SET label=excluded.label,group_id=excluded.group_id',
                                 (body.session_id,label,group,now))
                return {'id':body.session_id,'key':body.session_id,'project':label,'group':group,'pending':True}

            key = lineage(row)[0]
            with store.connection() as conn:
                conn.executemany('DELETE FROM conversation_project_reservations WHERE session=?', [(sid,) for sid in lineage(row)])
                if body.mode == 'workspace':
                    conn.execute('DELETE FROM conversation_project_choices WHERE session=?', (key,))
                    conn.execute('DELETE FROM conversation_projects WHERE session=?', (key,))
                elif body.select:
                    apply_choice(conn, key, label, group)
                else:
                    conn.execute('DELETE FROM conversation_project_choices WHERE session=?', (key,))
                    conn.execute('INSERT INTO conversation_projects VALUES (?,?) ON CONFLICT(session) '
                                 'DO UPDATE SET label=excluded.label', (key, label))
            return describe(store, [row])[0]
        except (sqlite3.Error, OSError, ValueError):
            raise HTTPException(503, 'CONVERSATION_STORE_UNAVAILABLE') from None
