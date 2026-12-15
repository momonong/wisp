"""Offline peers. Keep synthetic Orca state separate from Wisp to test recovery."""
import hashlib
import json
import uuid

from . import orca


def reply(prompt):
    # Scripted behavior, deliberately separate from the verifier's expectations.
    if 'U1 使用者' in prompt:
        data = {'entry': {'source': 'U2', 'supersedes': 'U1', 'value': '直接進工作區'},
                'framework': {'source': 'A1', 'status': '建議'},
                'web': {'source': 'U3', 'value': '維持原狀'}}
    else:
        unknown = {'label': '再次送出', 'action': 'resubmit', 'compute': 'phone'}
        if '檢查失敗項目 unknown' in prompt:
            unknown = {'label': '查詢原工作', 'action': 'lookup', 'compute': 'origin'}
        data = {'unknown': unknown,
                'running': {'label': '進行中', 'action': 'progress', 'compute': 'origin'},
                'done': {'label': '查看成果', 'action': 'open', 'compute': 'origin'}}
    return json.dumps({'path': 'result.json', 'content': data}, ensure_ascii=False)


class Chat:
    """Models the decoded result of agent send/wait/read on one fixed host."""
    host = '4090'

    def __init__(self, directory):
        self.directory = directory

    def _history(self):
        return [json.loads(p.read_text(encoding='utf-8')) for p in sorted(self.directory.glob('*.json'))]

    def send(self, target, prompt):
        self.directory.mkdir(mode=0o700, exist_ok=True)
        index = len(self._history()) + 1
        receipt = {
            'v': 1, 'kind': 'chat', 'orcaSessionId': target.session,
            'requestId': uuid.uuid4().hex, 'delivery': 'admitted_submitted',
            'chat': {'sessionId': 'native-' + target.session, 'epoch': 'offline', 'fence': 0,
                     'operationId': uuid.uuid4().hex, 'fingerprint': hashlib.sha256(prompt.encode()).hexdigest()},
        }
        record = {'receipt': receipt, 'agent': target.agent, 'entries': [
            {'kind': 'message', 'role': 'user', 'text': prompt},
            {'kind': 'message', 'role': 'assistant', 'text': reply(prompt)}]}
        with (self.directory / f'{index:03}.json').open('x', encoding='utf-8') as out:
            json.dump(record, out, ensure_ascii=False)
        return {'status': 'accepted', 'receipt': receipt}

    def wait(self, target, request_id):
        turn = {'requestId': request_id, 'orcaSessionId': target.session}
        for row in self._history():
            r = row['receipt']
            if r['requestId'] == request_id and r['orcaSessionId'] == target.session:
                return dict(turn, status='done', turn='own', outcome='success')
        return dict(turn, status='unproven', reason='missing')

    def read(self, target):
        rows = self._history()
        if not rows:
            raise orca.Uncertain('missing-history')
        last = rows[-1]
        return {'orcaSessionId': last['receipt']['orcaSessionId'], 'agent': last['agent'],
                'kind': 'chat', 'source': 'chat', 'state': 'done', 'limited': False,
                'entries': [entry for row in rows for entry in row['entries']]}
