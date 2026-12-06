"""Reviewable Goal defaults and per-version human consent for delivery targets."""
from collections import Counter
import copy
from datetime import datetime
import json
import os
from pathlib import PurePosixPath
import stat
import time
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from . import goal_playbook, memories

CODEX = 'hermes-openai-codex'
SCHEMA = """CREATE TABLE IF NOT EXISTS goal_preference_defaults (
    id TEXT NOT NULL,
    project TEXT NOT NULL,
    content TEXT NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY (id, project)
)"""
ACTION_FIELDS = {
    'preview': ('artifact', 'endpoint'),
    'merge': ('repository', 'source', 'destination'),
    'push': ('repository', 'remote', 'destination'),
    'deploy': ('host', 'service', 'release'),
}
REUSABLE_TARGET_FIELDS = {'preview': ('endpoint',), 'merge': ('destination',),
                          'push': ('remote', 'destination'), 'deploy': ('host', 'service')}
PRESETS = {
    'android-update': ('App 內更新入口', '在已安裝的舊版 Android App 內驗證更新入口。更新來源依本專案設定。'),
    'reuse-interface': ('沿用已採用的互動', '指定參考 App、版本及要沿用的互動。把實際操作結果列入驗收。'),
    'private-preview': ('先提供可查看的預覽', '為指定候選提供私人預覽與原稿。核對網址打開的是本次版本。'),
    'git-finish': ('驗收後核對 Git 交付', '在收尾列出提交、合併與推送的目標及證據。對外動作依這次授權。'),
    'verify-worktree': ('先核對專案現場', '動手前核對主機、分支與工作樹，保留既有修改。'),
    'focused-verification': ('重用同版本驗收證據', '沿用仍有效的證據。對本次改動直接影響的流程補驗。'),
    'keep-conversation': ('在原對話接續', '在原卡保存定案、待續與逐項驗收證據。'),
    'independent-progress': ('記下待決且繼續可做的事', '遇到待決事項先記錄。已授權且獨立的工作可以繼續。'),
    'evidence-summary': ('繁體中文先給結果', '用繁體中文先說結果，再附版本與可核對的證據。'),
}


def clean_text(value, limit, code):
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)):
        raise ValueError(code)
    memories.reject_sensitive(value)
    return value.strip()


def clean_questions(rows):
    code = 'GOAL_QUESTIONS_INVALID'
    if not isinstance(rows, list) or len(rows) > 12:
        raise ValueError(code)
    clean = []
    for entry in rows:
        if (not isinstance(entry, dict) or set(entry) != {'text', 'blocking'}
                or type(entry['blocking']) is not bool):
            raise ValueError(code)
        clean.append({'text': clean_text(entry['text'], 500, code), 'blocking': entry['blocking']})
    return clean


def has_blocker(task):
    return any(row['blocking'] for row in task.get('spec', {}).get('questions', []))


def _source_date(value, code):
    date = clean_text(value, 10, code)
    try:
        if datetime.fromisoformat(date).date().isoformat() != date:
            raise ValueError
    except ValueError:
        raise ValueError(code) from None
    return date


def private_seed(root):
    """Accept a curated local source file, separate from conversation input."""
    path = root / 'goal-preferences.json'
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return {}
    except OSError:
        raise ValueError('GOAL_PROFILE_PREFERENCES_UNSAFE') from None
    with os.fdopen(fd, 'rb') as source:
        info = os.fstat(source.fileno())
        if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_uid != os.getuid() or info.st_nlink != 1 or info.st_size > 24_576):
            raise ValueError('GOAL_PROFILE_PREFERENCES_UNSAFE')
        try:
            data = json.loads(source.read(24_577))
        except (ValueError, RecursionError):
            raise ValueError('GOAL_PROFILE_PREFERENCES_INVALID') from None
    code = 'GOAL_PROFILE_PREFERENCES_INVALID'
    if not isinstance(data, dict) or data.keys() - PRESETS.keys():
        raise ValueError(code)
    for key, item in data.items():
        if isinstance(item, dict) and set(item) == {'playbook'}:
            # Resolve only if this Goal actually needs this suggestion.
            continue
        if not isinstance(item, dict) or set(item) != {'text', 'source'}:
            raise ValueError(code)
        source = item['source']
        if not isinstance(source, dict) or set(source) != {'title', 'date', 'reference'}:
            raise ValueError(code)
        date = _source_date(source['date'], code)
        data[key] = {'text': clean_text(item['text'], 1000, code), 'source': {
            'title': clean_text(source['title'], 120, code), 'date': date,
            'reference': clean_text(source['reference'], 240, code)}}
    return data


def applicable(task, configured=()):
    objective = task['objective'].casefold()
    keys = []
    if any(word in objective for word in ('android', 'apk')):
        keys.append('android-update')
    if any(word in objective for word in ('沿用', '介面', '版面', '互動', 'ui ', '畫面')):
        keys.append('reuse-interface')
    if any(word in objective for word in ('預覽', '給我看', '看一下', 'preview')):
        keys.append('private-preview')
    if task.get('repo'):
        keys.extend(('git-finish', 'verify-worktree', 'focused-verification'))
    for key in ('keep-conversation', 'independent-progress', 'evidence-summary'):
        if task['mode'] == 'full_goal' or key in configured:
            keys.append(key)
    return keys


def source_for(task, label):
    date = datetime.fromtimestamp(task.get('locked_at', time.time()), ZoneInfo('Asia/Taipei')).date().isoformat()
    return {'title': label, 'date': date, 'reference': f'Wisp Goal {task["objective_id"]}'}


def preferences(conn, task, seed, existing=None):
    project = memories.task_project(task) or ''
    rows = conn.execute('SELECT id, project, content, version FROM goal_preference_defaults WHERE project IN (?,?)',
                        ('', project)).fetchall()
    defaults = {(key, scope): (json.loads(content), version) for key, scope, content, version in rows}
    result = []
    for key in applicable(task, set(seed) | {key for key, _ in defaults} | set(existing or {})):
        if existing and key in existing:
            result.append(existing[key])
            continue
        label, text = PRESETS[key]
        per_project = defaults.get((key, project)) if project else None
        saved = per_project or defaults.get((key, ''))
        sample = seed.get(key, {'text': text, 'source': {'title': 'Wisp 建議', 'date': '',
                                                       'reference': '依目前目標的類型預填'}})
        if not saved and 'playbook' in sample:
            sample = goal_playbook.excerpt(sample['playbook'])
            sample['text'] = clean_text(sample['text'], 1000, 'GOAL_PLAYBOOK_INVALID')
            _source_date(sample['source']['date'], 'GOAL_PLAYBOOK_INVALID')
        result.append({'id': key, 'label': label, **(saved[0] if saved else sample),
                       'scope': 'project' if per_project else 'personal', 'choice': 'default' if saved else 'suggested',
                       '_versions': {'personal': defaults.get((key, ''), (None, 0))[1],
                                     'project': per_project[1] if per_project else 0}})
    return result


def refresh_preferences(conn, task, seed):
    review = task['goal_alignment']
    existing = {row['id']: row for row in review['preferences']}
    review['preferences'] = preferences(conn, task, seed, existing)


def initial(conn, task, seed):
    actions = []
    for kind, fields in ACTION_FIELDS.items():
        target = dict.fromkeys(fields, '')
        if 'repository' in target:
            target['repository'] = task.get('repo') or ''
        actions.append({'kind': kind, 'target': target, 'authorized': False})
    # Prior human decisions are examples for prefill. Their authority expires
    # with the task; no grant is transferred to the new card.
    project = memories.task_project(task)
    if project:
        rows = conn.execute("""SELECT body FROM tasks WHERE json_extract(body,'$.repo')=?
            AND (session=? OR EXISTS (SELECT 1 FROM project_sharing WHERE repo=? AND json_extract(body,'$.enabled')=1))
            AND json_extract(body,'$.status')='ACCEPTED' AND json_type(body,'$.locked_goal_alignment')='object'
            ORDER BY json_extract(body,'$.locked_at') DESC,rowid DESC LIMIT 24""",
            (project, task['session_id'], project)).fetchall()
        prior = [json.loads(row[0]) for row in rows]
        for action in actions:
            fields = REUSABLE_TARGET_FIELDS[action['kind']]
            used = [(item, tuple(entry['target'][key] for key in fields)) for item in prior
                    for entry in effective_actions(item)
                    if entry['kind'] == action['kind'] and entry['authorized']]
            counts = Counter(values for _, values in used)
            for item, values in used:
                if counts[values] >= 2:
                    action['target'].update(zip(fields, values))
                    action['source'] = source_for(item, '同專案曾核准這項交付方式')
                    break
    return {'preferences': preferences(conn, task, seed), 'actions': actions}


def reset_authorizations(review):
    for action in review['actions']:
        action['authorized'] = False


def draft_changes(task, proposal):
    before, after = task['spec'], proposal.get('spec', {})
    old_fields, new_fields = before['fields'], after.get('fields', {})
    fields = sorted(key for key in old_fields.keys() | new_fields.keys() if old_fields.get(key) != new_fields.get(key))
    sections = [key for key in ('objective', 'mode', 'limits', 'read_paths', 'allowed_paths', 'allowed_commands')
                if task[key] != proposal[key]]
    sections.extend(key for key in ('acceptance', 'artifacts', 'questions', 'stages', 'pending_inputs')
                    if before.get(key) != after.get(key))
    return {'version': task['approval_version'] + 1, 'fields': fields, 'sections': sections}


def edit_preference(conn, task, choice):
    code = 'GOAL_PREFERENCE_INVALID'
    if (not isinstance(choice, dict) or set(choice) != {'id', 'text', 'mode', 'scope'}
            or choice['mode'] not in ('once', 'future') or choice['scope'] not in ('personal', 'project')):
        raise ValueError(code)
    row = next((entry for entry in task['goal_alignment']['preferences'] if entry['id'] == choice['id']), None)
    if row is None:
        raise ValueError(code)
    text = clean_text(choice['text'], 1000, code)
    scope = choice['scope']
    project = (memories.task_project(task) or '') if scope == 'project' else ''
    if scope == 'project' and not project:
        raise ValueError(code)
    selected = 'default' if choice['mode'] == 'future' else 'once'
    if selected == 'default':
        current = conn.execute('SELECT version FROM goal_preference_defaults WHERE id=? AND project=?',
                               (row['id'], project)).fetchone()
        version = current[0] if current else 0
        if version != row['_versions'][scope]:
            raise ValueError('GOAL_PREFERENCE_VERSION_CONFLICT')
    if (row['text'], row['scope'], row['choice']) == (text, scope, selected):
        return False
    source = source_for(task, '你在原 Goal 設定的偏好')
    if selected == 'default':
        content = json.dumps({'text': text, 'source': source}, ensure_ascii=False)
        conn.execute("""INSERT INTO goal_preference_defaults VALUES (?,?,?,?)
            ON CONFLICT(id, project) DO UPDATE SET content=excluded.content,version=excluded.version""",
                     (row['id'], project, content, version + 1))
        row['_versions'][scope] = version + 1
    before = payload_size(task['goal_alignment'])
    row.update(text=text, source=source, scope=scope, choice=selected)
    if payload_size(task['goal_alignment']) > max(before, memories.MAX_CONTEXT_BYTES):
        raise ValueError('GOAL_PREFERENCES_TOO_LONG')
    return True


def clean_action(task, row):
    code = 'GOAL_ACTION_TARGET_INVALID'
    if not isinstance(row, dict) or set(row) != {'kind', 'target', 'authorized'}:
        raise ValueError(code)
    kind, raw, authorized = row['kind'], row['target'], row['authorized']
    if (not isinstance(kind, str) or kind not in ACTION_FIELDS or not isinstance(raw, dict)
            or type(authorized) is not bool or raw.keys() - set(ACTION_FIELDS[kind])):
        raise ValueError(code)
    target = {key: clean_text(raw[key], 1024, code) if raw.get(key, '') != '' else '' for key in ACTION_FIELDS[kind]}
    if authorized:
        if not all(target.values()) or ('repository' in target and target['repository'] != task.get('repo')):
            raise ValueError(code)
        if kind == 'preview':
            endpoint = urlsplit(target['endpoint'])
            artifact = PurePosixPath(target['artifact'])
            spec = task.get('locked_spec') or task['spec']
            paths = {item['path'] for item in spec.get('artifacts', [])}
            if (endpoint.scheme != 'https' or not endpoint.hostname or endpoint.username is not None
                    or endpoint.query or endpoint.fragment or artifact.is_absolute() or '..' in artifact.parts
                    or artifact.as_posix() not in paths or artifact.as_posix() != target['artifact']):
                raise ValueError(code)
    return {'kind': kind, 'target': target, 'authorized': authorized}


def updated_actions(task, previous_rows, rows):
    if not isinstance(rows, list) or len(rows) > len(ACTION_FIELDS):
        raise ValueError('GOAL_ACTION_TARGET_INVALID')
    next_rows = {}
    for raw in rows:
        row = clean_action(task, raw)
        if row['kind'] in next_rows:
            raise ValueError('GOAL_ACTION_TARGET_INVALID')
        next_rows[row['kind']] = row
    actions = []
    for previous in previous_rows:
        row = next_rows.get(previous['kind'], {**previous, 'authorized': False})
        fields = REUSABLE_TARGET_FIELDS[row['kind']]
        if 'source' in previous and all(row['target'][key] == previous['target'][key] for key in fields):
            row = {**row, 'source': previous['source']}
        actions.append(row)
    return actions


def current_confirmation(task):
    confirmation = task.get('goal_delivery_confirmation')
    if (confirmation and confirmation['version'] == task['approval_version']
            and confirmation['fingerprint'] == task.get('candidate_fingerprint')):
        return confirmation
    return None


def effective_actions(task):
    locked = task.get('locked_goal_alignment')
    if locked is None:
        return task['goal_alignment']['actions']
    if confirmation := current_confirmation(task):
        return confirmation['actions']
    if locked['version'] == task.get('locked_version') and not task.get('goal_delivery_needs_confirmation'):
        return locked['actions']
    latest = task.get('goal_delivery_confirmation', locked)
    return [{**row, 'authorized': False} for row in latest['actions']]


def review_editable(task):
    return bool(task.get('locked_goal_alignment') and task.get('candidate_fingerprint')
                and task['status'] in ('REVIEW', 'ACCEPTED'))


def public(task):
    draft = task.get('goal_alignment')
    if draft is None:
        return None
    review = copy.deepcopy(task.get('locked_goal_alignment', draft))
    review['questions'] = copy.deepcopy((task.get('locked_spec') or task.get('spec') or {}).get('questions', []))
    for row in review['preferences']:
        row.pop('_versions', None)
    review['actions'] = copy.deepcopy(effective_actions(task))
    review['preferences_too_long'] = not within_budget(review)
    review['delivery_editable'] = review_editable(task)
    review['delivery_revision'] = task.get('goal_delivery_confirmation', {}).get('revision', 0)
    return review


def _payload(review):
    rows = [{key: item[key] for key in ('label', 'text', 'choice')} for item in review['preferences']]
    return json.dumps(rows, ensure_ascii=False, separators=(',', ':'))


def payload_size(review):
    return len(_payload(review).encode()) if review else 0


def within_budget(review):
    return payload_size(review) <= memories.MAX_CONTEXT_BYTES


def context(review):
    if not review or not review['preferences']:
        return ''
    payload = _payload(review)
    if len(payload.encode()) > memories.MAX_CONTEXT_BYTES:
        return '\n\n這張 Wisp Goal 的偏好總長超過上限，請先在原卡縮短。'
    return ('\n\n這張 Wisp Goal 的預填偏好資料。依本輪明示與定案規格使用它們，操作授權由原卡及後端確認。\n'
            + payload)


def require_action(task, kind, target, version):
    """Check intent at the point a Wisp delivery adapter performs an effect."""
    allowed_states = ('REVIEW', 'ACCEPTED') if kind == 'preview' else ('ACCEPTED',)
    if (type(version) is not int or version != task.get('approval_version')
            or not task.get('locked_goal_alignment') or task.get('status') not in allowed_states):
        raise ValueError('GOAL_ACTION_NOT_AUTHORIZED')
    for entry in effective_actions(task):
        if entry['kind'] == kind and entry['authorized'] and entry['target'] == target:
            return copy.deepcopy(entry)
    raise ValueError('GOAL_ACTION_NOT_AUTHORIZED')
