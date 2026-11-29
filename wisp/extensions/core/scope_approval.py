"""Expand one reviewed candidate after a durable decision on its exact scope."""
import copy
import time
from pathlib import PurePosixPath
from tempfile import TemporaryDirectory
import uuid

from . import workspace as ws
from . import workspace_context


def current(task):
    return {**{key: copy.deepcopy(task[key]) for key in ('read_paths', 'allowed_paths', 'allowed_commands')},
            'max_requests': task['limits']['max_requests']}


def execution_state(task):
    status = task['status']
    waiting = {'DRAFT': 'draft', 'PROPOSED': 'development_approval', 'WAITING_APPROVAL': 'test_approval',
               'WAITING_SCOPE_APPROVAL': 'scope_approval', 'SCOPE_APPROVED': 'resume_approved_scope',
               'WAITING_CHECKPOINT': 'checkpoint', 'REVIEW': 'candidate_review', 'ACCEPTED': 'apply_approval'}
    if ((task.get('integration') or {}).get('status') == 'APPLIED'
            or status == 'ACCEPTED' and (task.get('completion') or {}).get('source_apply_required') is False):
        return {'kind': 'finished', 'waiting_for': None}
    if status in waiting:
        return {'kind': 'waiting', 'waiting_for': waiting[status]}
    kind = 'active' if status in ('RUNNING', 'VERIFYING', 'CANCEL_REQUESTED') else 'stopped'
    return {'kind': kind, 'waiting_for': None}


def source_seed(task, added):
    baseline = task['baseline']
    names = set(added['read_paths'] + added['allowed_paths']) - baseline.keys()
    paths = names | baseline.keys()
    if any(parent.as_posix() in paths for name in paths for parent in PurePosixPath(name).parents):
        raise ValueError('SCOPE_PATH_CONFLICT')
    if len(paths) > 64:
        raise ValueError('PATH_COUNT_LIMIT')
    workspace_context.guard_primary(task, paths)
    contents, modes = workspace_context.read_source(task, sorted(names))
    if any(contents[name] is None for name in names.intersection(added['read_paths'])):
        raise ValueError('READ_FILE_MISSING')
    if sum(len((v or '').encode()) for v in (*baseline.values(), *contents.values())) > ws.MAX_TOTAL:
        raise ValueError('TOTAL_SIZE_LIMIT')
    return {'files': contents, 'modes': modes}


def propose(task, delta, feedback, channel, after, fingerprint):
    added = {key: delta[key] for key in ('read_paths', 'allowed_paths', 'allowed_commands', 'additional_requests')}
    seed = source_seed(task, added)
    if sum(len((v or '').encode()) for v in (*after.values(), *seed['files'].values())) > ws.MAX_TOTAL:
        raise ValueError('TOTAL_SIZE_LIMIT')
    task.setdefault('original_scope', current(task))
    task['scope_request'] = {'id': uuid.uuid4().hex, 'status': 'pending', 'version': task['approval_version'],
        'round': task.get('round', 1) + 1, 'original': current(task), 'added': added,
        'reason': delta['reason'], 'feedback': feedback, 'channel': channel, 'requested_at': time.time(),
        'return_status': task['status'], 'candidate_fingerprint': fingerprint, 'source_fingerprint': ws.fingerprint(seed)}
    task.update(status='WAITING_SCOPE_APPROVAL', deadline=None)


def grant(task, seed):
    """Record the exact, authorized bytes before attempting candidate filesystem I/O."""
    task.update(scope_seed=seed, status='SCOPE_APPROVED')


def hydrate(task, candidate):
    """Retry only the authorized additions. Never replace a previous-round file."""
    request, seed = task['scope_request'], task['scope_seed']
    baseline = task['baseline']
    all_names = list(baseline) + list(seed['files'])
    pending = [name for name, content in seed['files'].items() if content is not None]
    actual, modes = ws.candidate_snapshot(candidate, all_names, pending_files=pending)
    old = {name: actual[name] for name in baseline}
    if ws.fingerprint({'files': old, 'modes': {name: modes[name] for name in baseline}}) != request['candidate_fingerprint']:
        raise ValueError('CANDIDATE_CHANGED')
    # A hard stop during a write must not leave a temporary file inside the audited tree.
    with TemporaryDirectory(dir=candidate.parent) as staging:
        for name, content in seed['files'].items():
            if actual[name] is None:
                if content is not None:
                    ws.write(candidate, name, content, mode=seed['modes'][name], temporary_directory=staging)
            elif actual[name] != content or modes[name] != ws.output_mode(seed['modes'][name]):
                raise ValueError('CANDIDATE_CHANGED')
    after, final_modes = ws.candidate_snapshot(candidate, all_names)
    expected_modes = {name: modes[name] for name in baseline}
    expected_modes.update({name: None if content is None else ws.output_mode(seed['modes'][name])
                           for name, content in seed['files'].items()})
    if after != {**old, **seed['files']} or final_modes != expected_modes:
        raise ValueError('CANDIDATE_CHANGED')
    added = request['added']
    commands = ws.commands(task['allowed_commands'] + added['allowed_commands'])
    original_modes = task['baseline_modes'] if 'baseline_modes' in task else ws.file_modes(task['repo'], baseline)
    baseline.update(seed['files'])
    task['baseline_modes'] = {**original_modes, **seed['modes']}
    for key in ('read_paths', 'allowed_paths'):
        task[key] = list(dict.fromkeys(task[key] + added[key]))
    task['allowed_commands'] = commands
    task['limits']['max_requests'] += added['additional_requests']
    del task['scope_seed']
    return after
