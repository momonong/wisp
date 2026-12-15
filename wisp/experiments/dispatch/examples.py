"""Fixed examples, fully synthetic. No input from the user's profiles."""
from dataclasses import dataclass

from .routing import Resource


@dataclass(frozen=True)
class Example:
    kind: str
    local_only: bool
    objective: str
    context: str
    criteria: dict
    expected: dict


EXAMPLES = {
    'mobile': Example(
        'implement', False, '手機重開工作區時，安全接續原機的工作。',
        '新進度來自原工作。已完成的工作可能還帶著舊錯誤。',
        {'unknown': '結果不明時只顯示「查詢原工作」，不可重新送出。',
         'running': '進行中只顯示進度，運算留在原機。',
         'done': '已完成只顯示成果，不留舊錯誤。'},
        {'unknown': {'label': '查詢原工作', 'action': 'lookup', 'compute': 'origin'},
         'running': {'label': '進行中', 'action': 'progress', 'compute': 'origin'},
         'done': {'label': '查看成果', 'action': 'open', 'compute': 'origin'}}),
    'memory': Example(
        'organize', True, '整理一段專案對話，保留改口和決定的依據。',
        'U1 使用者決定先開啟動頁。A1 助理建議換框架。U2 使用者改口，直接進工作區。'
        'U3 使用者說網頁維持原狀。',
        {'entry': '標出目前的進入方式、依據與被取代的決定。',
         'framework': '換框架只列為助理建議。',
         'web': '保留網頁原樣的限制及來源。'},
        {'entry': {'value': '直接進工作區', 'source': 'U2', 'supersedes': 'U1'},
         'framework': {'status': '建議', 'source': 'A1'},
         'web': {'value': '維持原狀', 'source': 'U3'}}),
}

RESOURCES = (
    Resource('hermes-local', 'ready'), Resource('codex-pro', 'ready'),
    Resource('google-pro', 'ready'), Resource('google-plus', 'inactive'),
)
PERMIT = tuple(r.name for r in RESOURCES)
COMMAND = ['python3', '-I', '-B', 'verify.py']
BASELINE = '{}\n'


def verifier(example):
    # The only executable in the candidate is a fixed, read-only test. Agent
    # output is JSON data. A nonzero infrastructure failure is not feedback.
    return f"""import json, pathlib
expected = {example.expected!r}
actual = json.loads(pathlib.Path('result.json').read_text(encoding='utf-8'))
if not isinstance(actual, dict) or set(actual) != set(expected):
    print('FAIL shape')
    raise SystemExit(1)
errors = [k for k in expected if actual[k] != expected[k]]
if errors:
    print('FAIL', *errors)
    raise SystemExit(1)
print('OK', *expected)
"""


def brief(example, question, limit):
    acceptance = [{'steps': k, 'expected': v, 'command_id': 'verify'} for k, v in example.criteria.items()]
    return {
        'mode': 'focused_goal', 'objective': example.objective,
        'provider': 'hermes-openai-codex', 'model': 'offline-fixture',
        'read_paths': ['verify.py', 'result.json'], 'allowed_paths': ['result.json'],
        'allowed_commands': [{'id': 'verify', 'argv': COMMAND}],
        'limits': {'max_requests': limit, 'max_seconds': 300},
        'spec': {
            'fields': {'boundary': '只操作合成資料，不套回、不發布。', 'scope': '只修改 result.json',
                       'approach': '檢查候選資料，只在原任務內修正。'},
            'questions': [{'text': question, 'blocking': True}] if question else [],
            'acceptance': acceptance,
        },
    }
