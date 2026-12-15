"""Local Wisp Goal workflow. Only for disposable synthetic projects."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import time
import uuid

from wisp.extensions.core import handoff
from wisp.extensions.core.executor import execute_check
from wisp.extensions.core.service import Service, require
from wisp.extensions.core.workspace import fingerprint

from . import agents, examples, orca, routing


SESSION = 'offline-dispatch'
STATE = Path('profile/plugin-data/wisp-core')
ACTOR = 'delegated-operator'
SOURCE = {'kind': ACTOR, 'session_id': SESSION, 'authorizing_thread_id': SESSION,
          'authorization_reference': 'Explicit local offline experiment with synthetic content only.'}


def start(root, *, example='mobile', requested=None, resources=examples.RESOURCES,
          permit=examples.PERMIT, question=None, limit=2):
    data = examples.EXAMPLES[example]
    choice = routing.choose(data.kind, resources, permit, requested=requested, local_only=data.local_only)
    if question:
        choice = routing.Choice(None, 'decision', ())
    elif not choice.route:
        question = {
            'inactive': '這個模擬帳號在本機未登入，沒有改用其他帳號。',
            'local-only': '這份資料只允許留在原機，無法交給指定的雲端服務。',
            'not-approved': '這次沒有核准使用指定的服務。',
        }.get(choice.reason, '沒有符合這次授權及資料範圍的可用資源。')
    root = Path(root).absolute()
    root.mkdir(mode=0o700)
    project = root / 'source'
    project.mkdir()
    (project / 'result.json').write_text(examples.BASELINE, encoding='utf-8')
    (project / 'verify.py').write_text(examples.verifier(data), encoding='utf-8')
    service = Service(root / STATE)
    task = service.propose(SESSION, project, examples.brief(data, question, limit),
                           source=SOURCE, alignment=True)

    def bind(t):
        t['route'] = {'executor': 'simulation', 'reason': '離線派工原型，沒有連接真實服務。'}
        t['simulation'] = dict(example=example, route=choice.route, reason=choice.reason,
                               excluded=choice.excluded, phase='draft', attempts=[])

    service.store.update(task['objective_id'], bind, version=1, event='simulation-planned')
    trial = Trial(root)
    if not question:
        trial.service.lock_goal(SESSION, trial.ident, 1, actor=ACTOR)
    return trial


def _unique_keys(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), 'OUTPUT_FORMAT')
    return result


def _non_json_constant(_value):
    raise ValueError('OUTPUT_FORMAT')


class Trial:
    def __init__(self, root):
        self.root = Path(root).absolute()
        state = self.root / STATE
        require((state / 'tasks.sqlite3').is_file(), 'MISSING_EXPERIMENT')
        self.service = Service(state, launch=self._ready)
        [task] = self.service.store.list(SESSION)
        require(task['source'] == SOURCE and task['repo'] == str(self.root / 'source')
                and task['route']['executor'] == 'simulation', 'NOT_AN_EXPERIMENT')
        self.ident = task['objective_id']
        self.example = examples.EXAMPLES[task['simulation']['example']]

    def _ready(self, task):
        def lock(t):
            t['simulation'].update(phase='ready', scope=self._scope(task))
        self.service.store.update(self.ident, lock, session=SESSION, version=1, event='simulation-ready')

    def _scope(self, task):
        # Detect drift across restarts, including a changed fixture. This is a
        # consistency check inside the private lab, not a signature.
        keys = ('session_id', 'objective_id', 'approval_version', 'source', 'approval_actor',
                'objective', 'locked_spec', 'allowed_paths', 'read_paths', 'allowed_commands',
                'limits', 'provider', 'model', 'repo')
        return fingerprint({'task': {k: task[k] for k in keys},
                            'example': task['simulation']['example'], 'context': self.example.context,
                            'local_only': self.example.local_only, 'route': task['simulation']['route']})

    def card(self):
        return self.service.snapshot(SESSION, self.ident)

    def _update(self, phase, *, new=None, **fields):
        def change(t):
            sim = t['simulation']
            sim['phase'] = phase
            if new:
                sim['attempts'].append(new)
            if fields:
                sim['attempts'][-1].update(fields)
        return self.service.store.update(self.ident, change, version=1, session=SESSION,
                                         event='simulation-' + phase)

    def _target(self, task):
        route = task['simulation']['route']
        agent = {'codex-pro': 'codex', 'google-pro': 'antigravity', 'google-plus': 'antigravity',
                 'hermes-local': 'hermes'}[route]
        return orca.Target('4090', 'orca_session_id:' + self.ident, agent)

    def _prompt(self, task, attempt):
        # No task dump, history, profiles, or baseline files in the handoff.
        spec = task['locked_spec']
        context = self.example.context + '\n本輪識別 ' + attempt['id']
        if attempt['feedback']:
            context += '\n檢查失敗項目 ' + ' '.join(attempt['feedback']) + '。請只修正失敗項目。'
        return handoff.render({
            'title': 'Wisp 離線驗收', 'goal': task['objective'], 'scope': spec['fields']['boundary'],
            'context': context, 'tasks': [
                {'task': spec['fields']['scope'], 'deliverable': '回覆 JSON 物件，僅含 path 和 content 物件。'}],
            'acceptance': [a['steps'] + ' — ' + a['expected'] for a in spec['acceptance']],
        })

    def _prepare(self, task):
        attempts = task['simulation']['attempts']
        issues = attempts[-1]['check']['issues'] if attempts else []
        _, changes, fingerprint = self.service.candidate_state(task)
        prior = attempts[-1]['check']['fingerprint'] if attempts else None
        require(fingerprint == prior if attempts else not changes, 'CANDIDATE_CHANGED')
        attempt = {'id': uuid.uuid4().hex, 'feedback': issues, 'before': fingerprint}
        attempt['prompt_sha256'] = hashlib.sha256(self._prompt(task, attempt).encode()).hexdigest()
        self._update('prepared', new=attempt)

    def _send(self, task, peer):
        step = task['simulation']['attempts'][-1]
        prompt = self._prompt(task, step)
        require(hashlib.sha256(prompt.encode()).hexdigest() == step['prompt_sha256'], 'SCOPE_CHANGED')
        previous = next((r for r in task['requests'] if r['id'] == step['id']), None)
        if previous is None:
            self.service.reserve_request(self.ident, 1, step['id'])
        elif previous['status'] != 'reserved':
            # Crash after committing, before persisting admission. Never infer
            # from absence of a local receipt that it is safe to send again.
            raise orca.Uncertain('admission-lost')
        self.service.commit_request(self.ident, 1, step['id'])
        target = self._target(task)
        if target.agent == 'hermes':
            self._update('answered', reply=agents.reply(prompt))
            return
        receipt = orca.admit(peer.send(target, prompt), target)
        for before in task['simulation']['attempts'][:-1]:
            prior = before['receipt']
            if (prior['requestId'] == receipt['requestId']
                    or prior['chat']['operationId'] == receipt['chat']['operationId']
                    or any(prior['chat'][k] != receipt['chat'][k] for k in ('sessionId', 'epoch', 'fence'))):
                raise orca.Uncertain('changed-conversation')
        self._update('waiting', receipt=receipt)

    def _receive(self, task, peer):
        step = task['simulation']['attempts'][-1]
        target = self._target(task)
        ident = step['receipt']['requestId']
        try:
            result = peer.wait(target, ident)
            verdict = orca.verdict(result, target, ident)
            if verdict == 'failed':
                raise orca.Refused('turn-failed')
            if verdict in ('pending', 'decision'):
                if verdict == 'decision':
                    self._update('decision', blocked_on=result['blockedOn'])
                return False
            text = orca.answer(peer.read(target), target, self._prompt(task, step))
        except TimeoutError:
            # We already own a durable receipt. A later run can poll this ID.
            return False
        self._update('answered', reply=text)
        return True

    def _write(self, task):
        step = task['simulation']['attempts'][-1]
        if task['requests'][-1]['status'] == 'inflight':
            self.service.finish_request(self.ident, 1, step['id'], 'completed')
        item = json.loads(step['reply'], object_pairs_hook=_unique_keys, parse_constant=_non_json_constant)
        require(isinstance(item, dict) and set(item) == {'path', 'content'}
                and item['path'] == 'result.json' and isinstance(item['content'], dict), 'OUTPUT_FORMAT')
        text = json.dumps(item['content'], ensure_ascii=False, indent=2) + '\n'
        contents, _, current = self.service.candidate_state(task)
        if current == step['before']:
            self.service.tool(self.ident, 1, {'action': 'edit', 'path': item['path'], 'content': text})
        # A crash between the edit and its journal entry may leave our exact
        # candidate already in place. Never overwrite someone else's edit.
        contents, _, current = self.service.candidate_state(task)
        require(contents['result.json'] == text, 'CANDIDATE_CHANGED')
        self._update('verifying', written=current)

    def _verify(self, task):
        service = self.service
        attempts = task['simulation']['attempts']
        contents, _, fingerprint = service.candidate_state(task)
        require(fingerprint == attempts[-1]['written'], 'CANDIDATE_CHANGED')
        require(contents['verify.py'] == examples.verifier(self.example), 'CHECK_CHANGED')
        if len(task['permissions']) == len(attempts) - 1:
            request = service.request_check(self.ident, 1, 'verify')
        elif len(task['permissions']) == len(attempts):
            request = task['permissions'][-1]
        else:
            return False
        if (request['argv'] != examples.COMMAND or request['command_id'] != 'verify'
                or request['version'] != 1):
            return False
        if request['decision'] == 'pending':
            service.decide_check(SESSION, self.ident, 1, request['id'], True, actor=ACTOR)
        elif request['decision'] != 'allowed' or request['decision_actor'] != ACTOR:
            return False
        if task['checks']:
            [result] = task['checks']
            require(result['fingerprint'] == fingerprint and result['id'] == 'verify'
                    and result['version'] == 1, 'CANDIDATE_CHANGED')
        else:
            result = execute_check(service.task_workspace(task), examples.COMMAND, 5)
            service.record_check(self.ident, 1, 'verify', result, tested_fingerprint=fingerprint)
        messages = result['stdout'].split()
        passed = result['exit_code'] == 0 and messages == ['OK', *self.example.criteria]
        issues = [] if passed else messages[1:]
        require(passed or (result['exit_code'] == 1 and messages[:1] == ['FAIL'] and issues
                and set(issues) <= set(self.example.criteria) | {'shape'}), 'CHECK_INFRASTRUCTURE')
        check = dict(exit_code=result['exit_code'], issues=issues, fingerprint=fingerprint)
        if passed:
            self._update('verified', check=check)
        elif task['requests_used'] >= task['limits']['max_requests']:
            self._update('exhausted', check=check)
        else:
            self._update('repair', check=check)
        return True

    def _finish(self, task, success, code=None):
        if success:
            _, _, current = self.service.candidate_state(task)
            require(current == task['simulation']['attempts'][-1]['check']['fingerprint']
                    and len(task['checks']) == 1 and task['checks'][0]['fingerprint'] == current
                    and task['checks'][0]['exit_code'] == 0, 'CANDIDATE_CHANGED')
        attempts = task['simulation']['attempts']
        native = None
        if attempts:
            native = attempts[0].get('receipt', {}).get('orcaSessionId')
            if not native and task['simulation']['route'] == 'hermes-local':
                native = 'local:' + self.ident
        self.service.settle(self.ident, 1, native_session=native, success=success, code=code,
                            text='離線候選通過，尚未套回。' if success else '離線實驗已停止。')

    def run(self, *, until_admitted=False):
        # One driver across concurrent wakeups. The process releases this lock
        # on exit; SQLite still owns all durable workflow state.
        fd = os.open(self.root, os.O_DIRECTORY | os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            return self._drive(until_admitted)
        finally:
            os.close(fd)

    def _stop(self, code, *, unknown=False):
        task = self.service.store.load(self.ident, SESSION)
        if task['requests'] and task['requests'][-1]['status'] == 'inflight':
            self.service.finish_request(self.ident, 1, task['requests'][-1]['id'],
                                        'unknown' if unknown else 'failed')
        self._update('uncertain' if unknown else 'stopped')
        self._finish(task, False, code)
        return self.card()

    def _drive(self, until_admitted):
        peer = agents.Chat(self.root / 'peer')
        while True:
            task = self.service.store.load(self.ident, SESSION)
            if task['status'] == 'RUNNING' and time.time() >= task['deadline']:
                task = self.service.expire_if_running(self.ident, 1)
            if task['status'] == 'CANCEL_REQUESTED':
                self.service.terminated(self.ident, 1, confirmed=True)
                return self.card()
            phase = task['simulation']['phase']
            checking = phase == 'verifying' and task['status'] == 'WAITING_APPROVAL'
            if (task['status'] != 'RUNNING' and not checking) or phase == 'decision':
                return self.card()
            try:
                if self._scope(task) != task['simulation']['scope']:
                    pending = any(r['status'] == 'inflight' for r in task['requests'])
                    return self._stop('SCOPE_CHANGED', unknown=pending)
                target = self._target(task)
                if target.agent != 'hermes' and peer.host != target.host:
                    return self._stop('HOST_MISMATCH', unknown=phase == 'waiting')
                if phase in ('ready', 'repair'):
                    self._prepare(task)
                elif phase == 'prepared':
                    self._send(task, peer)
                elif phase == 'waiting':
                    if until_admitted or not self._receive(task, peer):
                        return self.card()
                elif phase == 'answered':
                    self._write(task)
                elif phase == 'verifying':
                    if not self._verify(task):
                        return self.card()
                else:
                    require(phase in ('verified', 'exhausted'), 'UNKNOWN_PHASE')
                    self._finish(task, phase == 'verified', 'REQUEST_LIMIT')
            except orca.Refused:
                return self._stop('TURN_REFUSED')
            except (orca.Uncertain, TimeoutError):
                return self._stop('UNPROVEN_RECEIPT', unknown=True)
            except (json.JSONDecodeError, RecursionError):
                return self._stop('OUTPUT_FORMAT', unknown=phase in ('prepared', 'waiting'))
            except ValueError as error:
                if str(error) in ('OUTPUT_FORMAT', 'CHECK_INFRASTRUCTURE', 'CANDIDATE_CHANGED', 'SCOPE_CHANGED'):
                    return self._stop(str(error))
                raise
