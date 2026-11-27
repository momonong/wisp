"""The specification approved on the card and the evidence bound to each check."""
import copy


QUICK = 'quick_fix'
FIELDS = {
    'focused_goal': ('boundary', 'scope', 'approach'),
    'full_goal': ('audience', 'deliverable', 'architecture', 'interface', 'milestones', 'stop_conditions'),
}


MAX_STAGES = 32


def clean_spec(mode, document, commands, allowed_paths=()):
    keys = {'fields', 'acceptance', 'stages'} if mode == 'full_goal' else {'fields', 'acceptance'}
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
    ids = {cmd['id'] for cmd in commands}
    for row in criteria:
        if not isinstance(row, dict) or set(row) != {'steps', 'expected', 'command_id'}:
            raise ValueError('INVALID_GOAL_CRITERION')
        if not isinstance(row['command_id'], str) or row['command_id'] not in ids:
            raise ValueError('GOAL_CHECK_NOT_IN_SCOPE')
        result['acceptance'].append({'steps': text(row['steps']), 'expected': text(row['expected']),
                                     'command_id': row['command_id']})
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
    return bool(mode in FIELDS and task['allowed_paths'] and task['allowed_commands']
                and set(document.get('fields', {})) == set(FIELDS[mode])
                and document.get('acceptance'))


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
        command = criterion['command_id']
        check = checks.get(command)
        status = 'pending' if check is None else 'passed' if check['exit_code'] == 0 else 'failed'
        rows.append({**criterion, 'type': 'command', 'argv': commands[command], 'result': status, 'evidence': copy.deepcopy(check)})
    return rows


def archive_round(task):
    incremental = ({'round_diff': task['diff'], 'round_changes': list(task['changes'])} if task.get('round', 1) == 1
                   else {key: copy.deepcopy(task[key]) for key in ('round_diff', 'round_changes') if key in task})
    task.setdefault('round_history', []).append({
        'round': task.get('round', 1), 'diff': task['diff'], 'changes': list(task['changes']),
        **incremental,
        'checks': copy.deepcopy(task['checks']), 'native_session': task['native_session'],
        'feedback': task['feedback'][-1]['text'] if task['feedback'] else '',
        'approval_version': task['approval_version'], 'fingerprint': task.get('candidate_fingerprint'),
    })
    task['round'] = task.get('round', 1) + 1
