"""One versioned approval for source-scoped subscription work on a Wisp card."""
import hmac
import time
import tempfile
from pathlib import Path
import uuid

from . import agy_dispatch, agy_worker, goal_cycle, model_ledger, subscription_quota
from . import subscriptions, team_plan, team_progress, team_tools, workspace as ws
from .service import require


def _scope(task):
    return ws.fingerprint({key: task.get(key) for key in (
        'session_id', 'objective_id', 'approval_version', 'repo', 'mode', 'objective', 'spec',
        'allowed_paths', 'read_paths', 'allowed_commands', 'limits', 'provider', 'model',
        'reasoning_effort', 'baseline', 'baseline_modes', 'source', 'workspace_selection', 'project_plan')})


def eligible(task):
    return bool((task.get('mode'), task.get('status')) in (('quick_fix', 'PROPOSED'), ('focused_goal', 'DRAFT'))
                and task.get('repo') and task.get('workspace_mode') in (None, 'repo') and not task.get('case_only')
                and not (task.get('workspace_selection') or {}).get('references')
                and task.get('allowed_paths') and task.get('allowed_commands') and not task.get('requests_used')
                and task.get('provider') == model_ledger.SUBSCRIPTION
                and task.get('model') == subscriptions.MODELS['codex'] and task.get('reasoning_effort') == 'high')


def _groups(task):
    if task.get('project_plan'):
        return goal_cycle.initial(task)
    return team_plan.split(task['allowed_paths'])


def _parts(task, version, actor):
    require(task['approval_version'] == version and version > 0, 'VERSION_CONFLICT')
    require(eligible(task), 'TEAM_CARD_REQUIRED')
    source = task['source']
    require(source['session_id'] == task['session_id'] and source['kind'] in ('hermes-conversation', 'delegated-operator')
            and (actor == 'human' or (actor == source['kind'] == 'delegated-operator'
                 and source.get('authorization_reference') and source.get('authorizing_thread_id'))),
            'TEAM_OPERATOR_REQUIRED')
    team_tools.context(task, task['baseline'])
    parts = _groups(task)
    require(len(parts) <= task['limits']['max_requests'], 'TEAM_REQUEST_LIMIT')
    return parts


def _read(services, salt):
    readings = {key: subscriptions._probe(key, salt) for key in services}
    return ({key: item[0] for key, item in readings.items()},
            {key: item[1] for key, item in readings.items() if item[1]})


def _binding(salt, key, principal):
    return ws.fingerprint([salt, key, principal])


def _proof(scope, actor, token, bindings):
    value = ws.fingerprint([scope, actor, token, bindings])
    return hmac.digest(subscriptions._PREVIEW_KEY, value.encode(), 'sha256').hex()


def _placements(parts, limits, *, now, requested):
    """Preview up to eight steps without widening the single-batch router."""
    result = []
    for start in range(0, len(parts), 4):
        result.extend(team_plan.assign(parts[start:start + 4], limits, now=now,
                                       requested=requested, completed=[p['service'] for p in result]))
    return result


def preview(service, session, ident, version, *, requested=None, actor='human'):
    task = service.store.load(ident, session)
    parts = _parts(task, version, actor)
    require(requested in (*subscriptions.SERVICES, None), 'TEAM_PROVIDER')
    salt = uuid.uuid4().hex
    providers = [requested] if requested else list(subscriptions.SERVICES)
    limits, identities = _read(providers, salt)
    now = int(time.time())
    available = {k: v for k, v in limits.items() if k in identities and v['state'] == 'ready'}
    try:
        plan = _placements(parts, available, now=now, requested=requested)
    except ValueError:
        return {'limits': limits, 'plan': [], 'confirmation': None}
    bindings = {k: _binding(salt, k, identities[k]) for k in available}
    token = dict(salt=salt, issued=now, requested=requested, services=list(bindings))
    confirmation = {**token, 'proof': _proof(_scope(task), actor, token, bindings)}
    return {'limits': limits, 'plan': plan, 'models': {k: subscriptions.MODELS[k] for k in bindings},
            'confirmation': confirmation}


def approve(service, session, ident, version, confirmation, *, actor='human', until=None):
    task = service.store.load(ident, session)
    parts = _parts(task, version, actor)
    require(type(confirmation) is dict and confirmation.keys() == {
        'requested', 'salt', 'services', 'issued', 'proof'}, 'TEAM_PREVIEW_REQUIRED')
    token = dict(confirmation)
    proof = token.pop('proof')
    permitted, requested = token['services'], token['requested']
    require(agy_dispatch._hex(token['salt'], 32) and agy_dispatch._hex(proof, 64)
            and type(token['issued']) is int and 0 <= time.time()-token['issued'] <= 120
            and type(permitted) is list and 1 <= len(permitted) <= 2
            and all(s in subscriptions.SERVICES for s in permitted)
            and len(set(permitted)) == len(permitted)
            and (requested is None or permitted == [requested]), 'TEAM_PREVIEW_REQUIRED')
    limits, identities = _read(permitted, token['salt'])
    bindings = {k: _binding(token['salt'], k, value) for k, value in identities.items()}
    scope = _scope(task)
    require(hmac.compare_digest(_proof(scope, actor, token, bindings), proof), 'TEAM_PREVIEW_CHANGED')
    _placements(parts, limits, now=int(time.time()), requested=requested)

    def authorize(current):
        require(_scope(current) == scope and 0 <= time.time()-token['issued'] <= 120, 'TEAM_PREVIEW_CHANGED')
        current['_team_auth'] = {'bindings': bindings, 'salt': token['salt'], 'scope': scope}
        if until is not None:
            require(actor == 'delegated-operator' and type(until) in (int, float)
                    and time.time() < until <= time.time() + 3600, 'TEAM_AUTH_EXPIRED')
            current['_team_auth']['until'] = until
        current['team'] = dict(version=version, requested=requested, services=permitted,
                               parts=parts, state='started', operator=actor)
        current['route'] = {'executor': 'subscriptions', 'reason': '依剩餘額度分工，合併後由 Wisp 在隔離環境重驗。'}

    return service._approve(session, ident, version, actor, lock=task['status'] == 'DRAFT', authorize=authorize)


def _dispatch(task, job, key, principal, prompt, store, transport):
    if key == 'codex':
        answer, usage = subscriptions._codex_text(prompt, transport)
        return answer, usage
    packet = dict(job=job, slot='development', model=subscriptions.MODELS[key],
                  account=principal, salt=task['_team_auth']['salt'], prompt=prompt)
    digest = agy_dispatch._digest(packet)
    args = dict(slot='development', digest=digest, state_dir=store.root/'agy-jobs',
                resume_job=task.get('_resume_job'))
    try:
        result = agy_worker.run_job(packet, deadline=min(task['deadline'], task['_team_auth'].get('until', task['deadline'])), **args)
    except agy_worker.WorkerError as error:
        if str(error) != 'unknown' or error.phase != 'saving':
            raise
        result = agy_worker.recover_job(packet, **args)
    require(result.get('status') == 'completed' and result.get('digest') == digest
            and all(result.get(k) == packet[k] for k in ('account', 'job', 'slot', 'model')),
            'TEAM_RECEIPT_MISMATCH')
    return result['response'], model_ledger.token_usage(result.get('usage')) or {}


def _available(task):
    team, auth = task['team'], task['_team_auth']
    limits, identities = _read(team['services'], auth['salt'])
    usable = {k: limits[k] for k, principal in identities.items()
              if _binding(auth['salt'], k, principal) == auth['bindings'].get(k)}
    return usable, identities


def _pick(task, role, index, preferred=None):
    limits, identities = _available(task)
    team = task['team']
    now = int(time.time())
    try:
        if role == 'work':
            parts = team['parts']
            # Every send rechecks live quotas. Only consider this dependency wave.
            stop = next((batch[-1] + 1 for batch in team.get('batches', []) if index in batch), len(parts))
            pending = [dict(work=p['work'], paths=p['paths']) for p in parts[index:stop]]
            done = [p['service'] for p in parts[:index] if p.get('state') == 'received']
            require(len(done) == index, 'TEAM_SCOPE_CHANGED')
            selected = team_plan.assign(pending, limits, now=now, requested=team['requested'],
                                        completed=done)[0]['service']
        else:
            selected = subscription_quota.choose(
                'test' if preferred == 'gemini' else 'implementation', limits,
                permitted=team['services'], now=now, requested=team['requested'])
    except ValueError:
        raise ValueError('TEAM_NO_QUOTA') from None
    return selected, identities[selected], limits


def _send(service, task, role, index, prompt, transport, *, preferred=None, prior=None):
    ident, version = task['objective_id'], task['approval_version']
    require(len(prompt.encode()) <= 68000, 'TEAM_CONTEXT_LIMIT')
    key, principal, limits = _pick(task, role, index, preferred)
    job = uuid.uuid4().hex
    current = service._active(ident, version)
    require(_scope(current) == task['_team_auth']['scope'], 'TEAM_SCOPE_CHANGED')
    _, changed, digest = service.candidate_state(current)
    if role == 'repair':
        require(digest == task['team']['repairs'][-1]['before'], 'TEAM_CANDIDATE_CHANGED')
    else:
        require(not changed, 'TEAM_CANDIDATE_CHANGED')
    service.reserve_request(ident, version, job)

    def claim(t):
        require(t['status'] == 'RUNNING' and t['team']['state'] == 'running', 'TEAM_CANCELLED')
        if role == 'work':
            row = t['team']['parts'][index]
        elif role == 'plan':
            row = t['team'].setdefault('planner', {})
        else:
            row = t['team']['repairs'][-1]
        require('job' not in row, 'TEAM_ALREADY_SENT')
        row.update(job=job, service=key, model=subscriptions.MODELS[key], state='running',
                   remaining={k: min(w['remaining'] for w in v['windows'])
                              for k, v in limits.items() if v['state'] == 'ready'})
        record = t['requests'][-1]
        require(record['id'] == job, 'TEAM_RESERVATION')
        record.update(service=key, model=row['model'], part=index, phase=role)

    service.store.update(ident, claim, version=version, event='team-assigned')
    service.commit_request(ident, version, job)
    try:
        dispatch_task = task
        if key == 'gemini' and prior and prior.get('service') == key:
            dispatch_task = {**task, '_resume_job':prior['job']}
        answer, usage = _dispatch(dispatch_task, job, key, principal, prompt, service.store, transport)
    except Exception as exc:
        service.finish_request(ident, version, job, 'unknown')
        if isinstance(exc, agy_worker.WorkerError) and exc.phase in {
                'invocation', 'cli_diagnostic', 'result', 'identity', 'saving', 'reconciliation'}:
            service.store.update(ident, lambda t: t['team'].update(receipt_issue=exc.phase),
                                 version=version, event='team-receipt-issue')
        raise ValueError('TEAM_UNCONFIRMED') from None
    service.finish_request(ident, version, job, 'completed', usage=usage)
    service._active(ident, version)
    return answer, job


def _plan(service, task, transport):
    ident, version = task['objective_id'], task['approval_version']
    prior = None
    while True:
        prompt = goal_cycle.plan_prompt(task, prior['reason'] if prior else None)
        answer, job = _send(service, task, 'plan', None, prompt, transport, prior=prior,
                            preferred=prior['service'] if prior else None)
        try:
            steps = goal_cycle.parse_plan(task, answer)
            break
        except goal_cycle.PlanError as error:
            reason = error.reason

        def rejected(t):
            team = t['team']
            row = team['planner']
            require(t['status'] == 'RUNNING' and row['job'] == job, 'TEAM_CANCELLED')
            request = t['requests'][-1]
            require(request['id'] == job and request['status'] == 'completed', 'TEAM_UNCONFIRMED')
            row.update(state='invalid', reason=reason)
            team['plan_error'] = reason
            # Preserve a request for each originally approved step, including the test.
            remaining = t['limits']['max_requests'] - t['requests_used']
            if (not prior and reason not in ('outside_scope', 'unsafe', 'dependency')
                    and remaining > len(team['parts']) and _room(t)):
                team['plan_errors'] = [team.pop('planner')]

        task = service.store.update(ident, rejected, version=version, event='team-plan-rejected')
        if 'planner' in task['team']:
            raise ValueError('TEAM_PLAN_INVALID')
        prior = task['team']['plan_errors'][0]

    selected = {s['paths'][0] for s in steps if s['work'] == 'implementation'}
    graph = {p: [dep for dep in deps if dep in selected]
             for p, deps in task['project_plan']['dependencies'].items() if p in selected}
    waves = team_plan.batches([dict(work=s['work'], paths=s['paths']) for s in steps], graph)
    parts, batches = [], []
    for wave in waves:
        batches.append(list(range(len(parts), len(parts) + len(wave))))
        parts.extend(steps[i] for i in wave)

    def save(t):
        require(t['status'] == 'RUNNING' and t['team']['planner']['job'] == job, 'TEAM_CANCELLED')
        t['team']['planner']['state'] = 'received'
        t['team'].pop('plan_error', None)
        t['team'].update(parts=parts, batches=batches)
    return service.store.update(ident, save, version=version, event='team-planned')


_RETRY_JSON = 'The preceding answer was invalid JSON. Return one valid JSON object with escaped newlines. '


def _request(service, task, index, files, transport):
    ident, version = task['objective_id'], task['approval_version']
    part = task['team']['parts'][index]
    final = index + 1 == len(task['team']['parts'])
    prompt = team_tools.brief(task, part, files, final)
    commands = [c['id'] for c in task['allowed_commands']] if final else []
    prior = None
    while True:
        answer, job = _send(service, task, 'work', index, prompt, transport, prior=prior,
                            preferred=(prior or {}).get('service'))
        try:
            updated = team_tools.changes(answer, part, files, commands, explain_format=True)
            break
        except ValueError as error:
            if str(error) != 'TEAM_BAD_JSON' or not task.get('project_plan') or prior:
                raise ValueError('TEAM_INVALID_TOOLS') from None
            def invalid(t):
                row = t['team']['parts'][index]
                require(t['status'] == 'RUNNING' and row['job'] == job, 'TEAM_CANCELLED')
                require(_room(t), 'TEAM_INVALID_TOOLS')
                t['team'].setdefault('format_errors', []).append({**row, 'state':'invalid'})
                t['team']['parts'][index] = part.copy()
            task = service.store.update(ident, invalid, version=version, event='team-invalid-json')
            prior = task['team']['format_errors'][-1]
            prompt = _RETRY_JSON + prompt

    def collected(current):
        row = current['team']['parts'][index]
        require(current['status'] == 'RUNNING' and row['job'] == job, 'TEAM_CANCELLED')
        row.update(state='received', checks=commands,
                   patch=ws.fingerprint({p: updated[p] for p in part['paths']}))
        if current.get('project_plan'):
            team_progress.save_part(current, index, updated)
        else:
            # Manual cards have no planner receipt. Keep confirmed work private
            # for inspection if another worker fails, without authorizing reruns.
            current['_team_auth'].setdefault('received_files', {}).update(
                {p: updated[p] for p in part['paths']})
    service.store.update(ident, collected, version=version, event='team-received')
    return updated


def reconcile_work(service, session, ident, version, *, actor):
    """Confirm the last Gemini delivery of a stopped card, without another model request."""
    from . import workspace_context
    error = 'TEAM_UNCONFIRMED'
    task = service.store.load(ident, session)
    service._actor(task, actor)
    team, auth = task['team'], task['_team_auth']
    require(task['approval_version'] == version == team['version']
            and task['source']['session_id'] == task['session_id'] == session
            and task['status'] in ('TERMINATION_UNKNOWN', 'PROCESS_TERMINATED')
            and task.get('process_status') == 'PROCESS_TERMINATED'
            and not task.get('cancel_requested') and not task.get('changes')
            and task.get('project_plan') and team['state'] in ('unknown', 'running')
            and not team.get('repairs') and _scope(task) == auth['scope'], error)
    last = task['requests'][-1]
    index = last['part']
    require(last['service'] == 'gemini' and last['phase'] == 'work'
            and last['version'] == version and type(index) is int and 0 <= index < len(team['parts'])
            and last['status'] in ('inflight', 'unknown', 'completed')
            and all(r['status'] == 'completed' for r in task['requests'][:-1]), error)
    require(agy_dispatch._hex(last['id'], 32), error)
    part = team['parts'][index]
    require(part['service'] == 'gemini' and part['job'] == last['id']
            and part['model'] == last['model'] == subscriptions.MODELS['gemini']
            and part['state'] in ('unknown', 'running'), error)
    baseline = task['baseline']
    files = {**baseline, **auth.get('progress', {}).get('changes', {})}
    final = index == len(team['parts']) - 1
    prompt = team_tools.brief(task, part, files, final)
    prior = next((r for r in team.get('format_errors', []) if r['paths'] == part['paths']), None)
    if prior:
        prompt = _RETRY_JSON + prompt
    path = service.store.root / 'agy-jobs'
    try:
        principal = agy_worker._read_record(path / (last['id'] + '.json'))['account']
        require(_binding(auth['salt'], 'gemini', principal) == auth['bindings']['gemini'], error)
        packet = dict(job=last['id'], slot='development', model=last['model'], account=principal,
                      salt=auth['salt'], prompt=prompt)
        receipt = agy_worker.recover_job(packet, slot='development', digest=agy_dispatch._digest(packet),
                                         state_dir=path, resume_job=prior['job'] if prior and
                                         prior['service'] == 'gemini' else None)
    except (agy_worker.WorkerError, ValueError, OSError, KeyError, TypeError):
        raise ValueError(error) from None
    commands = [c['id'] for c in task['allowed_commands']] if final else []
    updated = team_tools.changes(receipt['response'], part, files, commands)

    def confirm(t):
        require(t == task and workspace_context.read_source(t, list(baseline)) ==
                (baseline, t['baseline_modes']) and service.candidate_state(t)[0] == baseline, error)
        record = t['requests'][-1]
        usage = model_ledger.token_usage(receipt.get('usage'))
        require('usage' not in record or record['usage'] == usage, error)
        record.update(status='completed')
        if usage is not None:
            record.update(usage=usage)
        row = t['team']['parts'][index]
        row.update(state='received', checks=commands, patch=ws.fingerprint({p: updated[p] for p in row['paths']}))
        team_progress.save_part(t, index, updated)
        t.update(status='PROCESS_TERMINATED')
        t['team'].update(state='running', interrupted=True, reconciled=last['id'])
    service.store.update(ident, confirm, session=session, version=version, event='team-receipt-reconciled')


def _targets(task):
    return [p for part in task['team']['parts'] for p in part['paths']]


def _room(task):
    team = task['team']
    used = sum(len(team.get(k, [])) for k in ('plan_errors', 'repairs', 'format_errors'))
    return used < task['project_plan']['max_repairs']



def _combine(service, task, files):
    """Publish only validated, disjoint edits into the private candidate."""
    ident, version = task['objective_id'], task['approval_version']
    current = service._active(ident, version)
    before, changes, _ = service.candidate_state(current)
    require(not changes and before == task['baseline'], 'TEAM_CANDIDATE_CHANGED')
    for path in _targets(task):
        service.tool(ident, version, {'action': 'edit', 'path': path, 'content': files[path]})
    actual, changed, fingerprint = service.candidate_state(current)
    require(actual == files and set(changed) == set(_targets(task)), 'TEAM_CONFLICT')
    return fingerprint


def _prove_regression(service, task, files):
    # Run the new test against the unmodified implementation, before any
    # implementation worker sees it. The approved candidate stays unchanged.
    from .executor import execute_check
    ident, version = task['objective_id'], task['approval_version']
    command = task['allowed_commands'][0]
    test = task['project_plan']['regression']
    require(task['baseline'][test] is None and set(files) == set(task['baseline'])
            and all(files[p] == v for p,v in task['baseline'].items() if p != test), 'TEAM_SCOPE_CHANGED')
    current = service._active(ident, version)
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / 'candidate'
        ws.materialize(path, files, task['baseline_modes'])
        result = execute_check(path, command['argv'], current['deadline']-time.time(),
                               cancelled=lambda: service.store.load(ident)['status'] != 'RUNNING')
    observed = goal_cycle.unittest_count(result)
    baseline = task['team']['baseline_checks'][0]['count']
    stderr = result.get('stderr', '')
    require(result['exit_code'] == 1 and observed > baseline and 'FAIL:' in stderr
            and 'AssertionError' in stderr and 'ERROR:' not in stderr, 'TEAM_REGRESSION_REQUIRED')
    proof = dict(id=command['id'], count=observed, original_count=baseline,
                 exit_code=1, test=ws.fingerprint({test:files[test]}))
    def save(t):
        require(t['status'] == 'RUNNING' and t['team']['parts'][0]['patch'] == proof['test'],
                'TEAM_CANDIDATE_CHANGED')
        t['team']['regression'] = proof
    return service.store.update(ident, save, version=version, event='team-regression-proved')


def _check(service, task, fingerprint, *, final):
    from .executor import execute_check
    ident, version = task['objective_id'], task['approval_version']

    def cancelled():
        latest = service.store.load(ident)
        return (latest['status'] != 'RUNNING' or latest['approval_version'] != version
                or time.time() >= latest['deadline'])

    for command in task['allowed_commands']:
        current = service._active(ident, version)
        require(_scope(current) == task['_team_auth']['scope']
                and service.candidate_state(current)[2] == fingerprint, 'TEAM_SCOPE_CHANGED')
        result = execute_check(service.task_workspace(task), command['argv'],
                               current['deadline']-time.time(), cancelled=cancelled)
        require(not cancelled() and service.candidate_state(current)[2] == fingerprint,
                'TEAM_CANDIDATE_CHANGED')
        if task.get('project_plan') and result['exit_code'] == 0:
            require(goal_cycle.tested(command, result), 'TEAM_TEST_FAILED')
            original = next(item for item in task['team']['baseline_checks'] if item['id'] == command['id'])
            if original.get('count'):
                require(goal_cycle.unittest_count(result) >= original['count'], 'TEAM_TEST_FAILED')
            proof = task['team'].get('regression')
            if proof and command['id'] == proof['id']:
                require(goal_cycle.unittest_count(result) >= proof['count'], 'TEAM_REGRESSION_REQUIRED')
        if final or result['exit_code'] != 0:
            service.record_check(ident, version, command['id'], result, tested_fingerprint=fingerprint)
        if not final:
            def receipt(t):
                t['team']['parts'][-1].setdefault('results', []).append({
                    'id': command['id'], 'exit_code': result['exit_code'], 'fingerprint': fingerprint})
            service.store.update(ident, receipt, version=version, event='team-tool-check')
        if result['exit_code'] != 0:
            return goal_cycle.diagnostic(command, result)
    return None


def _combined_checks(service, task, files, fingerprint, transport):
    ident, version = task['objective_id'], task['approval_version']
    while True:
        failure = _check(service, task, fingerprint, final=False)
        if failure is None:
            failure = _check(service, task, fingerprint, final=True)
        if failure is None:
            return fingerprint
        current = service._active(ident, version)
        require(current.get('project_plan') and _room(current)
                and failure['exit_code'] in (1, 2), 'TEAM_TEST_FAILED')
        team = current['team']
        attempt = len(team.get('repairs', []))
        index = goal_cycle.owner(team['parts'], failure, attempt)
        owner = team['parts'][index]
        prompt = goal_cycle.repair_prompt(current, owner, files, failure)

        def start(t):
            require(t['status'] == 'RUNNING' and service.candidate_state(t)[2] == fingerprint,
                    'TEAM_CANDIDATE_CHANGED')
            t['team'].setdefault('repairs', []).append(dict(
                before=fingerprint, check=failure['id'], exit_code=failure['exit_code'],
                part=index, paths=owner['paths'], state='pending',
                results=t['team']['parts'][-1].pop('results', [])))

        current = service.store.update(ident, start, version=version, event='team-repair')
        answer, job = _send(service, current, 'repair', index, prompt, transport,
                            preferred=owner['service'], prior=owner)
        commands = [c['id'] for c in task['allowed_commands']]
        updated = team_tools.changes(answer, owner, files, commands)
        current = service._active(ident, version)
        require(service.candidate_state(current)[2] == fingerprint and
                _scope(current) == task['_team_auth']['scope'], 'TEAM_CANDIDATE_CHANGED')
        for path in owner['paths']:
            service.tool(ident, version, {'action':'edit', 'path':path, 'content':updated[path]})
        actual, changed, after = service.candidate_state(current)
        require(actual == updated and set(changed) == set(_targets(task)) and after != fingerprint
                and after not in {r['before'] for r in current['team']['repairs']}, 'TEAM_NO_PROGRESS')

        def finish(t):
            row = t['team']['repairs'][-1]
            require(row['job'] == job and t['status'] == 'RUNNING', 'TEAM_CANCELLED')
            row.update(state='received', after=after, checks=commands,
                       patch=ws.fingerprint({p: updated[p] for p in owner['paths']}))
        service.store.update(ident, finish, version=version, event='team-repaired')
        fingerprint, files = after, updated


def _baseline_checks(service, task):
    """Run the frozen criteria before editing. No test output enters public planning metadata."""
    from .executor import execute_check
    ident, version = task['objective_id'], task['approval_version']
    fingerprint = service.candidate_state(task)[2]
    results = []
    for command in task['allowed_commands']:
        current = service._active(ident, version)
        result = execute_check(service.task_workspace(task), command['argv'], current['deadline']-time.time(),
                               cancelled=lambda: service.store.load(ident)['status'] != 'RUNNING')
        require(result['exit_code'] in (0, 1) and goal_cycle.tested(command, result)
                and not goal_cycle.missing_harness(result)
                and service.candidate_state(task)[2] == fingerprint,
                'TEAM_BASELINE_FAILED')
        results.append(dict(id=command['id'], exit_code=result['exit_code'], fingerprint=fingerprint,
                            count=goal_cycle.unittest_count(result) if 'unittest' in command['argv'] else None))
    service.store.update(ident, lambda t: t['team'].update(baseline_checks=results),
                         version=version, event='team-baseline')



def run_team(service, ident, version, *, transport=subscriptions.CodexTransport):
    """One owner, one bounded plan. No re-dispatch of uncertain requests."""
    task = service._active(ident, version)
    project = bool(task.get('project_plan'))
    resuming = project and task['team']['state'] == 'resuming'
    scope = task['_team_auth']['scope']

    def claim(t):
        team = t['team']
        require(team['version'] == version and _scope(t) == scope == t['_team_auth']['scope'],
                'TEAM_SCOPE_CHANGED')
        require(t['status'] == 'RUNNING', 'TEAM_CANCELLED')
        if resuming:
            require(team['state'] == 'resuming', 'TEAM_ALREADY_SENT')
            team_progress.restore(t)
        else:
            require(team['state'] == 'started' and not t['requests_used'], 'TEAM_ALREADY_SENT')
            require(team['parts'] == _groups(t), 'TEAM_SCOPE_CHANGED')
        team['state'] = 'running'

    task = service.store.update(ident, claim, version=version, event='team-running')
    try:
        start = 0
        files = dict(task['baseline'])
        if resuming:
            files, start = team_progress.restore(task)
            require(service.candidate_state(task)[0] == task['baseline'], 'TEAM_CANDIDATE_CHANGED')
            if task['team']['parts'][0]['work'] == 'test' and not task['team'].get('regression'):
                require(start == 1, 'TEAM_REGRESSION_REQUIRED')
                task = _prove_regression(service, task, files)
        elif project:
            _baseline_checks(service, task)
            task = _plan(service, service._active(ident, version), transport)
        for index in range(start, len(task['team']['parts'])):
            current = service._active(ident, version)
            require(_scope(current) == scope, 'TEAM_SCOPE_CHANGED')
            files = _request(service, current, index, files, transport)
            if project:
                task = service._active(ident, version)
                # Continue from the committed receipt, never an in-memory-only edit.
                files, next_index = team_progress.restore(task)
                require(next_index == index + 1, 'TEAM_PROGRESS_INVALID')
                if task['team']['parts'][index]['work'] == 'test':
                    task = _prove_regression(service, task, files)
        fingerprint = _combine(service, task, files)
        fingerprint = _combined_checks(service, task, files, fingerprint, transport)

        def done(t):
            require(t['status'] == 'RUNNING' and time.time() < t['deadline']
                    and service.candidate_state(t)[2] == fingerprint, 'TEAM_CANDIDATE_CHANGED')
            t['team'].update(state='verified', fingerprint=fingerprint)
            t['_team_auth'].pop('progress', None)
            t['_team_auth'].pop('received_files', None)
        service.store.update(ident, done, version=version, event='team-verified')
        service.settle(ident, version, native_session=None, success=True,
                       text='分工結果已合在同一份候選修改，指定測試與合併後重驗都已通過。請檢閱差異。')
    except Exception as exc:
        latest = service.store.load(ident)
        if latest['approval_version'] != version or latest['status'] not in ('RUNNING', 'CANCEL_REQUESTED'):
            return
        code = str(exc) if type(exc) is ValueError else ''
        if code not in ('TEAM_UNCONFIRMED', 'TEAM_TEST_FAILED', 'TEAM_PLAN_INVALID', 'TEAM_BASELINE_FAILED', 'TEAM_REGRESSION_REQUIRED',
                         'TEAM_NO_PROGRESS', 'TEAM_PROGRESS_INVALID', 'TEAM_CANDIDATE_CHANGED',
                         'TEAM_SCOPE_CHANGED', 'TEAM_INVALID_TOOLS', 'TEAM_CONTEXT_LIMIT',
                         'TEAM_PRIVATE_CONTENT', 'TASK_DEADLINE', 'REQUEST_LIMIT', 'TEAM_NO_QUOTA'):
            code = 'TEAM_STOPPED'

        def stop(t):
            unknown = any(r['status'] in ('unknown', 'inflight') for r in t['requests'])
            t['team']['state'] = 'unknown' if unknown else 'stopped'
            for row in [*t['team']['parts'], *t['team'].get('repairs',[]), t['team'].get('planner',{})]:
                if row.get('state') == 'running':
                    row['state'] = t['team']['state']
        service.store.update(ident, stop, version=version, event='team-stopped')
        service.settle(ident, version, native_session=None, success=False, code=code,
                       text='本次分工已停止，沒有套回原始碼。請從原卡核對各份工作及檢查。')
