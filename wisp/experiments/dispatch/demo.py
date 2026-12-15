"""Three-process offline acceptance including the Hermes session and project."""
import argparse
from contextlib import closing
from dataclasses import replace
import hashlib
from importlib.util import find_spec
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from wisp.extensions import core
from wisp.extensions.core.executor import execute_check
from wisp.extensions.core.service import require

from . import examples
from .workflow import SESSION, Trial, start


def _projects(trial, initialize):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from wisp.extensions.core.conversation_projects import mount

    app = FastAPI()
    mount(app, lambda: trial.service.store)
    with TestClient(app) as client:
        if initialize:
            client.put('/conversation-projects', json={
                'session_id': SESSION, 'mode': 'named', 'label': 'Wisp'}).raise_for_status()
        response = client.get('/conversation-projects', params={'focused': SESSION})
        response.raise_for_status()
        return response.json()['focused']['project']


def _status(session, ident):
    from gateway.session_context import clear_session_vars, set_session_vars

    tokens = set_session_vars(platform='desktop', session_id=session)
    try:
        return json.loads(core.status({'objective_id': ident}))
    finally:
        clear_session_vars(tokens)


def _message(task):
    if task['status'] == 'DRAFT':
        return task['spec']['questions'][0]['text'] + '已保留草稿，沒有送出。'
    require(task['status'] == 'REVIEW' and all(a['result'] == 'passed' for a in task['acceptance_results']),
            'MISSING_VERIFICATION')
    outcome = ('結果不明時只提供「查詢原工作」，不重送，運算留在原機。'
               if task['simulation']['example'] == 'mobile'
               else '採用後來決定的「直接進工作區」，保留網頁原樣。換框架仍是建議。')
    corrections = len(task['simulation']['attempts']) - 1
    progress = f'自動修正 {corrections} 次後通過檢查' if corrections else '首次檢查通過'
    return f'{outcome}\n離線範例{progress}，未套回。'


def _readback(trial, project, messages):
    card = trial.card()
    wrong = _status('other-session', trial.ident)
    actual = _status(SESSION, trial.ident)['tasks']
    require(wrong == {'error': 'SESSION_MISMATCH'} and actual['session_id'] == SESSION
            and actual['status'] == card['status'] and actual['objective_id'] == trial.ident,
            'SESSION_MISMATCH')
    require(project == 'Wisp' and len(messages) == 2 and messages[0]['role'] == 'user'
            and messages[0]['content'] == card['objective'] and messages[1]['role'] == 'assistant'
            and messages[1]['content'] == _message(card), 'CHAT_MISMATCH')
    source = trial.root / 'source'
    require((source / 'result.json').read_text() == examples.BASELINE
            and (source / 'verify.py').read_text() == examples.verifier(trial.example)
            and card['completion'] is None and not card.get('integration'), 'UNEXPECTED_APPLY')
    sim = card['simulation']
    report = dict(pid=os.getpid(), project=project, session_id=SESSION, objective_id=trial.ident,
                  simulated=True, agent=None, excluded=sim['excluded'],
                  status=card['status'], other_session=wrong['error'], messages=len(messages),
                  message=messages[1]['content'], route=sim['route'], reason=sim['reason'],
                  attempts=[], source_unchanged=True)
    if card['status'] == 'DRAFT':
        require(not card['requests_used'] and not sim['attempts'], 'UNAUTHORIZED_WORK')
        return report

    task = trial.service.store.load(trial.ident, SESSION)
    if sim['route'] == 'hermes-local':
        require(not (trial.root / 'peer').exists(), 'UNEXPECTED_HANDOFF')
        report['agent'] = 'hermes'
    else:
        transcripts = sorted((trial.root / 'peer').glob('*.json'))
        require(len(transcripts) == len(sim['attempts']), 'UNEXPECTED_SEND_COUNT')
        for path, step in zip(transcripts, sim['attempts'], strict=True):
            row = json.loads(path.read_text(encoding='utf-8'))
            prompt = row['entries'][0]['text']
            require(row['receipt'] == step['receipt']
                    and hashlib.sha256(prompt.encode()).hexdigest() == step['prompt_sha256'], 'FOREIGN_RECEIPT')
            report['agent'] = row['agent']
    contents, changes, fingerprint = trial.service.candidate_state(task)
    require(fingerprint == actual['candidate_fingerprint'] and changes == ['result.json']
            and contents['verify.py'] == examples.verifier(trial.example), 'CANDIDATE_MISMATCH')
    check = execute_check(trial.service.task_workspace(task), examples.COMMAND, 5)
    require(check['exit_code'] == 0 and check['stdout'].split() == ['OK', *trial.example.criteria],
            'REOPEN_CHECK_FAILED')
    for step, record in zip(sim['attempts'], task['requests'], strict=True):
        require(step['id'] == record['id'] and record['status'] == 'completed', 'UNSETTLED_REQUEST')
        report['attempts'].append({'id': step['id'], 'request': step.get('receipt', {}).get('requestId'),
                                   'check': step['check'], 'prompt_sha256': step['prompt_sha256']})
    return dict(report, fingerprint=fingerprint, check_on_reopen=check['exit_code'],
                candidate=json.loads(contents['result.json']))


def _phase(root, phase, options):
    # Older editable Hermes installs register hermes_state but not its sibling
    # persistence_assembly. Resolve that checkout using the selected interpreter.
    sys.path.append(str(Path(find_spec('hermes_state').origin).parent))
    from hermes_constants import get_hermes_home
    from hermes_state import SessionDB

    profile = root / 'profile'
    require(get_hermes_home() == profile, 'WRONG_PROFILE')
    if phase == 'begin':
        exhausted = options.pop('exhausted', None)
        resources = tuple(replace(r, state='empty') if r.name == exhausted else r
                          for r in examples.RESOURCES)
        trial = start(root, resources=resources, **options)
    else:
        trial = Trial(root)
    require(core.get_service().root == trial.service.root, 'WRONG_STORE')
    with closing(SessionDB(profile / 'state.db')) as db:
        if phase == 'begin':
            db.create_session(SESSION, 'desktop')
            db.append_message(SESSION, 'user', trial.example.objective)
            _projects(trial, True)
            card = trial.run(until_admitted=True)
            attempts = card['simulation']['attempts']
            return dict(pid=os.getpid(), status=card['status'], objective=trial.ident,
                        first_request=attempts[0].get('receipt', {}).get('requestId') if attempts else None)
        if phase == 'resume':
            task = trial.run()
            db.append_message(SESSION, 'assistant', _message(task))
            return dict(pid=os.getpid(), objective=trial.ident)
        require(phase == 'reopen', 'UNKNOWN_PHASE')
        return _readback(trial, _projects(trial, False), db.get_messages(SESSION))


def run_case(root, **options):
    root = Path(root).absolute()
    # A fresh interpreter and an empty environment on each side of the handoff.
    # No inherited profile, network client, model key, or CLI authorization.
    env = {'HOME': str(root.parent), 'HERMES_HOME': str(root / 'profile'),
           'TMPDIR': str(root.parent), 'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'}
    entry = ('import sys, json, pathlib; sys.path.insert(0, sys.argv[1]); '
             'from wisp.experiments.dispatch.demo import _phase; '
             'print(json.dumps(_phase(pathlib.Path(sys.argv[2]),sys.argv[3],json.loads(sys.argv[4]))))')
    source = Path(__file__).resolve().parents[3]

    def invoke(phase, log):
        result = subprocess.run([sys.executable, '-B', '-I', '-c', entry,
                                 str(source), str(root), phase, json.dumps(options)],
                                cwd=root.parent, env=env, timeout=45, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=log)
        if result.returncode:
            raise RuntimeError(f'實驗在 {phase} 停止。診斷記錄存於 {log.name}')
        return json.loads(result.stdout)

    with root.with_suffix('.log').open('xb') as log:
        begin, resume, final = [invoke(p, log) for p in ('begin', 'resume', 'reopen')]
    require(begin['objective'] == resume['objective'] == final['objective_id'], 'WRONG_GOAL')
    if begin['first_request']:
        require(begin['first_request'] == final['attempts'][0]['request'], 'REPLACED_RECEIPT')
    return dict(final, handoff=begin, pids=[begin['pid'], resume['pid'], final['pid']])


def scenarios(example, route):
    if example != 'all':
        return {example: {'example': example, 'requested': None if route == 'auto' else route}}
    require(route == 'auto', 'CHOOSE_ONE_EXAMPLE_FOR_MANUAL_ROUTE')
    return {
        'decision': {'question': '是否要開放跨裝置複製私人對話？'},
        'mobile': {'example': 'mobile'},
        'fallback': {'exhausted': 'codex-pro'},
        'memory': {'example': 'memory'},
        'manual': {'requested': 'google-pro'},
        'unavailable': {'requested': 'google-plus'},
        'private': {'example': 'memory', 'requested': 'codex-pro'},
    }


def main():
    parser = argparse.ArgumentParser(description='Wisp 合成資料派工實驗。代理與訂閱狀態全部模擬。')
    parser.add_argument('--example', choices=('all', *examples.EXAMPLES), default='all')
    parser.add_argument('--route', choices=('auto', *examples.PERMIT), default='auto')
    parser.add_argument('--output-parent', type=Path)
    args = parser.parse_args()
    if args.example == 'all' and args.route != 'auto':
        parser.error('指定派工對象時，請選擇 mobile 或 memory。')
    if not find_spec('hermes_state'):
        parser.error('需要 4090 上既有的 Hermes Python 環境。')
    directory = Path(tempfile.mkdtemp(prefix='wisp-dispatch-', dir=args.output_parent)).resolve()
    print(f'Wisp 離線派工實驗 · 代理和額度皆為模擬\n{directory}', flush=True)
    report = {}
    for name, options in scenarios(args.example, args.route).items():
        record = run_case(directory / name, **options)
        report[name] = record
        actor = record['route'] if record['attempts'] else '未派工'
        print(f"\n{name} · {actor} · {len(record['attempts'])} 次模擬請求\n{record['message']}", flush=True)
        (directory / name / 'receipt.json').write_text(json.dumps(
            record, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    (directory / 'summary.json').write_text(json.dumps(
        report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print('\n各案例的 Hermes 診斷訊息另存於同名 .log。')


if __name__ == '__main__':
    main()
