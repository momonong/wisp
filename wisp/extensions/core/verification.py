"""Explicit, model-free verification of a stopped candidate; never retry UNKNOWN."""
import hashlib
import json
import time
import uuid

from . import workspace as ws
from . import artifacts, checkpoints, manual_reviews
from .service import needs_reverification, require

MAX_SECONDS = 120


def eligible(task, version):
    from .executor import identity
    require(task['approval_version'] == version, 'VERSION_CONFLICT')
    stopped = task['status'] in ('FAILED', 'REVIEW', 'PROCESS_TERMINATED') and not task.get('completion')
    require((stopped or needs_reverification(task)) and
            task['process_status'] == 'PROCESS_TERMINATED', 'STATE_CONFLICT')
    require(not any(r['status'] in ('unknown', 'inflight', 'reserved') for r in task['requests']), 'REQUEST_UNSETTLED')
    worker = task.get('worker')
    require(not worker or identity(worker['pid']) != worker['start'], 'WORKER_STILL_RUNNING')
    if checkpoints.intermediate(task):
        require(checkpoints.allowed_commands(task), 'CHECKPOINT_STAGE_HAS_NO_CHECKS')
        native = task.get('native_session')
        require(isinstance(native, str) and native.strip(), 'CHECKPOINT_SESSION_UNSETTLED')
    else:
        require(task['allowed_commands'] or manual_reviews.criteria(task), 'CHECKS_REQUIRED')


def _stage_binding(task):
    if checkpoints.intermediate(task):
        return {'index': task['stage_index'], 'native_session': task['native_session'],
                'commands': checkpoints.allowed_commands(task)}
    return None


def _candidate(service, task):
    after, files, fingerprint = service.candidate_state(task)
    stage = checkpoints.stage_delta(task, after) if checkpoints.current(task) is not None else {}
    return after, files, fingerprint, stage


def token_for(task, fingerprint):
    verification = task.get('verification') or {}
    value = [task['objective_id'], task['session_id'], task['approval_version'], fingerprint,
        checkpoints.allowed_commands(task), _stage_binding(task), verification.get('id'), verification.get('status')]
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def preview(service, session, ident, version):
    task = service.store.load(ident, session)
    eligible(task, version)
    _, files, fingerprint, stage = _candidate(service, task)
    return {'objective_id': ident, 'approval_version': version, 'files': stage.get('stage_changes', files),
        'commands': checkpoints.allowed_commands(task), 'max_seconds': MAX_SECONDS, 'model_requests': 0,
        'token': token_for(task, fingerprint)}


def begin(service, session, ident, version, token, actor):
    require(service.verify_launch is not None, 'VERIFIER_NOT_CONFIGURED')
    def start(task):
        eligible(task, version)
        service._actor(task, actor)
        after, files, fingerprint, stage = _candidate(service, task)
        require(token == token_for(task, fingerprint), 'PREVIEW_CHANGED')
        service.preflight('verification')
        now = time.time()
        binding = _stage_binding(task)
        if task.get('verification'):
            task.setdefault('verification_history', []).append(task['verification'])
        if task.get('completion'):
            task.setdefault('completion_history', []).append(task['completion'])
        task.update(status='VERIFYING', checks=[], worker=None, process_status='STARTING',
            completion=None, baseline_modes=service.source_modes(task),
            candidate_fingerprint=fingerprint, diff=ws.diff(task['baseline'], after), changes=files,
            **service.round_diff_fields(task, after), **stage,
            verification={'id': uuid.uuid4().hex, 'actor': actor, 'status': 'RUNNING', 'approval_version': version,
                'started_at': now, 'deadline': now + MAX_SECONDS, 'fingerprint': fingerprint,
                **({'stage': binding} if binding is not None else {}),
                'prior_status': task['status'], 'prior_error': task.get('error'), 'model_requests': 0})
    task = service.store.update(ident, start, session=session, version=version, event='verification-approved')
    try:
        service.verify_launch(task)
    except Exception:
        service.terminated(ident, version, confirmed=False)
        raise ValueError('VERIFIER_START_UNCONFIRMED') from None
    return service.snapshot(session, ident)


def run_verification(service, ident, version, *, execute=None):
    from .executor import execute_check
    execute = execute or execute_check
    task = service.store.load(ident)
    verification = task['verification']
    require(task['approval_version'] == version and task['status'] in ('VERIFYING', 'CANCEL_REQUESTED'), 'STATE_CONFLICT')
    binding = verification.get('stage')
    commands = checkpoints.allowed_commands(task)
    require(binding == _stage_binding(task), 'CHECKPOINT_MISMATCH')
    if binding is not None:
        claimed = False
        def claim(current):
            nonlocal claimed
            record = current['verification']
            require(record['id'] == verification['id'] and record['status'] == 'RUNNING'
                    and current['status'] in ('VERIFYING', 'CANCEL_REQUESTED'), 'STATE_CONFLICT')
            require(binding == _stage_binding(current), 'CHECKPOINT_MISMATCH')
            if record.get('claimed'):
                return False
            record['claimed'] = True
            claimed = True
        task = service.store.update(ident, claim, version=version, event='stage-verification-claimed')
        if not claimed:
            return service.snapshot(task['session_id'], ident)
    fingerprint = verification['fingerprint']
    results, error = [], None
    def cancelled():
        current = service.store.load(ident)
        return (current['status'] != 'VERIFYING' or current['approval_version'] != version or
            current.get('verification', {}).get('id') != verification['id'] or time.time() >= verification['deadline'])
    try:
        for command in commands:
            require(not cancelled(), 'CANCELLED')
            _, _, before, _ = _candidate(service, task)
            require(before == fingerprint, 'CANDIDATE_CHANGED')
            result = execute(service.candidate(ident), command['argv'], verification['deadline'] - time.time(), cancelled=cancelled)
            _, _, after, _ = _candidate(service, task)
            require(after == fingerprint, 'CANDIDATE_CHANGED')
            results.append({'id': command['id'], 'version': version, 'fingerprint': fingerprint,
                'exit_code': result.get('exit_code'), 'stdout': result.get('stdout', '')[:16000],
                'stderr': result.get('stderr', '')[:16000], 'code': result.get('code', '')})
    except Exception as exc:
        error = str(exc)[:200] if isinstance(exc, ValueError) else type(exc).__name__
    def finished(current):
        require(current['verification']['id'] == verification['id'], 'STATE_CONFLICT')
        require(current['status'] in ('VERIFYING', 'CANCEL_REQUESTED'), 'STATE_CONFLICT')
        was_cancelled = current['status'] == 'CANCEL_REQUESTED'
        # Final readback under the task lock protects the evidence boundary.
        try:
            final_files, _, final, _ = _candidate(service, current)
            unchanged = final == fingerprint
        except (ValueError, OSError):
            unchanged = False
        failure = (error or ('CHECKPOINT_MISMATCH' if binding != _stage_binding(current) else None)
                   or (None if unchanged else 'CANDIDATE_CHANGED'))
        checked = not failure and len(results) == len(commands)
        passed = checked and all(c['exit_code'] == 0 for c in results)
        current.update(status='PROCESS_TERMINATED' if was_cancelled else 'REVIEW' if passed else 'FAILED',
            process_status='PROCESS_TERMINATED', checks=results if unchanged else [])
        current['verification'].update(status='CANCELLED' if was_cancelled else 'PASSED' if passed else 'FAILED',
            finished_at=time.time(), error=failure)
        if binding is None and not was_cancelled and unchanged:
            artifacts.capture(current, final_files)
        if binding is not None and not was_cancelled and checked:
            current.update(status=checkpoints.WAITING, deadline=None,
                summary='已離線驗證停止時保留的階段候選。核對本階段差異與測試結果後再決定是否接續。')
            current['checkpoint'] = checkpoints.receipt(current, version, fingerprint)
    service.store.update(ident, finished, version=version, event='verification-finished')
    return service.snapshot(task['session_id'], ident)
