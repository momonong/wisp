"""Prepare a Markdown attachment for the user to take to Antigravity."""
import json
import re
import shlex


TEXT = {'type': 'string', 'minLength': 1, 'maxLength': 8000}
TASK = {
    'type': 'object',
    'properties': {'task': TEXT, 'deliverable': TEXT},
    'required': ['task', 'deliverable'],
    'additionalProperties': False,
}
SCHEMA = {
    'name': 'wisp_agy_handoff',
    'description': '整理給使用者親自交給 agy 的 Markdown 目標文件。在原對話回傳附件。',
    'parameters': {
        'type': 'object',
        'properties': {
            'title': {**TEXT, 'maxLength': 160}, 'goal': TEXT, 'context': TEXT, 'scope': TEXT,
            'tasks': {'type': 'array', 'minItems': 1, 'maxItems': 32, 'items': TASK,
                      'description': '依相依順序拆分工作，各自寫出具體交付物。'},
            'acceptance': {'type': 'array', 'minItems': 1, 'maxItems': 32, 'items': TEXT,
                           'description': '使用者可核對的完成條件與驗證方法。'},
        },
        'required': ['title', 'goal', 'tasks', 'acceptance'],
        'additionalProperties': False,
    },
}


def is_direct_call(tool_name, args):
    if re.match(r'^(?:mcp_+)?(?:agy|antigravity)(?:_|$)', tool_name, re.I):
        return True
    if tool_name != 'terminal' or not isinstance(args, dict) or not isinstance(args.get('command'), str):
        return False
    # Match the executable position in ordinary shell commands. Quoted arguments
    # such as a commit message mentioning agy remain ordinary text.
    separators = ';&|()\n'
    lexer = shlex.shlex(args['command'], posix=False, punctuation_chars=separators)
    lexer.whitespace = ' \t\r'
    lexer.whitespace_split = True
    command_start = True
    try:
        for word in lexer:
            if all(char in separators for char in word):
                command_start = True
            elif command_start:
                executable = word.strip('"\'').replace('\\', '/').rsplit('/', 1)[-1].lower()
                if executable in ('agy', 'agy.exe', 'agy.cmd', 'agy.bat', 'agy.ps1'):
                    return True
                command_start = executable in ('command', 'exec', 'env', 'call') or bool(re.match(r'^[A-Za-z_]\w*=', word))
    except ValueError:
        pass  # An incomplete shell command has no further complete tokens.
    return False


def text(value, limit=8000):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or '\0' in value:
        raise ValueError('交接內容需要有效的文字。')
    return value.strip()


def items(value):
    if not isinstance(value, list) or not 1 <= len(value) <= 32:
        raise ValueError('請列出交接的子任務與驗收條件。')
    return value


def list_item(marker, body):
    return marker + body.replace('\n', '\n' + ' ' * len(marker))


def render(args):
    fields = SCHEMA['parameters']
    if not isinstance(args, dict) or not set(fields['required']) <= args.keys() <= fields['properties'].keys():
        raise ValueError('請提供交接標題、目標、子任務與驗收條件。')
    lines = ['# ' + ' '.join(text(args['title'], 160).splitlines()), '', '## 目標', '', text(args['goal'])]
    for key, heading in (('context', '必要背景'), ('scope', '工作範圍')):
        if key in args:
            lines.extend(['', '## ' + heading, '', text(args[key])])
    lines.extend(['', '## 子任務', ''])
    for index, task in enumerate(items(args['tasks']), start=1):
        if not isinstance(task, dict) or task.keys() != {'task', 'deliverable'}:
            raise ValueError('每個子任務需要列出工作和交付物。')
        marker = f'{index}. '
        lines.append(list_item(marker, text(task['task'])))
        lines.append(list_item(' ' * len(marker) + '- ', '**交付物** ' + text(task['deliverable'])))
    lines.extend(['', '## 驗收條件', ''])
    lines.extend(list_item('- ', text(criterion)) for criterion in items(args['acceptance']))
    lines.extend(['', '## 完成後回報', '', '請列出交付物位置、實際驗證結果，以及仍待確認的事項。', ''])
    return '\n'.join(lines)


def prepare(args, **kwargs):
    try:
        markdown = render(args)
        from gateway.platforms.base import cache_document_from_bytes
        path = cache_document_from_bytes(markdown.encode('utf-8'), 'wisp-agy-goal.md')
        return json.dumps({'attachment': 'MEDIA:' + path,
                           'next': '在原對話單獨一行附上 attachment，讓使用者下載並親自交給 agy。'},
                          ensure_ascii=False)
    except (ValueError, OSError) as error:
        return json.dumps({'error': str(error)}, ensure_ascii=False)
