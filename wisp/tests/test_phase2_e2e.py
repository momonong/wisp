"""Offline Phase 2 acceptance through real SDK, checks, REST, and SQLite.

Run with WISP_OFFLINE_INTEGRATION=1. An optional WISP_PHASE2_E2E_RECEIPT saves
the checkpoint as served by REST plus evidence of both worker runs.
For a disposable browser fixture, run this file with "seed <empty directory>"
from the checkout and the checkout in PYTHONPATH.
"""
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from test_core import load_core
from test_integration import RUNTIME
from test_scope_e2e import (
    PLAN, PLAN_TEST, PROJECT_FILES, REPO, ROUTER, ROUTER_TEST, dashboard_client,
    tree_snapshot, watch_file_changes,
)
from wisp.smoke import response


BASE = '7723fcb5679ab9fa91c0934516b54a5d8afd1396'
SESSION = 'wisp-v5-full-goal'
PAUSE = 2 * 60 * 60
REAL_WALL = time.time
PLAN_CHECK = {'id': 'plan-tests', 'argv': ['node', '--test', PLAN_TEST]}
ROUTER_CHECK = {'id': 'router-tests', 'argv': ['node', '--test', ROUTER_TEST]}
STAGES = (
    {'title': '先改善任務規劃的錯誤訊息',
     'instruction': 'Report a self-dependency with its own diagnostic and run the planner tests.',
     'allowed_paths': [PLAN], 'command_ids': [PLAN_CHECK['id']]},
    {'title': '再調整模型路由的同分排序',
     'instruction': 'Prefer OpenCode on equal routing priority and run both approved test suites.',
     'allowed_paths': [ROUTER], 'command_ids': [PLAN_CHECK['id'], ROUTER_CHECK['id']]},
)
PLAN_EDIT = {
    'action': 'replace', 'path': PLAN,
    'old_text': '    if (task.dependsOn.some(id => !byId.has(id)))',
    'new_text': "    if (task.dependsOn.includes(task.id)) fail('SELF_DEPENDENCY');\n"
                '    if (task.dependsOn.some(id => !byId.has(id)))',
}
ROUTER_EDIT = {
    'action': 'replace', 'path': ROUTER,
    'old_text': 'left.priority - right.priority || compareIds(left, right)',
    'new_text': "left.priority - right.priority || Number(right.framework === 'opencode')\n"
                "    - Number(left.framework === 'opencode') || compareIds(left, right)",
}
FIRST_STEPS = [
    {'action': 'read', 'path': ROUTER},
    {'action': 'edit', 'path': ROUTER, 'content': 'unauthorized later stage write'},
    {'action': 'check', 'command_id': ROUTER_CHECK['id']},
    PLAN_EDIT, {'action': 'check', 'command_id': PLAN_CHECK['id']}, None,
]
SECOND_STEPS = [
    {'action': 'read', 'path': PLAN},
    ROUTER_EDIT, {'action': 'check', 'command_id': PLAN_CHECK['id']},
    {'action': 'check', 'command_id': ROUTER_CHECK['id']}, None,
]


def set_test_wall_offset(seconds):
    """Stimulate elapsed wall time here; keep real clocks for monotonic polling and child checks."""
    time.time = lambda: REAL_WALL() + seconds


@unittest.skipUnless(os.getenv('WISP_OFFLINE_INTEGRATION') == '1',
                     'explicit offline subprocess/sandbox integration opt-in')
class GoalCheckpointE2E(unittest.TestCase):
    def child(self, root, *args):
        env = {
            'PATH': os.environ.get('PATH', os.defpath), 'HOME': str(root), 'HERMES_HOME': str(root / 'profile'),
            'TMPDIR': str(root), 'PYTHONPATH': str(REPO), 'LANG': 'C.UTF-8',
        }
        command = [sys.executable, '-B', str(Path(__file__).resolve()), *args, str(root)]
        result = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_full_goal_waits_for_checks_and_checkpoint_then_resumes_after_reopen(self):
        with tempfile.TemporaryDirectory(prefix='wisp-phase2-') as directory:
            root = Path(directory)
            first = self.child(root, 'hold')
            ident = first['held_card']['objective_id']
            resumed = self.child(root, 'resume', ident)
            self.assertNotEqual(first['pid'], resumed['pid'])
            self.assertEqual(first['held_card'], resumed['readback_card'])
            self.assertEqual(first['checkpoint_budget'], resumed['checkpoint_budget'])
            self.assertGreater(resumed['wall_elapsed_since_hold'], 600)
            terminal = resumed['terminal']
            self.assertEqual(terminal['native_session'], first['checkpoint_card']['native_session'])
            self.assertEqual(terminal['status'], 'ACCEPTED')
            archived = [row for row in terminal['checkpoint_history'] if row['stage_index'] == 0]
            self.assertTrue(archived)
            for key in ('diff', 'checks', 'seconds_used'):
                self.assertEqual(archived[-1][key], first['checkpoint_card']['checkpoint'][key])
            self.assertEqual(terminal['requests_used'], len(FIRST_STEPS) + len(SECOND_STEPS))
            self.assertEqual([first['launch_stages'], resumed['launch_stages']], [[0], [1]])
            self.assertLess(terminal['seconds_used'], 60, terminal['seconds_used'])
            restored = self.child(root, 'read', ident)
            self.assertEqual(restored['terminal'], terminal)
            self.assertEqual(len({first['pid'], resumed['pid'], restored['pid']}), 3)
            receipt = os.getenv('WISP_PHASE2_E2E_RECEIPT')
            if receipt:
                Path(receipt).write_text(json.dumps({
                    **first, 'resume_pid': resumed['pid'], 'checkpoint_readback_equal': True,
                    'seconds_spent_waiting_simulated': {'test_approval': PAUSE, 'checkpoint': PAUSE},
                    'wall_elapsed_since_hold': resumed['wall_elapsed_since_hold'], 'terminal': terminal,
                    'terminal_readback_pid': restored['pid'], 'terminal_readback_equal': True,
                    'stage_2_launch_stages': resumed['launch_stages'],
                    'synthetic_dispatches': terminal['requests_used'], 'real_model_requests': 0,
                }, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

    def configure(self, root, stages, *, response_offset=0):
        Service = load_core()
        from wisp_test_core.executor import identity, run_task

        self.service = Service(root / 'state')
        self.launch_stages = []
        self.dispatches = []
        self.first_prompt = None
        self.threads = []

        def launch(task):
            self.launch_stages.append(task['stage_index'])
            steps = iter(stages)
            version = task['approval_version']

            # This interpreter owns the real worker so the synthetic transport
            # stays in its thread. REST reconciliation sees the actual live PID.
            owner = {'pid': os.getpid(), 'start': identity(os.getpid())}
            self.assertIsNotNone(owner['start'])
            self.service.store.update(self.ident, lambda current: current.update(worker=owner, process_status='RUNNING'),
                                      version=version, event='worker-started')

            def transport(data, _timeout):
                self.assertEqual(data['url'], 'https://wisp.invalid/v1/responses')
                if not self.dispatches:
                    self.first_prompt = json.dumps(data['body'], ensure_ascii=False)
                self.dispatches.append(task['stage_index'])
                return response(response_offset + len(self.dispatches), next(steps))

            worker = threading.Thread(target=run_task, daemon=True,
                args=(self.service, self.ident, version, RUNTIME, transport))
            self.threads.append(worker)
            worker.start()

        self.service.launch = launch
        self.client = dashboard_client(self.service)

    def action(self, name, version, *, status=200, **fields):
        result = self.client.post('/action', json={
            'action': name, 'version': version, 'session_id': SESSION, 'task_id': self.ident, **fields,
        })
        self.assertEqual(result.status_code, status, result.text)
        return result.json()

    def card(self):
        result = self.client.get(f'/tasks/{self.ident}', params={'session_id': SESSION})
        result.raise_for_status()
        return result.json()

    def wait(self, status):
        end = time.monotonic() + 18
        while time.monotonic() < end:
            state = self.card()
            if state['status'] == status:
                return state
            if state['status'] in {'FAILED', 'TERMINATION_UNKNOWN', 'PROCESS_TERMINATED'}:
                break
            time.sleep(.05)
        self.fail(f'Expected {status}: {json.dumps(state, ensure_ascii=False)}')

    def approve_check(self, waiting, command):
        request = waiting['permissions'][-1]
        self.assertEqual(request['argv'], command['argv'])
        self.assertEqual(request['decision'], 'pending')
        self.action('check', waiting['approval_version'], request_id=request['id'], allow=True)

    def join_worker(self):
        self.threads[-1].join(5)
        self.assertFalse(self.threads[-1].is_alive())

    def close(self):
        state = self.service.store.load(self.ident)
        if state['status'] in {'RUNNING', 'WAITING_APPROVAL'}:
            self.service.cancel(SESSION, self.ident, state['approval_version'])
        for worker in self.threads:
            worker.join(5)
        self.client.close()

    def stage_one(self, root, *, hold):
        if not root.is_dir() or any(root.iterdir()):
            raise ValueError('Phase 2 fixture requires an empty directory')
        project = root / 'planner'
        for name in PROJECT_FILES:
            target = project / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(subprocess.check_output(['git', 'show', f'{BASE}:{name}'], cwd=REPO))
        source_before = tree_snapshot(project)
        self.configure(root, FIRST_STEPS)
        card = self.service.propose(SESSION, project, {
            'mode': 'full_goal', 'objective': 'Tighten Calcifer planning diagnostics and model ordering.',
            'read_paths': [name for name in PROJECT_FILES if name not in (PLAN, ROUTER)],
            'allowed_paths': [PLAN, ROUTER], 'allowed_commands': [PLAN_CHECK, ROUTER_CHECK],
            'provider': 'hermes-openai-api', 'model': 'test-model',
            'limits': {'max_requests': 14},
            'spec': {
                'fields': {
                    'audience': 'Calcifer developers', 'deliverable': 'Updated plan validation and model ordering',
                    'architecture': 'Keep the shared planner and router independent',
                    'interface': 'Preserve the CLI and test contracts',
                    'milestones': 'Planner diagnostic first, then router priority after review',
                    'stop_conditions': 'Wait for the approved checks and the first checkpoint',
                },
                'acceptance': [
                    {'steps': 'Run the planner tests', 'expected': '20 passing cases', 'command_id': PLAN_CHECK['id']},
                    {'steps': 'Run the router tests', 'expected': '7 passing cases', 'command_id': ROUTER_CHECK['id']},
                ],
                'stages': list(STAGES),
            },
        })
        self.ident = card['objective_id']
        candidate = self.service.candidate(self.ident)
        try:
            self.assertEqual(card['status'], 'DRAFT')
            self.assertEqual(self.launch_stages, [])
            self.action('lock_goal', 1)
            pending = self.wait('WAITING_APPROVAL')
            self.assertIsNone(pending['deadline'])
            self.assertEqual(len(self.dispatches), len(FIRST_STEPS) - 1)
            self.assertEqual(pending['checks'], [])
            budget = self.service.budget(self.ident, 1)
            before_wait = tree_snapshot(candidate)
            fd = watch_file_changes(candidate, project)
            save_wall = REAL_WALL()
            try:
                if hold:
                    set_test_wall_offset(PAUSE)
                started = time.monotonic()
                time.sleep(.25)
                wait_measured = time.monotonic() - started
                wait_after = self.card()
                self.assertEqual(wait_after, pending)
                self.assertEqual(self.service.budget(self.ident, 1), budget)
                self.assertEqual(self.launch_stages, [0])
                self.assertEqual(len(self.dispatches), len(FIRST_STEPS) - 1)
                self.assertFalse(select.select([fd], [], [], 0)[0], 'write during test wait')
                self.assertEqual(tree_snapshot(candidate), before_wait)
                self.assertEqual(tree_snapshot(project), source_before)
                self.assertFalse(any(e['kind'] == 'check-started' for e in pending['events']))
            finally:
                os.close(fd)
            wall_wait = time.time() - save_wall
            if hold:
                self.assertGreater(wall_wait, pending['limits']['max_seconds'])
            self.approve_check(pending, PLAN_CHECK)
            checkpoint = self.wait('WAITING_CHECKPOINT')
            self.join_worker()
            boundary = checkpoint['checkpoint']
            self.assertEqual(boundary['stage_index'], 0)
            self.assertEqual(boundary['title'], STAGES[0]['title'])
            self.assertTrue(boundary['summary'])
            self.assertTrue(boundary['decision_prompt'])
            self.assertTrue(boundary['checks_ready'])
            self.assertIsNone(checkpoint['deadline'])
            self.assertEqual(checkpoint['process_status'], 'PROCESS_TERMINATED')
            self.assertEqual(boundary['seconds_used'], checkpoint['seconds_used'])
            self.assertLess(checkpoint['seconds_used'], 30)
            self.assertIn(PLAN, boundary['diff'])
            self.assertNotIn(ROUTER, boundary['diff'])
            self.assertEqual([(c['id'], c['exit_code']) for c in boundary['checks']], [(PLAN_CHECK['id'], 0)])
            self.assertIn('# pass 20', boundary['checks'][0]['stdout'])
            self.assertEqual(self.launch_stages, [0])
            self.assertEqual(self.dispatches, [0] * len(FIRST_STEPS))
            self.assertEqual((candidate / ROUTER).read_bytes(), (project / ROUTER).read_bytes())
            self.assertIn(STAGES[0]['instruction'], self.first_prompt)
            self.assertNotIn(STAGES[1]['instruction'], self.first_prompt)
            errors = [event['data']['code'] for event in checkpoint['events'] if event['kind'] == 'operation-stopped']
            self.assertEqual(errors, ['READ_NOT_ALLOWED', 'WRITE_NOT_ALLOWED', 'COMMAND_NOT_ALLOWED'])
            boundary_candidate = tree_snapshot(candidate)
            fd = watch_file_changes(candidate, project)
            try:
                if hold:
                    self.action('checkpoint', checkpoint['approval_version'], request_id=boundary['id'], decision='hold')
                held = self.card()
                self.assertEqual(held['status'], 'WAITING_CHECKPOINT')
                self.assertEqual(held['checkpoint']['id'], boundary['id'])
                self.assertEqual(held['checkpoint']['held'], hold)
                self.assertEqual(held['seconds_used'], checkpoint['seconds_used'])
                self.assertFalse(select.select([fd], [], [], 0)[0], 'write before checkpoint advance')
                self.assertEqual(tree_snapshot(candidate), boundary_candidate)
                self.assertEqual(tree_snapshot(project), source_before)
                self.assertEqual(self.launch_stages, [0])
                self.assertEqual(self.dispatches, [0] * len(FIRST_STEPS))
            finally:
                os.close(fd)
            return {
                'pid': os.getpid(), 'base_commit': BASE, 'checkpoint_card': checkpoint, 'held_card': held,
                'checkpoint_budget': self.service.budget(self.ident, held['approval_version']),
                'pending_test_budget': budget, 'test_wait_real_seconds': wait_measured, 'test_wait_wall_seconds': wall_wait,
                'launch_stages': self.launch_stages, 'early_stage_denials': errors,
                'synthetic_dispatches': len(self.dispatches), 'candidate_writes_during_wait': 0,
            }
        finally:
            self.close()

    def stage_two(self, root, ident):
        self.ident = ident
        self.configure(root, SECOND_STEPS, response_offset=len(FIRST_STEPS))
        try:
            pending = self.card()
            self.assertEqual(pending['status'], 'WAITING_CHECKPOINT')
            self.assertTrue(pending['checkpoint']['held'])
            elapsed_wait = time.time() - pending['updated_at']
            self.assertGreater(elapsed_wait, 600)
            self.assertIsNone(pending['deadline'])
            version = pending['approval_version']
            request_id = pending['checkpoint']['id']
            budget = self.service.budget(ident, version)
            candidate = self.service.candidate(ident)
            project = Path(pending['repo'])
            source_before = tree_snapshot(project)
            candidate_before = tree_snapshot(candidate)
            fd = watch_file_changes(candidate, project)
            try:
                self.action('checkpoint', version, status=422, request_id=request_id, decision='skip')
                self.action('checkpoint', version, status=409, request_id='0' * 32, decision='next')
                self.assertEqual(self.card(), pending)
                self.assertEqual(self.launch_stages, [])
                self.assertEqual(self.dispatches, [])
                self.assertFalse(select.select([fd], [], [], 0)[0], 'write after invalid checkpoint decision')
                self.assertEqual(tree_snapshot(candidate), candidate_before)
                self.assertEqual(tree_snapshot(project), source_before)
            finally:
                os.close(fd)
            self.action('checkpoint', version, request_id=request_id, decision='next')
            self.action('checkpoint', version, status=409, request_id=request_id, decision='next')
            first_check = self.wait('WAITING_APPROVAL')
            self.approve_check(first_check, PLAN_CHECK)
            second_check = self.wait('WAITING_APPROVAL')
            self.approve_check(second_check, ROUTER_CHECK)
            review = self.wait('REVIEW')
            self.join_worker()
            self.assertEqual(review['stage_index'], 1)
            self.assertEqual(review['native_session'], pending['native_session'])
            self.assertEqual(review['stage_changes'], [ROUTER])
            self.assertIn(ROUTER, review['stage_diff'])
            self.assertNotIn(PLAN, review['stage_diff'])
            self.assertEqual(set(review['changes']), {PLAN, ROUTER})
            self.assertIn(STAGES[1]['instruction'], self.first_prompt)
            self.assertEqual([(c['id'], c['exit_code']) for c in review['checks']],
                             [(PLAN_CHECK['id'], 0), (ROUTER_CHECK['id'], 0)])
            self.assertIn('# pass 20', review['checks'][0]['stdout'])
            self.assertIn('# pass 7', review['checks'][1]['stdout'])
            self.assertGreater(review['seconds_used'], pending['seconds_used'])
            self.assertEqual(tree_snapshot(project), source_before)
            self.assertEqual(self.launch_stages, [1])
            self.assertEqual(self.dispatches, [1] * len(SECOND_STEPS))
            self.action('accept', review['approval_version'])
            return {
                'pid': os.getpid(), 'readback_card': pending, 'checkpoint_budget': budget,
                'wall_elapsed_since_hold': elapsed_wait, 'terminal': self.card(), 'launch_stages': self.launch_stages,
            }
        finally:
            self.close()


if __name__ == '__main__':
    phase = sys.argv[1:2]
    if phase in (['seed'], ['hold']):
        print(json.dumps(GoalCheckpointE2E().stage_one(Path(sys.argv[2]).resolve(), hold=phase == ['hold'])))
    elif phase == ['resume']:
        set_test_wall_offset(2 * PAUSE)
        print(json.dumps(GoalCheckpointE2E().stage_two(Path(sys.argv[3]).resolve(), sys.argv[2])))
    elif phase == ['read']:
        scenario = GoalCheckpointE2E()
        scenario.ident = sys.argv[2]
        scenario.configure(Path(sys.argv[3]).resolve(), [])
        with scenario.client:
            print(json.dumps({'pid': os.getpid(), 'terminal': scenario.card()}))
    else:
        unittest.main()
