"""Phase 1 acceptance in an isolated copy of the shipped Calcifer planner.

WISP_OFFLINE_INTEGRATION=1 enables the real Bun/SDK and Linux check sandbox.
WISP_SCOPE_E2E_RECEIPT optionally saves both processes' acceptance evidence.
"""
import ctypes
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import select
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from test_core import CORE, load_core


REPO = CORE.parents[2]
BASE = '2ca3439dd7f19e7666afc3206cc8ee83b24aaa9c'
SESSION = 'wisp-v5-real-project'
PLAN = 'src/task-plan.mjs'
PLAN_TEST = 'test/task-plan.test.mjs'
ROUTER = 'src/model-router.mjs'
ROUTER_TEST = 'test/model-router.test.mjs'
ROUTER_READS = (
    'src/collaboration-cli.mjs',
    'fixtures/collaboration/mock-registry.json',
    'fixtures/collaboration/plan.json',
)
PROJECT_FILES = (PLAN, PLAN_TEST, ROUTER, ROUTER_TEST, *ROUTER_READS, 'src/receipts.mjs')
SYMPTOM = ('A task plan with a dependency on itself is reported as a generic cycle. '
           'Give that self-dependency its own diagnostic so users can find the source.')
FEEDBACK = ('Update the model router so equal-priority eligible profiles prefer OpenCode to Pi '
            'before using the profile ID as the final tie-breaker. '
            'Run the model router tests and allow 5 additional requests.')

# These two behavioral probes run in the real check sandbox and fail against the
# verbatim copy first. The original test files and CLI inputs stay read-only.
PLAN_PROBE = """
import assert from 'node:assert/strict';
import { assertPlanShape } from './src/task-plan.mjs';
const task = { id: 'review', instruction: 'Review', dependsOn: ['review'],
  requiredCapabilities: [], writePaths: [], checkIds: [] };
assert.throws(() => assertPlanShape({ schemaVersion: 1, goal: 'Review', tasks: [task] }),
  {message: 'SELF_DEPENDENCY'});
console.log('self-dependency diagnostic verified');
"""
ROUTER_PROBE = """
import assert from 'node:assert/strict';
import { routeTask } from './src/model-router.mjs';
const task = { id: 'review', instruction: 'Review', dependsOn: [],
  requiredCapabilities: ['analysis'], writePaths: [], checkIds: [] };
const base = { model: 'offline', capabilities: ['analysis'], priority: 10,
  enabled: true, mode: 'mock' };
const pi = { ...base, id: 'a-pi', framework: 'pi' };
const oc = { ...base, id: 'z-opencode', framework: 'opencode' };
const auth = { allowedProfileIds: [pi.id, oc.id], mode: 'mock' };
assert.equal(routeTask(task, [pi, oc], auth).profileId, 'z-opencode');
assert.equal(routeTask(task, [pi, { ...oc, priority: 11 }], auth).profileId, 'a-pi');
console.log('model router framework tie-break verified');
"""


def tree_snapshot(root):
    """Compare directory entries, modification times, modes and file bytes."""
    entries = {}
    for path in (root, *sorted(root.rglob('*'))):
        info = path.lstat()
        digest = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
        entries[path.relative_to(root).as_posix()] = (stat.S_IMODE(info.st_mode), info.st_mtime_ns, digest)
    return entries


def watch_file_changes(*roots):
    """Observe transient writes as well as the final snapshot in this Linux E2E."""
    libc = ctypes.CDLL(None, use_errno=True)
    fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
    if fd < 0:
        raise OSError(ctypes.get_errno(), 'inotify_init1')
    # MODIFY, ATTRIB, CLOSE_WRITE, MOVED_FROM/TO, CREATE, DELETE, DELETE_SELF, MOVE_SELF.
    events = 0x002 | 0x004 | 0x008 | 0x040 | 0x080 | 0x100 | 0x200 | 0x400 | 0x800
    try:
        for root in roots:
            for directory in (root, *(p for p in root.rglob('*') if p.is_dir())):
                if libc.inotify_add_watch(fd, os.fsencode(directory), events) < 0:
                    raise OSError(ctypes.get_errno(), 'inotify_add_watch')
    except BaseException:
        os.close(fd)
        raise
    return fd


def dashboard_client(service):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    spec = importlib.util.spec_from_file_location('wisp_scope_e2e_api', CORE / 'dashboard/plugin_api.py')
    api = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(api)
    # Bind the real routes to the disposable SQLite state and worker launcher.
    api.get_service = lambda: service
    app = FastAPI()
    app.include_router(api.router)
    return TestClient(app)


def durable_task(client, ident):
    result = client.get(f'/tasks/{ident}', params={'session_id': SESSION})
    result.raise_for_status()
    task = result.json()
    # Execution capabilities are calculated for the current process.
    task.pop('capabilities')
    return task


@unittest.skipUnless(os.getenv('WISP_OFFLINE_INTEGRATION') == '1',
                     'explicit offline subprocess/sandbox integration opt-in')
class ScopeApprovalE2E(unittest.TestCase):
    def process(self, root, *args):
        env = {
            'PATH': os.environ.get('PATH', os.defpath), 'HOME': str(root), 'HERMES_HOME': str(root / 'profile'),
            'HERMES_SESSION_ID': SESSION, 'TMPDIR': str(root), 'PYTHONPATH': str(REPO), 'LANG': 'C.UTF-8',
        }
        command = [sys.executable, '-B', str(Path(__file__).resolve()), *args, str(root)]
        result = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_real_project_scope_wait_reject_approve_and_reopen(self):
        with tempfile.TemporaryDirectory(prefix='wisp-phase1-') as directory:
            root = Path(directory)
            first = self.process(root, 'exercise')
            reopened = self.process(root, 'reopen', first['task']['objective_id'])
            self.assertNotEqual(first['pid'], reopened['pid'])
            self.assertEqual(first['task'], reopened['task'])
            self.assertEqual(reopened['task']['integration']['status'], 'APPLIED')
            receipt = os.getenv('WISP_SCOPE_E2E_RECEIPT')
            if receipt:
                first['reopened_pid'] = reopened['pid']
                first['terminal_task_readback_equal'] = True
                fields = ('objective_id', 'session_id', 'native_session', 'status', 'approval_version',
                          'limits', 'scope_history', 'original_scope', 'diff', 'round_diff', 'checks',
                          'round_history', 'requests_used', 'execution_state', 'integration')
                first['task'] = {key: reopened['task'][key] for key in fields}
                Path(receipt).write_text(json.dumps(first, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')

    def exercise(self, root):
        from wisp.smoke import response

        Service = load_core()
        from wisp_test_core.executor import execute_check, run_task
        from wisp_test_core.workspace_picker import WorkspacePicker

        project = root / 'projects' / 'planner'
        for name in PROJECT_FILES:
            target = project / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(subprocess.check_output(['git', 'show', f'{BASE}:{name}'], cwd=REPO))

        # Use the persisted picker selection for planning and the approved task.
        service = Service(root / 'state')
        core = sys.modules['wisp_test_core']
        core.get_service = lambda: service
        WorkspacePicker(service.store).set_selection(SESSION, str(project), [])

        def discover(query):
            found = json.loads(core.status({'project_query': query}))
            self.assertNotIn('error', found)
            self.assertEqual(found.pop('project'), str(project))
            return found

        def probe(directory, text, expected_code, detail):
            result = execute_check(directory, ['node', '--input-type=module', '-e', text], 15)
            self.assertEqual(result['exit_code'], expected_code, result)
            self.assertIn(detail, result['stderr' if expected_code else 'stdout'])
            return result

        source_at_start = tree_snapshot(project)
        baseline_plan = probe(project, PLAN_PROBE, 1, 'CYCLIC_DEPENDENCY')
        baseline_router = probe(project, ROUTER_PROBE, 1, "'a-pi'")
        found = discover(SYMPTOM)
        self.assertEqual(found['source_paths'][0], PLAN, found)
        self.assertEqual(found['test_paths'][0], PLAN_TEST, found)
        plan_check, = [c for c in found['allowed_commands'] if c['argv'] == ['node', '--test', PLAN_TEST]]
        runtime = {
            'bun': str(REPO / 'node_modules/.bin/bun'),
            'sdk': str(REPO / 'node_modules/@opencode/sdk/dist/index.js'),
            'worker': str(REPO / 'wisp/executors/opencode-worker.mjs'),
            'protocol': 'responses', 'bun_version': '1.4.4', 'opencode_version': '2.1.4',
        }
        proposal = core.new_card(service, SESSION, {
            'objective': SYMPTOM, 'read_paths': [found['test_paths'][0]],
            'allowed_paths': [found['source_paths'][0]], 'allowed_commands': [plan_check],
            'limits': {'max_requests': 5}, 'provider': 'hermes-openai-api', 'model': 'test-model',
        })
        self.assertEqual(proposal['workspace_selection'], {'primary': str(project), 'references': []})
        ident = proposal['objective_id']
        candidate = service.candidate(ident)
        round_one_steps = [
            {'action': 'read', 'path': PLAN},
            {'action': 'replace', 'path': PLAN,
             'old_text': '    if (task.dependsOn.some(id => !byId.has(id)))',
             'new_text': "    if (task.dependsOn.includes(task.id)) fail('SELF_DEPENDENCY');\n"
                         '    if (task.dependsOn.some(id => !byId.has(id)))'},
            {'action': 'check', 'command_id': plan_check['id']},
            None,
        ]
        dispatches = []
        issued_objectives = {}
        launches = []
        threads = []
        next_steps = round_one_steps

        def launch(task):
            version = task['approval_version']
            planned_steps = iter(next_steps)
            launches.append(version)

            def transport(data, _timeout):
                self.assertEqual(data['url'], 'https://wisp.invalid/v1/responses')
                if version not in issued_objectives:
                    message = next(item for item in reversed(data['body']['input']) if item.get('role') == 'user')
                    parts = message['content']
                    prompt = parts if isinstance(parts, str) else next(part['text'] for part in parts if part['type'] == 'input_text')
                    brief = json.loads(prompt.rsplit('\n', 1)[-1])
                    issued_objectives[version] = brief['objective']
                dispatches.append(version)
                return response(len(dispatches), next(planned_steps))

            child = threading.Thread(target=run_task, args=(service, ident, version, runtime, transport), daemon=True)
            threads.append(child)
            child.start()

        service.launch = launch
        client = dashboard_client(service)

        def action(name, version, **fields):
            result = client.post('/action', json={
                'action': name, 'session_id': SESSION, 'task_id': ident, 'version': version, **fields,
            })
            self.assertEqual(result.status_code, 200, result.text)
            return result.json()

        def wait(status):
            end = time.monotonic() + 18
            while time.monotonic() < end:
                current = durable_task(client, ident)
                if current['status'] == status:
                    return current
                if current['status'] in {'FAILED', 'TERMINATION_UNKNOWN', 'PROCESS_TERMINATED'}:
                    break
                time.sleep(.05)
            self.fail(f'Expected {status}: {json.dumps(current, ensure_ascii=False)}')

        def check(version, expected_command):
            pending = wait('WAITING_APPROVAL')['permissions'][-1]
            self.assertEqual(pending['argv'], expected_command['argv'])
            action('check', version, request_id=pending['id'], allow=True)

        write_watch = None
        try:
            action('approve', 1)
            check(1, plan_check)
            first = wait('REVIEW')
            threads[-1].join(5)
            self.assertFalse(threads[-1].is_alive())
            self.assertTrue(first['native_session'])
            self.assertEqual(first['changes'], [PLAN])
            self.assertEqual(first['round_diff'], first['diff'])
            self.assertEqual(first['checks'][0]['exit_code'], 0, first['checks'])
            self.assertIn('plan rejects cycle', first['checks'][0]['stdout'])
            self.assertEqual(launches, [1])
            self.assertEqual(dispatches, [1] * 4)
            revised_plan = probe(candidate, PLAN_PROBE, 0, 'self-dependency diagnostic verified')
            candidate_before_wait = tree_snapshot(candidate)
            write_watch = watch_file_changes(candidate, project)

            # The router test's CLI dependencies are supplied for read access.
            # The gate must infer the writable source, test and budget from the feedback.
            found_revision = discover(FEEDBACK)
            self.assertEqual(found_revision['source_paths'][0], ROUTER, found_revision)
            scope = {'read_paths': list(ROUTER_READS)}
            action('revise', 1, feedback=FEEDBACK, scope=scope)
            waiting = wait('WAITING_SCOPE_APPROVAL')
            request = waiting['scope_request']
            self.assertEqual(waiting['approval_version'], 1)
            self.assertEqual(waiting['execution_state'], {'kind': 'waiting', 'waiting_for': 'scope_approval'})
            self.assertIsNone(waiting['deadline'])
            self.assertEqual(request['original']['allowed_paths'], [PLAN])
            self.assertEqual(request['original']['allowed_commands'], [plan_check])
            self.assertEqual(request['original']['max_requests'], 5)
            self.assertEqual(request['added']['allowed_paths'], [ROUTER])
            self.assertEqual(set(request['added']['read_paths']), {*ROUTER_READS, ROUTER_TEST})
            self.assertEqual(request['added']['additional_requests'], 5)
            self.assertTrue(request['reason'])
            router_check, = [c for c in request['added']['allowed_commands']
                             if c['argv'] == ['node', '--test', ROUTER_TEST]]
            first_round_fields = ('diff', 'round_diff', 'changes', 'checks', 'native_session', 'round', 'round_history',
                                  'candidate_fingerprint', 'limits', 'seconds_used', 'requests', 'requests_used')

            def unchanged_before_approval(task):
                self.assertFalse(select.select([write_watch], [], [], 0)[0], 'write event before scope approval')
                for field in first_round_fields:
                    self.assertEqual(task[field], first[field], field)
                self.assertEqual(tree_snapshot(candidate), candidate_before_wait)
                self.assertEqual(tree_snapshot(project), source_at_start)
                self.assertEqual(launches, [1])
                self.assertEqual(dispatches, [1] * 4)

            with self.assertRaisesRegex(ValueError, 'NOT_RUNNING'):
                service.tool(ident, 1, {'action': 'edit', 'path': ROUTER, 'content': 'unauthorized'})
            with self.assertRaisesRegex(ValueError, 'NOT_RUNNING'):
                service.reserve_request(ident, 1, 'unauthorized')
            unchanged_before_approval(waiting)
            pending_reopened = self.process(root, 'reopen', ident)
            self.assertNotEqual(pending_reopened['pid'], os.getpid())
            self.assertEqual(pending_reopened['task'], waiting)

            action('reject_scope', 1, request_id=request['id'])
            rejected = wait('REVIEW')
            self.assertEqual([(event['id'], event['status']) for event in rejected['scope_history']],
                             [(request['id'], 'rejected')])
            unchanged_before_approval(rejected)

            action('revise', 1, feedback=FEEDBACK, scope=scope)
            waiting_again = wait('WAITING_SCOPE_APPROVAL')
            resubmitted = waiting_again['scope_request']
            self.assertNotEqual(resubmitted['id'], request['id'])
            self.assertEqual(resubmitted['added'], request['added'])
            unchanged_before_approval(waiting_again)

            next_steps = [
                {'action': 'read', 'path': PLAN},
                {'action': 'read', 'path': ROUTER},
                {'action': 'replace', 'path': ROUTER,
                 'old_text': 'left.priority - right.priority || compareIds(left, right)',
                 'new_text': "left.priority - right.priority || Number(right.framework === 'opencode')\n"
                             "    - Number(left.framework === 'opencode') || compareIds(left, right)"},
                {'action': 'check', 'command_id': plan_check['id']},
                {'action': 'check', 'command_id': router_check['id']},
                None,
            ]
            action('approve_scope', 1, request_id=resubmitted['id'])
            check(2, plan_check)
            check(2, router_check)
            second = wait('REVIEW')
            threads[-1].join(5)
            self.assertFalse(threads[-1].is_alive())
            self.assertEqual(launches, [1, 2])
            self.assertEqual(issued_objectives, {1: SYMPTOM, 2: FEEDBACK})
            self.assertEqual(dispatches, [1] * 4 + [2] * 6)
            self.assertEqual(second['requests_used'], len(dispatches))
            self.assertEqual(second['limits']['max_requests'], 10)
            self.assertTrue(select.select([write_watch], [], [], 0)[0], 'expected write events from approved Round 2')
            self.assertEqual(second['native_session'], first['native_session'])
            self.assertEqual(second['round'], 2)
            self.assertEqual([(event['id'], event['status']) for event in second['scope_history']],
                             [(request['id'], 'rejected'), (resubmitted['id'], 'approved')])
            for event, proposed in zip(second['scope_history'], (request, resubmitted), strict=True):
                self.assertEqual(event['original'], proposed['original'])
                self.assertEqual(event['added'], proposed['added'])
                self.assertEqual(event['reason'], proposed['reason'])
            self.assertEqual(second['original_scope'], request['original'])
            self.assertEqual(second['allowed_commands'], [plan_check, router_check])
            self.assertEqual(set(second['allowed_paths']), {PLAN, ROUTER})
            self.assertEqual(set(second['changes']), {PLAN, ROUTER})
            self.assertEqual(second['round_changes'], [ROUTER])
            previous, = second['round_history']
            for field in ('diff', 'round_diff', 'checks', 'native_session'):
                self.assertEqual(previous[field], first[field], field)
            self.assertIn('SELF_DEPENDENCY', second['diff'])
            self.assertIn("Number(right.framework === 'opencode')", second['diff'])
            self.assertNotIn(PLAN, second['round_diff'])
            self.assertIn("Number(right.framework === 'opencode')", second['round_diff'])
            self.assertEqual([(c['id'], c['exit_code']) for c in second['checks']],
                             [(plan_check['id'], 0), (router_check['id'], 0)], second['checks'])
            self.assertIn('plan rejects cycle', second['checks'][0]['stdout'])
            self.assertIn('router requires every capability', second['checks'][1]['stdout'])
            revised_router = probe(candidate, ROUTER_PROBE, 0, 'model router framework tie-break verified')
            probe(candidate, PLAN_PROBE, 0, 'self-dependency diagnostic verified')
            self.assertEqual(tree_snapshot(project), source_at_start)

            action('accept', 2)
            preview = action('preview_apply', 2)
            action('apply', 2, preview_token=preview['token'])
            terminal = durable_task(client, ident)
            self.assertEqual(terminal['integration']['status'], 'APPLIED')
            self.assertEqual((project / PLAN).read_bytes(), (candidate / PLAN).read_bytes())
            self.assertEqual((project / ROUTER).read_bytes(), (candidate / ROUTER).read_bytes())
            source_at_end = tree_snapshot(project)
            for name in set(PROJECT_FILES) - {PLAN, ROUTER}:
                self.assertEqual(source_at_end[name], source_at_start[name], name)
            return {
                'pid': os.getpid(), 'source_commit': BASE, 'runtime': {'bun': '1.4.4', 'sdk': '2.1.4'},
                'project_content_sha256': {name: source_at_start[name][2] for name in PROJECT_FILES},
                'discovery_query': SYMPTOM, 'discovery': found, 'revision_feedback': FEEDBACK,
                'revision_discovery': found_revision,
                'task': terminal, 'pending_card': {**waiting, 'capabilities': service.capabilities()},
                'pending_readback_pid': pending_reopened['pid'], 'pending_task_readback_equal': True,
                'launch_versions': launches, 'synthetic_dispatch_versions': dispatches, 'real_model_requests': 0,
                'wait_counts': {'candidate_tree_entries_unchanged': len(candidate_before_wait),
                                'source_tree_entries_unchanged': len(source_at_start),
                                'candidate_or_source_writes_observed': 0,
                                'linux_inotify_events_before_approval': 0, 'observed_approved_round_writes': True,
                                'worker_launches': 0, 'synthetic_dispatches': 0},
                'behavioral_probes': {'baseline_plan': baseline_plan, 'baseline_router': baseline_router,
                                      'revised_plan': revised_plan, 'revised_router': revised_router},
            }
        finally:
            if write_watch is not None:
                os.close(write_watch)
            current = service.store.load(ident)
            if current['status'] in {'RUNNING', 'WAITING_APPROVAL'}:
                service.cancel(SESSION, ident, current['approval_version'])
            for child in threads:
                child.join(5)
            client.close()


if __name__ == '__main__':
    if sys.argv[1:2] == ['exercise']:
        print(json.dumps(ScopeApprovalE2E().exercise(Path(sys.argv[2]))))
    elif sys.argv[1:2] == ['reopen']:
        client = dashboard_client(load_core()(Path(sys.argv[3]) / 'state'))
        with client:
            print(json.dumps({'pid': os.getpid(), 'task': durable_task(client, sys.argv[2])}))
    else:
        unittest.main()
