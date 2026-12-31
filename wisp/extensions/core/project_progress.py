"""Read-only overview of visible conversations and their saved Wisp task cards."""

from hashlib import sha256
import json
import math
from pathlib import Path
import re
import subprocess
import threading
import time

from fastapi import HTTPException

from . import conversation_projects as projects
from . import memories, model_selection, team_development, team_summary
from .conversation_briefs import compact_heading
from .conversation_progress import _STATUS_HINTS
from .progress_text import check_counts, describe_delivery


_ORDER = ('decision', 'running', 'failed', 'other', 'completed')
_DECISIONS = {'PROPOSED', 'WAITING_APPROVAL', 'WAITING_SCOPE_APPROVAL', 'WAITING_CHECKPOINT',
              'SCOPE_APPROVED', 'SCOPE_RECOVERY_REQUIRED', 'REVIEW', 'ACCEPTED', 'TERMINATION_UNKNOWN'}

# Project just the facts needed for grouping, checks, team_summary and eligible().
# In particular, polling must not deserialize the saved source tree, diffs or private
# approval/dispatch payloads. Multi-path json_extract preserves booleans and nulls.
_FIELDS = ('session_id', 'objective_id', 'repo', 'updated_at', 'objective', 'status', 'stage_index',
           'mode', 'workspace_mode', 'case_only', 'workspace_selection.references', 'allowed_paths',
           'allowed_commands', 'requests_used', 'provider', 'model', 'reasoning_effort', 'team', 'error',
           'approval_version', 'candidate_fingerprint', 'changes', 'project_plan', 'checks',
           'integration.kind', 'integration.status', 'completion.source_apply_required')
_PATHS = ','.join(f"'$.{field}'" for field in _FIELDS)
_CARDS = f"""SELECT id, session, json_extract(body,{_PATHS}), json_array_length(body,'$.locked_spec.stages')
             FROM tasks WHERE session IN (SELECT value FROM json_each(?)) ORDER BY rowid DESC"""


def _gpu_usage():
    """Use only the local driver. Never enumerate remote hosts or process owners."""
    for executable in ('/usr/bin/nvidia-smi', '/usr/lib/wsl/lib/nvidia-smi'):
        if not Path(executable).is_file():
            continue
        try:
            output = subprocess.run(
                [executable, '--query-gpu=name,utilization.gpu,memory.used,memory.total',
                 '--format=csv,noheader,nounits'], check=True, timeout=2,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                env={'PATH': '/usr/bin:/bin', 'LANG': 'C'}, text=True).stdout
            rows = []
            for line in output.splitlines():
                name, percent, used, total = map(str.strip, line.split(','))
                percent, used, total = int(percent), int(used), int(total)
                if not (0 <= percent <= 100 and 0 <= used <= total and total > 0):
                    return []
                model = re.search(r'\bRTX [0-9]{4}(?: Laptop)?\b', name)
                rows.append(dict(name=model[0] if model else 'NVIDIA GPU', percent=percent,
                                 used_mib=used, total_mib=total))
            return rows
        except (OSError, ValueError, subprocess.SubprocessError):
            continue
    return []


_gpu_lock = threading.Lock()
_gpu_cache = None


def local_gpus():
    global _gpu_cache
    with _gpu_lock:
        if _gpu_cache is None or time.monotonic() - _gpu_cache[0] >= 60:
            _gpu_cache = (time.monotonic(), _gpu_usage())
        return _gpu_cache[1]


def _task(data):
    task = {}
    for field, value in zip(_FIELDS, json.loads(data)):
        if value is not None:
            parent, dot, child = field.partition('.')
            if dot:
                task.setdefault(parent, {})[child] = value
            else:
                task[field] = value
    return task


def _counts():
    return dict.fromkeys(('conversations', 'tasks', *_ORDER), 0)


def _safe(text):
    if not text or re.search(r'[/\\@]', text):
        return False
    try:
        memories.reject_sensitive(text)
    except ValueError:
        return False
    return True


def _heading(text, default):
    line = (text or '').partition('\n')[0]
    return (compact_heading(line) if _safe(line) else '') or default


def _progress(task, status):
    receipt = task.get('integration') or {}
    applied = receipt.get('status')
    delivery = describe_delivery(task)
    if applied == 'ROLLED_BACK':
        return 'other', delivery['label']
    if applied is not None and (applied != 'APPLIED' or status != 'ACCEPTED'):
        return 'decision', '套回狀態待核對'
    if delivery:
        return 'completed', delivery['label']
    if status in ('RUNNING', 'VERIFYING', 'CANCEL_REQUESTED'):
        state = 'running'
    elif status in _DECISIONS:
        state = 'decision'
    elif status == 'FAILED':
        state = 'failed'
    else:
        state = 'other'
    summary = team_summary.brief(task) or _STATUS_HINTS.get(status, '狀態待核對')
    if status == 'REVIEW' and not task.get('team'):
        passed, required, failed, unknown = check_counts(task)
        if required:
            summary = f'{passed}/{required} 項檢查通過，' + (
                '結果待核對' if unknown else '檢查失敗' if failed else '待重驗' if passed < required else '待驗收')
    return state, summary


def _item(task, session_id, tip, ident, stages):
    status = task.get('status')
    if status not in _STATUS_HINTS:
        status = 'UNKNOWN'
    state, summary = _progress(task, status)
    stage = task.get('stage_index')
    if type(stage) is int and stages and 0 <= stage < stages:
        summary = f'第 {stage+1}/{stages} 階段，{summary}'
    updated = task.get('updated_at')
    model = task.get('model')
    # A team card's initial model need not be the worker that received a part.
    single = not task.get('team')
    return {'session_id': session_id, 'conversation_id': tip, 'objective_id': ident,
            'title': _heading(task.get('objective'), '任務卡'), 'status': status,
            'state': state, 'summary': summary,
            'updated_at': updated if type(updated) in (int, float) and math.isfinite(updated) else None,
            'team_available': single and team_development.eligible(task),
            **({'model': model} if single and model in model_selection.MODELS else {})}


def _visible_rows(store):
    rows = {}
    with projects.session_db(store) as db:
        if db is None:
            return []
        offset = 0
        while True:
            page = db.list_sessions_rich(archived_only=False, include_archived=False,
                                         limit=100, offset=offset, compact_rows=True,
                                         order_by_last_active=True, exclude_sources=['cron'])
            for row in page:
                if not row.get('archived') and not row.get('hidden') and row.get('source') != 'cron':
                    rows.setdefault(projects.lineage(row)[0], row)
            if len(page) < 100:
                break
            offset += len(page)
    return list(rows.values())


def overview(store):
    rows = _visible_rows(store)
    totals = _counts()
    if not rows:
        return {'projects': [], 'totals': totals}
    native = projects.native_directory(store, rows)
    # Preserve the task owner for approval, the visible tip for conversation navigation.
    tips = {sid: row['id'] for row in rows for sid in projects.lineage(row)}
    ids = list(tips)
    cards = {row['id']: [] for row in rows}
    repos = {}
    with store.connection(immediate=False) as conn:
        conn.execute('PRAGMA query_only=ON')
        # Stream one card at a time. Do not load notes, transcript excerpts, or run
        # worker reconciliation. The directory and counts use the same task snapshot.
        for ident, sid, body, stages in conn.execute(_CARDS, (json.dumps(ids),)):
            task = _task(body)
            if task.get('session_id', sid) != sid or task.get('objective_id', ident) != ident:
                raise ValueError('TASK_SCOPE_CHANGED')
            item = _item(task, sid, tips[sid], ident, stages)
            cards[tips[sid]].append(item)
            if task.get('repo'):
                record = (item['updated_at'] or 0, task['repo'])
                if sid not in repos or record[0] > repos[sid][0]:
                    repos[sid] = record
        entries = projects.project_entries(conn, rows, ids, native,
                                           {sid: r[1] for sid, r in repos.items()}, include_pending=True)

    groups = {}
    for entry in entries:
        group, label = entry['group'], entry['project']
        if group and not _safe(group):
            group = 'opaque:' + sha256(group.encode()).hexdigest()
        if label and not _safe(label):
            label = '私人專案'
        sid = entry['id']
        if group not in groups:
            groups[group] = {'group': group, 'project': label, 'session_id': sid,
                             'category_key': entry['category_key'], 'category': entry['category'],
                             'title': _heading(entry['title'], '對話'), 'counts': _counts(), 'items': []}
        project = groups[group]
        counts = project['counts']
        counts['conversations'] += 1
        counts['tasks'] += len(cards[sid])
        for card in cards[sid]:
            counts[card['state']] += 1
            project['items'].append(card)

    for project in groups.values():
        for key, count in project['counts'].items():
            totals[key] += count
        project['items'].sort(key=lambda item: (_ORDER.index(item['state']), -(item['updated_at'] or 0)))
    return {'projects': list(groups.values()), 'totals': totals}


def mount(router, get_store):
    @router.get('/project-progress')
    def project_progress():
        try:
            return {**overview(get_store()), 'gpus': local_gpus()}
        except projects.CARD_READ_ERRORS:
            raise HTTPException(503, 'PROJECT_PROGRESS_UNAVAILABLE') from None
