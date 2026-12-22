"""One user-approved text assignment on the active Wisp host.

The normal OpenCode worker, provider and original task budget are never changed.
Only an explicit preview may select another subscription. Never relay history,
tool output, account identifiers or the rest of the card.
"""
import hashlib
import hmac
import json
import secrets
import threading
import time
import uuid
from pathlib import Path

from . import agy_dispatch, agy_worker, model_ledger, subscription_quota as quota
from .provider import CodexTransport, WORKER_RESPONSES_URL

_PREVIEW_KEY = secrets.token_bytes(32)
_ACTIVE = set()
_LOCK = threading.Lock()
SERVICES = ('codex', 'gemini')
MODELS = {'codex': 'gpt-6.3-astra', 'gemini': 'gemini-4-neon-high'}
WORK = ('implementation', 'test', 'documentation', 'review')


class Unavailable(ValueError):
    """Error codes are local constants. Never render provider error text."""


def _now():
    return int(time.time())


def _codex():
    from agent.account_usage import fetch_account_usage
    from .runtime import current_development_route

    provider, model, effort = current_development_route()
    if provider != model_ledger.SUBSCRIPTION or model != MODELS['codex'] or effort != 'high':
        raise Unavailable('profile')
    snap = fetch_account_usage('openai-codex', read_only=True)
    if not snap or snap.provider != 'openai-codex' or not snap.available or not snap.identity:
        raise Unavailable('usage')
    return quota.codex(snap.raw['rate_limit'], _now()), snap.identity


def _gemini(salt):
    exe, host = agy_worker._inspect(salt)
    if MODELS['gemini'] not in host['models']:
        raise Unavailable('model')
    raw = agy_worker._call(exe, 'usage', '--json')
    data = json.loads(raw, object_pairs_hook=agy_worker._unique, parse_constant=agy_worker._invalid_constant)
    if (data['status'] != 'SUCCESS' or data['command']['name'] != 'usage'
            or agy_worker._login(exe, salt)[0] != host['account']):
        raise Unavailable('usage')
    return quota.gemini(data['command']['data']['groups'], _now()), host['account']


def _probe(service, salt):
    # A failed lookup is not a zero balance. Keep failures local to each provider.
    try:
        if service == 'codex':
            return _codex()
        if service == 'gemini':
            return _gemini(salt)
        raise Unavailable('service')
    except Exception:
        # Import errors, CLI errors and provider exceptions may include login details.
        return {'state': 'unknown', 'checked_at': _now(), 'windows': []}, None


def limits():
    salt = uuid.uuid4().hex
    return {s: _probe(s, salt)[0] for s in SERVICES}


def _scope(task, spec, actor):
    source = task.get('source') or {}
    if not (task['session_id'] == source.get('session_id') == spec['session_id']
            and task['objective_id'] == spec['task_id']
            and task['approval_version'] == spec['version']
            and task.get('candidate_fingerprint') == spec['fingerprint']
            and task.get('repo') and task.get('workspace_mode') in (None, 'repo')
            and not task.get('case_only')
            and (task['status'] == 'REVIEW' or (task['status'] == 'ACCEPTED'
                  and (task.get('integration') or {}).get('status') == 'APPLIED'))):
        raise Unavailable('card_changed')
    if actor == 'delegated-operator':
        if (source.get('kind') != actor or not source.get('authorizing_thread_id')
                or not source.get('authorization_reference')):
            raise Unavailable('delegation')
    elif actor != 'human' or source.get('kind') not in ('hermes-conversation', 'delegated-operator'):
        raise Unavailable('scope')


def _validate(store, spec, actor):
    if (type(spec) is not dict or spec.keys() != {'task_id', 'session_id', 'version', 'fingerprint',
                                                  'work', 'requested', 'prompt'}
            or not agy_dispatch._hex(spec['task_id'], 32)
            or not agy_dispatch._hex(spec['fingerprint'], 64)
            or type(spec['session_id']) is not str or not 1 <= len(spec['session_id'].strip()) <= 256
            or type(spec['version']) is not int or spec['version'] < 1
            or spec['work'] not in WORK or spec['requested'] not in (*SERVICES, None)):
        raise Unavailable('scope')
    if not agy_worker.public_prompt(spec['prompt']) or spec['prompt'] != spec['prompt'].strip():
        raise Unavailable('public_text_only')
    task = store.load(spec['task_id'], spec['session_id'])
    _scope(task, spec, actor)
    return task


def _approval(spec, service, job, issued, principal, actor):
    # This binds the reviewed selection to the current account. It is not authentication.
    binding = agy_dispatch._digest([spec, service, MODELS[service], 'high', job, issued, principal, actor])
    return hmac.digest(_PREVIEW_KEY, binding.encode(), 'sha256').hex()


def preview(store, spec, *, actor):
    _validate(store, spec, actor)
    job = uuid.uuid4().hex
    permitted = [spec['requested']] if spec['requested'] else list(SERVICES)
    readings = {s: _probe(s, job) for s in permitted}
    snapshots = {s: pair[0] for s, pair in readings.items()}
    now = _now()
    try:
        selected = quota.choose(spec['work'], snapshots, permitted=permitted, now=now, requested=spec['requested'])
    except ValueError:
        return {'limits': snapshots, 'selection': None}
    _scope(store.load(spec['task_id'], spec['session_id']), spec, actor)
    primary = quota.preferred(spec['work'])
    reason = 'manual' if spec['requested'] else 'preferred'
    if not spec['requested'] and selected != primary:
        reason = 'low' if snapshots[primary]['state'] == 'ready' else snapshots[primary]['state']
    return {'limits': snapshots, 'reason': reason, 'selection': {
        'job': job, 'service': selected, 'model': MODELS[selected], 'issued': now,
        'approval': _approval(spec, selected, job, now, readings[selected][1], actor)}}


def _codex_text(prompt, transport):
    call = transport(MODELS['codex'], reasoning_effort='high')
    result = call({'url': WORKER_RESPONSES_URL, 'body': {
        'model': MODELS['codex'], 'instructions': 'Only answer the supplied development brief as text. Do not use tools.',
        'input': [{'role': 'user', 'content': [{'type': 'input_text', 'text': prompt}]}],
        'tools': [], 'tool_choice': 'none'}}, 120)
    if result.get('status') != 200:
        raise Unavailable('incomplete')
    completed = None
    for block in result['body'].replace('\r\n', '\n').split('\n\n'):
        lines = [line[5:].lstrip() for line in block.splitlines() if line.startswith('data:')]
        if not lines or lines == ['[DONE]']:
            continue
        event = json.loads('\n'.join(lines), object_pairs_hook=agy_worker._unique,
                           parse_constant=agy_worker._invalid_constant)
        if event.get('type') in ('response.failed', 'response.incomplete', 'error'):
            raise Unavailable('incomplete')
        if event.get('type') == 'response.completed':
            if completed is not None:
                raise Unavailable('conflict')
            completed = event['response']
    if not completed or completed.get('status') != 'completed':
        raise Unavailable('incomplete')
    blocks = []
    for item in completed['output']:
        if item['type'] == 'reasoning':
            continue
        if item['type'] != 'message' or item.get('role') != 'assistant':
            raise Unavailable('unexpected_output')
        for part in item['content']:
            if part['type'] != 'output_text' or type(part.get('text')) is not str:
                raise Unavailable('unexpected_output')
            blocks.append(part['text'])
    return ''.join(blocks), model_ledger.token_usage(completed.get('usage')) or {}


def _gemini_text(store, selection, identity, prompt):
    packet = dict(job=selection['job'], slot='local', account=identity, salt=selection['job'],
                  model=selection['model'], prompt=prompt)
    receipt = agy_worker.run_job(packet, slot='local', digest=agy_dispatch._digest(packet),
                                 state_dir=Path(store.root)/'agy-jobs')
    if (receipt['status'] != 'completed' or receipt['digest'] != agy_dispatch._digest(packet)
            or any(receipt[k] != packet[k] for k in ('slot', 'model', 'job', 'account'))):
        raise Unavailable('receipt_mismatch')
    return receipt['response'], model_ledger.token_usage(receipt.get('usage')) or {}


def in_flight(session_id, task_id, job):
    with _LOCK:
        return (session_id, task_id, job) in _ACTIVE


def receipt(store, *, session_id, task_id, job):
    """Check only the original reservation. Never start or retry a model call."""
    if not agy_dispatch._hex(job, 32) or not agy_dispatch._hex(task_id, 32) or not session_id:
        raise ValueError('invalid_scope')
    task = store.load(task_id, session_id)
    for row in task.get('agy_reviews', []):
        if row.get('slot') == 'local' and row.get('job') == job:
            if row.get('status') == 'completed':
                return {'status': 'completed'}
            break
    else:
        row = None
    # A live handler knows a request is pending. After a crash SQLite retains
    # the unknown reservation, so the next process cannot repeat the send.
    if in_flight(session_id, task_id, job):
        return {'status': 'inflight'}
    return {'status': 'unknown' if row else 'absent'}


def send(store, spec, selection, *, actor, codex_transport=CodexTransport):
    task = _validate(store, spec, actor)
    if (type(selection) is not dict or selection.keys() != {'job', 'service', 'model', 'issued', 'approval'}
            or not agy_dispatch._hex(selection['job'], 32) or not agy_dispatch._hex(selection['approval'], 64)
            or selection['service'] not in SERVICES
            or (spec['requested'] is not None and selection['service'] != spec['requested'])
            or selection['model'] != MODELS[selection['service']] or type(selection['issued']) is not int
            or not 0 <= _now() - selection['issued'] <= 120):
        raise Unavailable('preview_changed')
    key = spec['session_id'], spec['task_id'], selection['job']
    with _LOCK:
        if key in _ACTIVE:
            return {'status': 'inflight'}
        _ACTIVE.add(key)
    try:
        return _dispatch(store, task, spec, selection, actor, codex_transport)
    finally:
        with _LOCK:
            _ACTIVE.discard(key)


def _dispatch(store, task, spec, selection, actor, codex_transport):
    job, selected = selection['job'], selection['service']
    prompt = spec['prompt']
    prompt_hash = hashlib.sha256(prompt.encode('utf-8')).hexdigest()
    for row in task.get('agy_reviews', []):
        if row.get('job') == job:
            if (row.get('slot') != 'local' or row.get('version') != spec['version']
                    or row.get('fingerprint') != spec['fingerprint'] or row.get('work') != spec['work']
                    or row.get('provider') != selected
                    or row.get('prompt_sha256') != prompt_hash):
                raise Unavailable('duplicate')
            if row.get('status') == 'completed':
                return {'job': job, 'service': selected, 'status': 'completed'}
            raise Unavailable('unconfirmed')
    snapshot, identity = _probe(selected, job)
    now = _now()
    if (not identity or not 0 <= now - selection['issued'] <= 120
            or not hmac.compare_digest(_approval(spec, selected, job, selection['issued'], identity, actor),
                                       selection['approval'])):
        raise Unavailable('preview_changed')
    # Never silently change provider after preview. Even the chosen service must still be ready.
    try:
        quota.choose(spec['work'], {selected: snapshot}, permitted=[selected], requested=selected, now=now)
    except ValueError:
        raise Unavailable('quota_changed') from None
    binding = dict(job=job, slot='local', model=selection['model'], provider=selected, work=spec['work'],
                   version=spec['version'], fingerprint=spec['fingerprint'],
                   prompt_sha256=prompt_hash, committed_at=now)

    def reserve(task):
        _scope(task, spec, actor)
        rows = task.setdefault('agy_reviews', [])
        for row in rows:
            if row.get('job') == job or (row.get('prompt_sha256') == binding['prompt_sha256']
                                         and (row.get('version') == spec['version'] or row.get('status') == 'unknown')):
                raise Unavailable('duplicate')
            if row.get('status') == 'unknown' and row.get('provider', 'gemini') == selected:
                raise Unavailable('pending')
        rows.append(dict(binding, status='unknown'))

    scope = dict(session=spec['session_id'], version=spec['version'])
    store.update(spec['task_id'], reserve, **scope, event='subscription-reserved')
    # From this point any exception leaves the reservation intact. No retry or fallback.
    try:
        if selected == 'gemini':
            answer, usage = _gemini_text(store, selection, identity, prompt)
        else:
            answer, usage = _codex_text(prompt, codex_transport)
        if not agy_worker._text(answer, 16000):
            raise Unavailable('incomplete')

        def attach(task):
            _scope(task, spec, actor)
            entry, = [row for row in task['agy_reviews'] if row.get('job') == job]
            if entry != dict(binding, status='unknown'):
                raise Unavailable('conflict')
            entry.update(status='completed', response=answer, usage=usage)

        store.update(spec['task_id'], attach, **scope, event='subscription-completed')
    except Exception:
        raise Unavailable('unconfirmed') from None
    return {'job': job, 'service': selected, 'status': 'completed'}
