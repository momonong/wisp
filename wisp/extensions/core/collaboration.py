"""The specification approved on the card and the evidence bound to each check."""
import copy


QUICK = 'quick_fix'
FIELDS = {
    'focused_goal': ('boundary', 'scope', 'approach'),
    'full_goal': ('audience', 'deliverable', 'architecture', 'interface', 'milestones', 'stop_conditions'),
}


def clean_spec(mode, document, commands):
    if not isinstance(document, dict) or set(document) - {'fields', 'acceptance'}:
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
