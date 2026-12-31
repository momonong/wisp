"""Bounded local operator entry. Never register this function as a model tool."""
import hashlib
import json
import os
import time

from . import agy_worker, team_development as team, team_resume, team_tools, workspace as ws
from .service import require


_ACTOR = 'delegated-operator'
_ACTIVE = {'RUNNING', 'CANCEL_REQUESTED', 'WAITING_APPROVAL', 'VERIFYING'}


def objectives(reply, receipt):
    """A model may supply goal text, never authority, commands, or provider settings."""
    error = 'QUEUE_INVALID_REPLY'
    require(agy_worker._text(reply, 48000) and type(receipt) is dict
            and type(receipt.get('prompt_id')) is int and type(receipt.get('reply_id')) is int
            and 0 < receipt['prompt_id'] < receipt['reply_id']
            and receipt.get('reply_sha') == hashlib.sha256(reply.encode()).hexdigest(), error)
    raw = reply.strip()
    if raw.startswith('```json\n') and raw.endswith('\n```'):
        raw = raw[8:-4]
    try:
        data = json.loads(raw, object_pairs_hook=agy_worker._unique,
                          parse_constant=agy_worker._invalid_constant)
    except (ValueError, RecursionError):
        raise ValueError(error) from None
    require(type(data) is dict and set(data) == {'objectives'}, error)
    items = data['objectives']
    require(type(items) is list and 1 <= len(items) <= 12
            and all(agy_worker._text(x, 4000) and x == x.strip() and team_tools.safe(x)
                    and '::wisp-' not in x for x in items)
            and len(set(items)) == len(items), error)
    return items


def _write(path, event, *, mode='a'):
    with path.open(mode, encoding='utf-8') as stream:
        print(json.dumps(dict(at=time.time(), **event)), file=stream, flush=True)
        os.fsync(stream.fileno())


def _claim(service, session, source, receipt):
    key = ws.fingerprint([session, receipt['prompt_id']])
    directory = service.root / 'goal-queues'
    directory.mkdir(mode=0o700, exist_ok=True)
    path = directory / (key + '.jsonl')
    try:
        _write(path, dict(turn=key, source=ws.fingerprint(source), reply=receipt['reply_sha'],
                          reply_id=receipt['reply_id'], started=receipt['started']), mode='x')
    except FileExistsError:
        raise ValueError('QUEUE_ALREADY_CLAIMED') from None
    return path


def _watch(service, session, ident, deadline):
    while True:
        t = service.store.load(ident, session)
        require(t['approval_version'] == 1, 'QUEUE_VERSION_CHANGED')
        if t['status'] not in _ACTIVE:
            return t
        now = time.time()
        if now >= deadline and t['status'] == 'RUNNING':
            try:
                service.cancel(session, ident, 1)
            except ValueError:
                if service.store.load(ident, session)['status'] == 'RUNNING':
                    raise
        require(now < deadline + 90, 'QUEUE_STOP_UNCONFIRMED')
        time.sleep(1)


def _settled(service, session, ident, deadline, ready):
    t = _watch(service, session, ident, deadline)
    if (t['status'] in ('TERMINATION_UNKNOWN', 'PROCESS_TERMINATED')
            and t.get('requests') and t['requests'][-1].get('service') == 'gemini'
            and t['requests'][-1].get('phase') == 'work'
            and not t.get('cancel_requested') and time.time() < deadline - 90):
        try:
            team.reconcile_work(service, session, ident, 1, actor=_ACTOR)
        except ValueError:
            # No matching delivery. Never reissue that request.
            pass
        t = service.store.load(ident, session)
    if t['status'] == 'PROCESS_TERMINATED' and team_resume.eligible(t) and ready():
        team_resume.resume(service, session, ident, 1, actor=_ACTOR)
        t = _watch(service, session, ident, deadline)
    return t


def run(service, session, reply, receipt, source, selection, *, guard, permit):
    """Caller verifies the conversation and grant. Recheck host and source before approval."""
    items = objectives(reply, receipt)
    started = receipt.get('started')
    require(type(started) in (int, float) and started <= time.time() < started + 3600, 'QUEUE_EXPIRED')
    require(session and source.get('kind') == _ACTOR and source.get('session_id') == session
            and source.get('authorizing_thread_id') and source.get('authorization_reference')
            and selection.get('primary') and not selection.get('references')
            and callable(guard) and callable(permit), 'QUEUE_AUTHORITY')
    deadline = started + 3600
    path = _claim(service, session, source, receipt)
    rows, written, seen = [], set(), set()

    def ready():
        return time.time() < deadline - 120 and guard() is True and time.time() < deadline - 120

    def record(state, **extra):
        row = dict(index=len(rows), state=state, **extra)
        _write(path, row)
        rows.append(row)

    for objective in items:
        if not ready():
            record('stopped')
            break
        with service.store.connection() as conn:
            previous = conn.execute(
                "SELECT 1 FROM tasks WHERE session=? AND json_extract(body,'$.objective')=? LIMIT 1",
                (session, objective)).fetchone()
        if previous:
            record('duplicate')
            continue
        brief = dict(objective=objective, auto_develop=True, provider='hermes-openai-codex',
                     model=team.subscriptions.MODELS['codex'], reasoning_effort='high')
        try:
            proposal = service.propose(session, selection['primary'], brief, source=source,
                                       workspace_selection=selection)
        except ValueError as exc:
            reason = str(exc)
            record('scope_blocked', reason=reason if reason.startswith(('PROJECT_', 'TEAM_'))
                   and reason.replace('_', '').isalpha() and reason.isupper() and len(reason) < 60
                   else 'SCOPE_REJECTED')
            continue
        ident = proposal['objective_id']
        _write(path, dict(index=len(rows), state='proposed', id=ident))
        t = service.store.load(ident, session)
        require(t['source'] == source and t['workspace_selection'] == selection and t.get('project_plan')
                and t['objective'] == objective and t['approval_version'] == 1 and team.eligible(t),
                'QUEUE_SCOPE_CHANGED')
        writes = set(t['allowed_paths'])
        scope = set(t['baseline'])
        conflict = bool(writes & seen or scope & written)
        seen.update(scope)
        written.update(writes)
        if conflict or permit(t) is not True:
            record('overlap' if conflict else 'scope_blocked', id=ident)
            continue
        preview = team.preview(service, session, ident, 1, actor=_ACTOR)
        token = preview['confirmation']
        if not token or set(token['services']) != {'codex', 'gemini'} or token['requested'] is not None:
            record('quota_blocked', id=ident)
            continue
        if not ready():
            record('stopped', id=ident)
            break
        require(service.store.load(ident, session) == t, 'QUEUE_SCOPE_CHANGED')
        team.approve(service, session, ident, 1, token, actor=_ACTOR, until=deadline)
        t = _settled(service, session, ident, deadline, ready)
        record(t['status'], id=ident, used=t['requests_used'])
        if (t['process_status'] != 'PROCESS_TERMINATED' or t.get('cancel_requested')
                or t['status'] not in ('REVIEW', 'FAILED', 'TERMINATION_UNKNOWN', 'PROCESS_TERMINATED')):
            break
    return rows
