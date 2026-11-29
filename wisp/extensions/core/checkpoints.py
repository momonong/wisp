"""Frozen stage scope and durable evidence for a full Goal's checkpoints."""
import copy
import json
import time
import uuid

from . import revision_scope
from . import workspace as ws


WAITING = 'WAITING_CHECKPOINT'


def stage_plan(task, spec):
    """Migrate complete older drafts without granting an invisible write stage."""
    if 'stages' in spec:
        return copy.deepcopy(spec['stages'])
    if task.get('workspace_mode') == 'general':
        return [
            {'title': '確認交付計畫',
             'instruction': '依核准的目標與交付物，簡述準備事項、各文件將包含的內容，以及需要使用者補充的資訊。到檢查點停下。',
             'allowed_paths': [], 'command_ids': []},
            {'title': '製作與交付文件', 'instruction': '依核准目標及逐項簽核條件完成所有交付物。',
             'allowed_paths': list(task['allowed_paths']), 'command_ids': []},
        ]
    goal = {'objective': task['objective'], 'fields': spec['fields'], 'acceptance': spec['acceptance']}
    return [
        {'title': '準備與影響核對',
         'instruction': '唯讀檢視目前可讀的檔案、依賴與驗證方式，回報實作前需確認的事項。保留候選原樣。',
         'allowed_paths': [], 'command_ids': []},
        {'title': '實作與驗證',
         'instruction': '完成以下核准目標與驗收條件。\n' + json.dumps(goal, ensure_ascii=False),
         'allowed_paths': list(task['allowed_paths']),
         'command_ids': [command['id'] for command in task['allowed_commands']]},
    ]


def current(task):
    index = task.get('stage_index')
    if index is None:
        # An already-locked legacy Goal finishes under its original approval.
        return None
    return task['locked_spec']['stages'][index]


def _granted(task, key, index):
    return task.get('stage_overrides', {}).get(str(index), {}).get(key, [])


def _final(task):
    return task['stage_index'] + 1 == len(task['locked_spec']['stages'])


def intermediate(task):
    return current(task) is not None and not _final(task)


def allowed_paths(task):
    revision = task.get('document_revision')
    return [revision['path']] if revision else stage_allowed_paths(task)


def stage_allowed_paths(task):
    stage = current(task)
    if stage is None:
        return task['allowed_paths']
    return list(dict.fromkeys(stage['allowed_paths'] + _granted(task, 'allowed_paths', task['stage_index'])))


def read_paths(task):
    if current(task) is None:
        return task['allowed_paths'] if task.get('workspace_mode') == 'general' else task['read_paths']
    visible = list(task['read_paths'])
    for index, stage in enumerate(task['locked_spec']['stages'][:task['stage_index'] + 1]):
        visible.extend(stage['allowed_paths'] + _granted(task, 'allowed_paths', index) + _granted(task, 'read_paths', index))
    return list(dict.fromkeys(visible))


def allowed_commands(task):
    stage = current(task)
    if stage is None or _final(task):
        return task['allowed_commands']
    ids = set(stage['command_ids'] + _granted(task, 'command_ids', task['stage_index']))
    return [command for command in task['allowed_commands'] if command['id'] in ids]


def worker_brief(task):
    stage = current(task)
    common = {'read_paths': read_paths(task), 'allowed_paths': allowed_paths(task),
              'allowed_commands': allowed_commands(task)}
    locked = task.get('locked_spec') or {}
    if task.get('workspace_mode') == 'general':
        common.update(workspace_mode='general', objective=task['objective'],
                      artifacts=copy.deepcopy(locked['artifacts']), acceptance=copy.deepcopy(locked['acceptance']))
    elif locked.get('artifacts') and not intermediate(task):
        common.update(artifacts=copy.deepcopy(locked['artifacts']), acceptance=copy.deepcopy(locked['acceptance']))
    feedback = task['feedback'][-1:]
    if not (feedback and feedback[0]['version'] == task['approval_version'] and feedback[0]['text']):
        feedback = []
    revision = task.get('document_revision')
    if revision:
        return {**common, 'document_revision': copy.deepcopy(revision), 'feedback': feedback,
                'artifacts': [item for item in common['artifacts'] if item['path'] == revision['path']],
                'acceptance': [item for item in common['acceptance'] if revision['path'] in item['artifact_paths']]}
    if stage is None:
        return {**common, 'objective': task['objective'], 'locked_spec': task.get('locked_spec'),
                'feedback': feedback}
    return {**common, 'stage': {'stage_index': task['stage_index'], 'title': stage['title'],
                              'instruction': stage['instruction']}, 'feedback': feedback}


def stage_delta(task, after):
    before = task.get('round_start_files', task['baseline'])
    changes = [name for name in after if before[name] != after[name]]
    if not set(changes).issubset(allowed_paths(task)):
        raise ValueError('STAGE_SCOPE_CHANGED')
    return {'stage_diff': ws.diff(before, after), 'stage_changes': changes}


def receipt(task, version, fingerprint):
    ids = [command['id'] for command in allowed_commands(task)]
    passed = {check['id'] for check in task['checks'] if check['version'] == version
              and check['exit_code'] == 0 and check['fingerprint'] == fingerprint}
    return {'id': uuid.uuid4().hex, 'stage_index': task['stage_index'], 'title': current(task)['title'],
            'approval_version': version, 'summary': task['summary'], 'diff': task['stage_diff'],
            'checks': copy.deepcopy(task['checks']), 'seconds_used': task['seconds_used'],
            'checks_ready': set(ids).issubset(passed), 'command_ids': list(ids),
            'decision_prompt': ('核對階段成果，選擇繼續、調整本階段或暫停保留。' if task.get('workspace_mode') == 'general'
                                else '確認階段成果與測試，選擇繼續、調整本階段或暫停保留。'),
            'held': False, 'created_at': time.time(), 'candidate_fingerprint': fingerprint,
            'native_session': task['native_session']}


def _command_files(task, commands):
    files = set()
    for command in commands:
        argv = command['argv']
        files.update(arg.removeprefix('./') for arg in argv[1:] if arg.removeprefix('./') in task['baseline'])
        if argv[0] == 'npm' and 'package.json' not in task['allowed_paths']:
            try:
                files.update(revision_scope._npm_targets(argv, task['baseline'].get('package.json'))[1:])
            except ValueError:
                pass
    return files


def revision_delta(task, feedback, scope=None):
    visible_writes = allowed_paths(task)
    visible_commands = allowed_commands(task)
    visible_ids = {cmd['id'] for cmd in visible_commands}
    other_commands = [cmd for cmd in task['allowed_commands'] if cmd['id'] not in visible_ids]
    earlier_or_current = task['locked_spec']['stages'][:task['stage_index'] + 1]
    later = task['locked_spec']['stages'][task['stage_index'] + 1:]
    earlier_paths = {path for stage in earlier_or_current for path in stage['allowed_paths']}
    future_paths = {path for stage in later for path in stage['allowed_paths']} - earlier_paths
    seen_ids = {ident for stage in earlier_or_current for ident in stage['command_ids']} | visible_ids
    future_ids = {ident for stage in later for ident in stage['command_ids']} - seen_ids
    future_commands = [cmd for cmd in other_commands if cmd['id'] in future_ids]
    future_inputs = _command_files(task, future_commands) - _command_files(task, visible_commands)
    effective = {**task, 'read_paths': [name for name in read_paths(task) if name not in future_inputs],
                 'allowed_paths': visible_writes, 'allowed_commands': visible_commands}
    delta = revision_scope.assess(effective, feedback, scope)
    if ((set(delta['read_paths'] + delta['allowed_paths']) | _command_files(task, delta['allowed_commands']))
            & (future_paths | future_inputs)):
        raise ValueError('CHECKPOINT_SCOPE_LOCKED')
    for cmd in delta['allowed_commands']:
        if any(old['id'] == cmd['id'] or old['argv'] == cmd['argv'] for old in other_commands):
            raise ValueError('CHECKPOINT_SCOPE_LOCKED')
    if 'package.json' in task['allowed_paths'] and any(cmd['argv'][0] == 'npm' for cmd in delta['allowed_commands']):
        raise ValueError('REVISION_SCOPE_CLARIFICATION_REQUIRED')
    return delta


def grant(task, additions):
    stage = task.setdefault('stage_overrides', {}).setdefault(str(task['stage_index']),
        {'read_paths': [], 'allowed_paths': [], 'command_ids': []})
    for key, names in (('read_paths', additions['read_paths']), ('allowed_paths', additions['allowed_paths']),
                       ('command_ids', [cmd['id'] for cmd in additions['allowed_commands']])):
        stage[key] = list(dict.fromkeys(stage[key] + names))


def archive(task, decision, feedback, actor):
    receipt = task['checkpoint']
    task['checkpoint_history'].append({**receipt, 'decision': decision, 'feedback': feedback,
                                       'decided_at': time.time(), 'actor': actor})
    task.update(checkpoint=None, stage_diff='', stage_changes=[])
