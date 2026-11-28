"""Human-managed profile preferences backed by the Wisp SQLite store."""
import re
import sqlite3
import time
import unicodedata
import uuid

SCHEMA = """CREATE TABLE IF NOT EXISTS user_memories (
    id TEXT PRIMARY KEY,
    category TEXT NOT NULL CHECK (category IN ('format', 'preference', 'decision')),
    content TEXT NOT NULL,
    scope TEXT NOT NULL CHECK (scope IN ('personal', 'project')),
    project TEXT,
    source_session_id TEXT NOT NULL,
    source_task_id TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
    version INTEGER NOT NULL,
    CHECK ((scope = 'personal' AND project IS NULL) OR
           (scope = 'project' AND project IS NOT NULL AND source_task_id IS NOT NULL))
)"""
CATEGORIES = {'format', 'preference', 'decision'}
MAX_CONTENT = 1000
MAX_CONTEXT_BYTES = 3800
ID = re.compile(r'[0-9a-f]{32}')
SESSION_ID = re.compile(r'[A-Za-z0-9_.:@-]{1,256}')
CREDENTIAL = re.compile(
    r"""(?:
    (?<![A-Za-z0-9_-])(?:sk[-_]|rk_(?:test|live)_|gh[pousr]_|github_pat_|xox[baprs]-|xapp-|AIza|AKIA|ASIA|
                  hf_|glpat-|gsk_|ya29\.|npm_|dckr_pat_)[A-Za-z0-9_-]{12,}
    |(?<![A-Za-z0-9_-])dp\.(?:st\.(?:[A-Za-z0-9_-]{2,35}\.)?|(?:ct|pt|sa|said|scim|audit)\.)[A-Za-z0-9_-]{12,}
    |(?<![\w-])eyJ[\w-]{6,}\.eyJ[\w-]{6,}\.[\w-]{6,}
    |\b(?:bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}
    |-----BEGIN\s+(?:[A-Z]+\s+)*PRIVATE\s+KEY-----
    |(?<!\w)(?:api[\s_-]*key|password|passwd|passphrase|client[\s_-]*secret|secret|
      (?:(?:access|refresh|auth|session|bearer)[\s_-]*)?token)["']?\s*(?:[:=]\s*|\bis\s+)\S
    |(?:密[碼码]|金鑰|密鑰|權杖|權標|令牌)["']?\s*(?:[:=]|是|為)\s*\S
    |://[^/\s:@]+:[^/\s@]+@
    )""", re.I | re.X)
CARD_NUMBER = re.compile(r'(?<![0-9])(?:[0-9][\s-]?){12,18}[0-9](?![\s-]?[0-9])')
TAIWAN_ID = re.compile(r'(?<![A-Z0-9])[A-Z][\s-]?[1289](?:[\s-]?[0-9]){8}(?![A-Z0-9])', re.I)


def reject_sensitive(value):
    normalized = ''.join(char for char in unicodedata.normalize('NFKC', value)
                         if unicodedata.category(char) != 'Cf')
    if any(pattern.search(normalized) for pattern in (CREDENTIAL, CARD_NUMBER, TAIWAN_ID)):
        raise ValueError('MEMORY_SENSITIVE_CONTENT')


def _content(data):
    text = data.get('content')
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_CONTENT:
        raise ValueError('MEMORY_INVALID')
    reject_sensitive(text)
    if any(unicodedata.category(char) in ('Cc', 'Cs') and char not in '\r\n\t' for char in text):
        raise ValueError('MEMORY_INVALID')
    return text.strip()


def _category(data):
    category = data.get('category')
    if not isinstance(category, str) or category not in CATEGORIES:
        raise ValueError('MEMORY_INVALID')
    return category


def _read(conn, ident):
    row = conn.execute('SELECT * FROM user_memories WHERE id=?', (ident,)).fetchone()
    if row is None:
        raise ValueError('MEMORY_NOT_FOUND')
    return _public(row)


def _public(row):
    result = dict(row)
    result['enabled'] = bool(result['enabled'])
    return result


def task_project(task):
    return task.get('repo') if task.get('workspace_mode') != 'general' else None


def create(store, data):
    required = {'session_id', 'category', 'scope', 'content'}
    if type(data) is not dict or not required <= data.keys() <= required | {'task_id'}:
        raise ValueError('MEMORY_INVALID')
    category, content = _category(data), _content(data)
    session, ident, scope = data['session_id'], data.get('task_id'), data['scope']
    if (not isinstance(session, str) or not SESSION_ID.fullmatch(session) or
            ident is not None and (not isinstance(ident, str) or not ID.fullmatch(ident)) or
            scope not in ('personal', 'project')):
        raise ValueError('MEMORY_INVALID')
    reject_sensitive(session)
    if scope == 'project' and ident is None:
        raise ValueError('MEMORY_PROJECT_REQUIRED')
    key, now = uuid.uuid4().hex, time.time()
    with store.connection() as conn:
        conn.row_factory = sqlite3.Row
        try:
            source = store._load(conn, ident, session) if ident is not None else None
        except ValueError:
            raise ValueError('MEMORY_SOURCE_UNAVAILABLE') from None
        project = task_project(source) if scope == 'project' else None
        if scope == 'project' and not project:
            raise ValueError('MEMORY_PROJECT_REQUIRED')
        if project:
            reject_sensitive(project)
        conn.execute('INSERT INTO user_memories VALUES (?,?,?,?,?,?,?,?,?,?,1)',
                     (key, category, content, scope, project, session, ident, now, now, 1))
        return _read(conn, key)


def _identity(data, optional=frozenset()):
    if type(data) is not dict or not {'id', 'version'} <= data.keys() <= {'id', 'version'} | optional:
        raise ValueError('MEMORY_INVALID')
    ident, version = data['id'], data['version']
    if not isinstance(ident, str) or not ID.fullmatch(ident) or type(version) is not int or version < 1:
        raise ValueError('MEMORY_INVALID')
    return ident, version


def _ensure_version(row, version):
    if row['version'] != version:
        raise ValueError('MEMORY_VERSION_CONFLICT')


def update(store, data):
    ident, version = _identity(data, {'category', 'content', 'enabled'})
    if len(data) == 2 or ('enabled' in data and type(data['enabled']) is not bool):
        raise ValueError('MEMORY_INVALID')
    clean = {}
    if 'category' in data:
        clean['category'] = _category(data)
    if 'content' in data:
        clean['content'] = _content(data)
    if 'enabled' in data:
        clean['enabled'] = data['enabled']
    with store.connection() as conn:
        conn.row_factory = sqlite3.Row
        row = _read(conn, ident)
        _ensure_version(row, version)
        changed = {**row, **clean}
        conn.execute("""UPDATE user_memories SET category=?,content=?,enabled=?,updated_at=?,
                        version=version+1 WHERE id=?""",
                     (changed['category'], changed['content'], changed['enabled'], time.time(), ident))
        return _read(conn, ident)


def delete(store, data):
    ident, version = _identity(data)
    with store.connection() as conn:
        conn.row_factory = sqlite3.Row
        _ensure_version(_read(conn, ident), version)
        conn.execute('DELETE FROM user_memories WHERE id=?', (ident,))


def list_all(store):
    with store.connection() as conn:
        conn.row_factory = sqlite3.Row
        return [_public(row) for row in conn.execute('SELECT * FROM user_memories ORDER BY created_at DESC, id')]


def for_project(store, project=None, *, format_only=False):
    with store.connection() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""SELECT category,content,scope FROM user_memories
            WHERE enabled=1 AND (scope='personal' OR project=?) AND (?=0 OR category='format')
            ORDER BY (scope='project') DESC, updated_at DESC, id LIMIT 60""", (project, format_only))
        result = []
        budget = MAX_CONTEXT_BYTES
        for row in rows:
            size = len(row['content'].encode()) + 120
            if size <= budget:
                result.append(dict(row))
                budget -= size
        return result
