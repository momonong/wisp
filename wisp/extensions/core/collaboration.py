"""The specification approved on the card and the evidence bound to each check."""
import copy
import re

from . import artifacts, general_goal, goal_alignment, manual_reviews


QUICK = 'quick_fix'
FIELDS = {
    'focused_goal': ('boundary', 'scope', 'approach'),
    'full_goal': ('audience', 'deliverable', 'architecture', 'interface', 'milestones', 'stop_conditions'),
}


MAX_STAGES = 32


def clean_spec(mode, document, commands, allowed_paths=(), *, general=False):
    keys = {'fields', 'acceptance', 'stages'} if mode == 'full_goal' else {'fields', 'acceptance'}
    keys.update(('artifacts', 'questions'))
    if general:
        keys.add('pending_inputs')
    if not isinstance(document, dict) or set(document) - keys:
        raise ValueError('INVALID_GOAL_SPEC')
    fields = document.get('fields', {})
    criteria = document.get('acceptance', [])
    if (not isinstance(fields, dict) or set(fields) - set(FIELDS[mode])
            or not isinstance(criteria, list) or len(criteria) > 32):
        raise ValueError('INVALID_GOAL_SPEC')
    def text(value):
        if not isinstance(value, str) or not value.strip() or len(value) > 2000:
            raise ValueError('INVALID_GOAL_SPEC_TEXT')
        return value.strip()
    result = {'fields': {key: text(value) for key, value in fields.items()}, 'acceptance': []}
    if 'questions' in document:
        result['questions'] = goal_alignment.clean_questions(document['questions'])
    ids = {cmd['id'] for cmd in commands}
    manifest = artifacts.clean_manifest(document.get('artifacts', []), allowed_paths)
    if 'artifacts' in document:
        result['artifacts'] = manifest
    if general:
        general_goal.fill_delivery_scope(mode, result)
        if 'pending_inputs' in document:
            pending = document['pending_inputs']
            if not isinstance(pending, list) or len(pending) > 16:
                raise ValueError('INVALID_GOAL_SPEC')
            result['pending_inputs'] = [text(item) for item in pending]
    artifact_paths = {entry['path'] for entry in manifest}
    manual_ids = set()
    for row in criteria:
        if not isinstance(row, dict):
            raise ValueError('INVALID_GOAL_CRITERION')
        kind = row.get('type', 'command')
        if kind == 'manual_review':
            if set(row) != {'type', 'id', 'steps', 'expected', 'artifact_paths'}:
                raise ValueError('INVALID_GOAL_CRITERION')
            ident, paths = row['id'], row['artifact_paths']
            if (not isinstance(ident, str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', ident)
                    or ident in manual_ids or not isinstance(paths, list) or not paths
                    or any(not isinstance(path, str) or path not in artifact_paths for path in paths)
                    or len(set(paths)) != len(paths)):
                raise ValueError('INVALID_GOAL_MANUAL_REVIEW')
            manual_ids.add(ident)
            item = {'type': kind, 'id': ident, 'artifact_paths': list(paths)}
        else:
            if kind != 'command' or set(row) - {'type'} != {'steps', 'expected', 'command_id'}:
                raise ValueError('INVALID_GOAL_CRITERION')
            if not isinstance(row['command_id'], str) or row['command_id'] not in ids:
                raise ValueError('GOAL_CHECK_NOT_IN_SCOPE')
            item = {'command_id': row['command_id']}
            if 'type' in row:
                item['type'] = 'command'
        result['acceptance'].append({**item, 'steps': text(row['steps']), 'expected': text(row['expected'])})
    if 'stages' in document:
        stages = document['stages']
        if not isinstance(stages, list) or not 2 <= len(stages) <= MAX_STAGES:
            raise ValueError('INVALID_GOAL_STAGE_COUNT')
        result['stages'] = []
        for stage in stages:
            if not isinstance(stage, dict) or set(stage) != {'title', 'instruction', 'allowed_paths', 'command_ids'}:
                raise ValueError('INVALID_GOAL_STAGE')
            paths = stage['allowed_paths']
            selected = stage['command_ids']
            for values, permitted, code in ((paths, allowed_paths, 'GOAL_STAGE_PATH_NOT_IN_SCOPE'),
                                           (selected, ids, 'GOAL_STAGE_CHECK_NOT_IN_SCOPE')):
                if (not isinstance(values, list) or any(not isinstance(v, str) or v not in permitted for v in values)
                        or len(set(values)) != len(values)):
                    raise ValueError(code)
            title = text(stage['title'])
            if len(title) > 120:
                raise ValueError('INVALID_GOAL_STAGE_TITLE')
            result['stages'].append({'title': title, 'instruction': text(stage['instruction']),
                                     'allowed_paths': list(paths), 'command_ids': list(selected)})
        if set(result['stages'][-1]['command_ids']) != ids:
            raise ValueError('GOAL_STAGE_FINAL_CHECKS_REQUIRED')
    return result


def ready(task):
    document = task.get('spec', {})
    mode = task.get('mode')
    return bool(mode in FIELDS and (task['allowed_paths'] or document.get('artifacts'))
                and set(document.get('fields', {})) == set(FIELDS[mode])
                and document.get('acceptance')
                and not goal_alignment.has_blocker(task)
                and goal_alignment.within_budget(task.get('goal_alignment'))
                and (task.get('workspace_mode') != 'general' or general_goal.ready(document)))


def results(task):
    locked = task.get('locked_spec')
    if not locked:
        return []
    checks = {row['id']: row for row in task['checks']
              if row['version'] == task['approval_version'] and task.get('candidate_fingerprint')
              and row.get('fingerprint') == task['candidate_fingerprint']}
    commands = {c['id']: c['argv'] for c in task['allowed_commands']}
    rows = []
    for criterion in locked['acceptance']:
        if criterion.get('type') == 'manual_review':
            rows.append(manual_reviews.result(task, criterion))
            continue
        command = criterion['command_id']
        check = checks.get(command)
        status = 'pending' if check is None else 'passed' if check['exit_code'] == 0 else 'failed'
        rows.append({**criterion, 'type': 'command', 'argv': commands[command], 'result': status, 'evidence': copy.deepcopy(check)})
    return rows


def require_acceptance(task):
    version = task['approval_version']
    fingerprint = task.get('candidate_fingerprint')
    manual = manual_reviews.criteria(task)
    checks = {c['id']: c for c in task['checks'] if c['version'] == version and c['fingerprint'] == fingerprint}
    if (not task['allowed_commands'] and not manual) or any(
            cmd['id'] not in checks or checks[cmd['id']]['exit_code'] != 0 for cmd in task['allowed_commands']):
        raise ValueError('CHECKS_REQUIRED')
    delivered = {row['path'] for row in task.get('artifacts', [])
                 if row['available'] and row['version'] == version and row['sha256']}
    if any(row['path'] not in delivered for row in (task.get('locked_spec') or {}).get('artifacts', [])):
        raise ValueError('ARTIFACT_REQUIRED')
    decisions = [manual_reviews.result(task, item) for item in manual]
    if any(row['result'] != 'passed' for row in decisions):
        raise ValueError('MANUAL_REVIEWS_REQUIRED')
    return [row['evidence'] for row in decisions]


def archive_round(task):
    incremental = ({'round_diff': task['diff'], 'round_changes': list(task['changes'])} if task.get('round', 1) == 1
                   else {key: copy.deepcopy(task[key]) for key in ('round_diff', 'round_changes') if key in task})
    task.setdefault('round_history', []).append({
        'round': task.get('round', 1), 'diff': task['diff'], 'changes': list(task['changes']),
        **incremental,
        **({'artifacts': copy.deepcopy(task['artifacts']),
            'manual_reviews': [copy.deepcopy(row) for row in task.get('manual_reviews', [])
                               if row['approval_version'] == task['approval_version']]}
           if (task.get('locked_spec') or {}).get('artifacts') else {}),
        'checks': copy.deepcopy(task['checks']), 'native_session': task['native_session'],
        'feedback': task['feedback'][-1]['text'] if task['feedback'] else '',
        'approval_version': task['approval_version'], 'fingerprint': task.get('candidate_fingerprint'),
    })
    task['round'] = task.get('round', 1) + 1
