"""Offline Phase 3 acceptance for a generated Markdown report plus real tests.

WISP_OFFLINE_INTEGRATION=1 enables the real SDK and Linux check sandbox.
WISP_PHASE3_E2E_RECEIPT optionally captures the three independent processes.
Run "seed <empty directory>" with the checkout in PYTHONPATH to keep a
disposable initial REVIEW task and both workspaces for the browser harness.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from test_core import load_core
from test_integration import RUNTIME
from test_phase2_e2e import PLAN_CHECK, PLAN_EDIT
from test_scope_e2e import PLAN, PLAN_TEST, REPO, dashboard_client, tree_snapshot
from wisp.smoke import response


BASE = '6ecf530cd73ccc05660321672c2747ba74b30693'
SESSION = 'wisp-v5-mixed-goal'
REPORT = 'reports/planner-review.md'
LABEL = '任務計畫診斷報告'
READABLE = 'report-readable'
EXAMPLE = 'report-example'
COMMENT = '請加入一個自我依賴範例，說明把 review 寫進自己的 dependsOn 時會得到哪個診斷。'
FIRST_REPORT = """# 任務計畫診斷報告

## 行為變更

任務依賴自己時，規劃器回傳 **SELF_DEPENDENCY**，讓作者可以直接定位錯誤。
跨任務的循環仍會回報 **CYCLIC_DEPENDENCY**。

## 回歸測試

執行既有的任務規劃器測試套件，檢查循環、未知依賴與路徑邊界。
"""
SECOND_REPORT = FIRST_REPORT + """
## 自我依賴範例

若任務 review 的 dependsOn 包含 review，診斷結果是 **SELF_DEPENDENCY**。
請移除自己的 ID，並保留真正的前置任務。
"""
FIRST_STEPS = [
    {'action': 'read', 'path': PLAN}, PLAN_EDIT, {'action': 'edit', 'path': REPORT, 'content': FIRST_REPORT},
    {'action': 'check', 'command_id': PLAN_CHECK['id']}, None,
]
SECOND_STEPS = [
    {'action': 'read', 'path': REPORT},
    {'action': 'replace', 'path': REPORT, 'old_text': FIRST_REPORT, 'new_text': SECOND_REPORT},
    {'action': 'check', 'command_id': PLAN_CHECK['id']}, None,
]


@unittest.skipUnless(os.getenv('WISP_OFFLINE_INTEGRATION') == '1',
                     'explicit offline subprocess/sandbox integration opt-in')
class MixedGoalE2E(unittest.TestCase):
    def child(self, root, *args):
        env = {
            'PATH': os.environ.get('PATH', os.defpath), 'HOME': str(root), 'HERMES_HOME': str(root / 'profile'),
            'TMPDIR': str(root), 'PYTHONPATH': str(REPO), 'LANG': 'C.UTF-8',
        }
        command = [sys.executable, '-B', str(Path(__file__).resolve()), *args, str(root)]
        result = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_report_and_manual_approval_survive_revision_and_process_restart(self):
        with tempfile.TemporaryDirectory(prefix='wisp-phase3-') as directory:
            root = Path(directory)
            seeded = self.child(root, 'seed')
            ident = seeded['review_card']['objective_id']
            revised = self.child(root, 'review', ident)
            reopened = self.child(root, 'read', ident)
            self.assertEqual(len({seeded['pid'], revised['pid'], reopened['pid']}), 3)
            self.assertEqual(seeded['review_card'], revised['initial_card'])
            self.assertEqual(seeded['artifact'], revised['initial_artifact'])
            self.assertEqual(revised['applied_card'], reopened['applied_card'])
            self.assertEqual(revised['final_artifact'], reopened['final_artifact'])
            self.assertTrue(reopened['preview_unchanged_during_file_edit'])
            self.assertEqual(revised['applied_card']['native_session'], seeded['review_card']['native_session'])
            self.assertEqual(reopened['applied_card']['integration']['status'], 'APPLIED')
            total = seeded['synthetic_dispatches'] + revised['synthetic_dispatches']
            self.assertEqual(total, len(FIRST_STEPS) + len(SECOND_STEPS))
            self.assertEqual(reopened['applied_card']['requests_used'], total)
            if receipt := os.getenv('WISP_PHASE3_E2E_RECEIPT'):
                Path(receipt).write_text(json.dumps({
                    'base_commit': BASE, 'pids': [seeded['pid'], revised['pid'], reopened['pid']],
                    'review_card': seeded['review_card'], 'initial_artifact': seeded['artifact'],
                    'saved_negative_verdict': revised['saved_negative_verdict'],
                    'revised_card': revised['revised_card'], 'applied_card': reopened['applied_card'],
                    'final_artifact': reopened['final_artifact'], 'synthetic_dispatches': total,
                    'real_model_requests': 0, 'approval_gates': revised['approval_gates'],
                    'sqlite_initial_and_terminal_readbacks_equal': True,
                    'preview_unchanged_during_file_edit': True,
                }, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

    def test_text_revision_keeps_unchanged_published_png_and_requires_fresh_signoff(self):
        from test_goal_artifacts import png
        image = 'review/diagram.png'
        encoded = base64.b64encode(png()).decode('ascii')
        first_steps = [{'action':'publish_image','path':image,'content':encoded},
                       {'action':'edit','path':REPORT,'content':'# Diagram'}, None]
        second_steps = [{'action':'edit','path':REPORT,'content':'# Diagram with an example'}, None]
        with tempfile.TemporaryDirectory(prefix='wisp-phase3-image-') as directory:
            root = Path(directory)
            project = root / 'project'
            project.mkdir()
            self.configure(root, first_steps)
            initial = self.service.propose(SESSION, project, {'mode':'focused_goal','objective':'Deliver a labelled diagram',
                'allowed_paths':[REPORT], 'allowed_commands':[], 'provider':'hermes-openai-api','model':'test-model',
                'spec':{'fields':{'boundary':'One diagram','scope':'A caption','approach':'Review together'},
                        'artifacts':[{'path':image,'label':'Diagram'},{'path':REPORT,'label':'Caption'}],
                        'acceptance':[{'type':'manual_review','id':'caption','steps':'Open both files',
                                       'expected':'An explanatory caption','artifact_paths':[image,REPORT]}]}})
            self.ident = initial['objective_id']
            try:
                self.action('lock_goal',1)
                first = self.wait('REVIEW')
                self.threads[-1].join(5)
                art = first['artifacts'][0]
                self.assertEqual(art['sha256'], hashlib.sha256(png()).hexdigest())
                review = first['acceptance_results'][0]
                changed = self.action('manual_review',1,review_id='caption',review_token=review['review_token'],
                                      verdict='changes_requested',comment='Please add an example to the caption.')
                self.assertEqual(self.dispatches, len(first_steps))
            finally:
                self.close()
            self.configure(root, second_steps, response_offset=len(first_steps))
            try:
                self.action('revise_manual',1,review_id='caption',review_token=changed['acceptance_results'][0]['review_token'])
                second = self.wait('REVIEW')
                self.threads[-1].join(5)
                carried = second['artifacts'][0]
                self.assertEqual((carried['version'],carried['carried_from_version'],carried['sha256']),(2,1,art['sha256']))
                fetched = self.client.get('/artifacts',params={'session_id':SESSION,'task_id':self.ident,'version':2,
                                                               'path':image,'sha256':carried['sha256']})
                self.assertEqual(fetched.json()['content'], encoded)
                self.assertEqual(first['native_session'],second['native_session'])
                self.assertEqual(self.dispatches,len(second_steps))
                self.assertEqual(self.action('accept',2,status=409)['detail'],'MANUAL_REVIEWS_REQUIRED')
                self.action('manual_review',2,review_id='caption',review_token=second['acceptance_results'][0]['review_token'],
                            verdict='passed')
                finished=self.action('accept',2)
                self.assertEqual(finished['status'],'ACCEPTED')
                self.assertEqual(finished['completion']['changed_files'],[REPORT])
                if receipt := os.getenv('WISP_PHASE3_PNG_RECEIPT'):
                    Path(receipt).write_text(json.dumps({'task_id':self.ident,'native_session':second['native_session'],
                        'retained':carried,'pending_until_reconfirmed':True,'source_changes':finished['changes'],
                        'synthetic_dispatches':len(first_steps)+self.dispatches,'real_model_requests':0}, indent=2)+'\n')
            finally:
                self.close()

    def configure(self, root, planned_steps, *, response_offset=0):
        Service = load_core()
        from wisp_test_core.executor import identity, run_task

        self.service = Service(root / 'state')
        self.threads = []
        self.launch_versions = []
        self.dispatches = 0
        self.first_prompt = None

        def launch(task):
            version = task['approval_version']
            self.launch_versions.append(version)
            steps = iter(planned_steps)
            # This interpreter owns the real worker, with inference replaced
            # at the transport seam so the worker never inherits a credential.
            owner = {'pid': os.getpid(), 'start': identity(os.getpid())}
            self.assertIsNotNone(owner['start'])
            self.service.store.update(self.ident, lambda current: current.update(worker=owner, process_status='RUNNING'),
                                      version=version, event='worker-started')

            def transport(data, _timeout):
                self.assertEqual(data['url'], 'https://wisp.invalid/v1/responses')
                if self.dispatches == 0:
                    self.first_prompt = json.dumps(data['body'], ensure_ascii=False)
                self.dispatches += 1
                return response(response_offset + self.dispatches, next(steps))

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

    def artifact(self, card, text=None, *, status=200):
        item, = card['artifacts']
        result = self.client.get('/artifacts', params={
            'session_id': SESSION, 'task_id': self.ident, 'version': card['approval_version'],
            'path': item['path'], 'sha256': item['sha256'],
        })
        self.assertEqual(result.status_code, status, result.text)
        payload = result.json()
        if status == 200:
            self.assertIn('no-store', result.headers['cache-control'])
            self.assertEqual(item['path'], REPORT)
            self.assertEqual(item['label'], LABEL)
            self.assertEqual(item['sha256'], hashlib.sha256(text.encode()).hexdigest())
            self.assertEqual(payload['path'], REPORT)
            self.assertEqual(payload['label'], LABEL)
            self.assertEqual(payload['sha256'], item['sha256'])
            self.assertEqual(payload['media_type'].split(';', 1)[0], 'text/markdown')
            self.assertEqual(payload['encoding'], 'utf-8')
            self.assertEqual(payload['content'], text)
        return payload

    def rows(self, card):
        automatic = [row for row in card['acceptance_results'] if row['type'] == 'command']
        self.assertEqual([(row['command_id'], row['result']) for row in automatic], [(PLAN_CHECK['id'], 'passed')])
        reviews = {row['id']: row for row in card['acceptance_results'] if row['type'] == 'manual_review'}
        self.assertEqual(set(reviews), {READABLE, EXAMPLE})
        self.assertTrue(all(row['review_token'] for row in reviews.values()))
        return reviews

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

    def finish_round(self):
        waiting = self.wait('WAITING_APPROVAL')
        permission = waiting['permissions'][-1]
        self.assertEqual(permission['argv'], PLAN_CHECK['argv'])
        self.action('check', waiting['approval_version'], request_id=permission['id'], allow=True)
        review = self.wait('REVIEW')
        self.threads[-1].join(5)
        self.assertFalse(self.threads[-1].is_alive())
        check, = review['checks']
        self.assertEqual(check['exit_code'], 0, check)
        self.assertIn('# pass 20', check['stdout'])
        return review

    def close(self):
        state = self.service.store.load(self.ident)
        if state['status'] in {'RUNNING', 'WAITING_APPROVAL'}:
            self.service.cancel(SESSION, self.ident, state['approval_version'])
        for thread in self.threads:
            thread.join(5)
        self.client.close()

    def seed(self, root):
        if not root.is_dir() or any(root.iterdir()):
            raise ValueError('Phase 3 fixture requires an empty directory')
        project = root / 'planner'
        for name in (PLAN, PLAN_TEST):
            target = project / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(subprocess.check_output(['git', 'show', f'{BASE}:{name}'], cwd=REPO))
        source_before = tree_snapshot(project)
        self.configure(root, FIRST_STEPS)
        draft = self.service.propose(SESSION, project, {
            'mode': 'focused_goal', 'objective': 'Correct the self-dependency diagnostic and deliver a reviewer report.',
            'read_paths': [PLAN_TEST], 'allowed_paths': [PLAN, REPORT], 'allowed_commands': [PLAN_CHECK],
            'provider': 'hermes-openai-api', 'model': 'test-model',
            'limits': {'max_requests': 16},
            'spec': {
                'fields': {'boundary': 'Plan validation and one review report',
                           'scope': 'Only the plan validator and its Markdown delivery',
                           'approach': 'Fix the diagnostic, run tests, and ask reviewers to inspect the report'},
                'artifacts': [{'path': REPORT, 'label': LABEL}],
                'acceptance': [
                    {'type': 'command', 'steps': '執行規劃器測試', 'expected': '20 個案例通過', 'command_id': PLAN_CHECK['id']},
                    {'type': 'manual_review', 'id': READABLE, 'steps': '開啟報告並檢查可讀性',
                     'expected': '可讀且清楚區分兩種依賴錯誤', 'artifact_paths': [REPORT]},
                    {'type': 'manual_review', 'id': EXAMPLE, 'steps': '核對自我依賴範例',
                     'expected': '範例包含自行依賴的任務 ID 與正確診斷', 'artifact_paths': [REPORT]},
                ],
            },
        })
        self.ident = draft['objective_id']
        try:
            self.assertEqual(draft['status'], 'DRAFT')
            self.assertEqual(self.launch_versions, [])
            self.action('lock_goal', 1)
            review = self.finish_round()
            self.assertTrue(review['native_session'])
            self.assertEqual([row['result'] for row in self.rows(review).values()], ['pending', 'pending'])
            self.assertEqual((self.service.candidate(self.ident) / REPORT).read_text(encoding='utf-8'), FIRST_REPORT)
            self.assertEqual(tree_snapshot(project), source_before)
            self.assertEqual(self.launch_versions, [1])
            self.assertEqual(self.dispatches, len(FIRST_STEPS))
            return {'pid': os.getpid(), 'review_card': review, 'artifact': self.artifact(review, FIRST_REPORT),
                    'synthetic_dispatches': self.dispatches}
        finally:
            self.close()

    def revise_and_complete(self, root, ident):
        self.ident = ident
        self.configure(root, SECOND_STEPS, response_offset=len(FIRST_STEPS))
        try:
            initial = self.card()
            version = initial['approval_version']
            initial_artifact = self.artifact(initial, FIRST_REPORT)
            rows = self.rows(initial)
            before = time.time()
            project = Path(initial['repo'])
            candidate = self.service.candidate(ident)
            source_before = tree_snapshot(project)
            candidate_before = tree_snapshot(candidate)

            def sign(row, verdict, comment=''):
                return self.action('manual_review', version, review_id=row['id'], review_token=row['review_token'],
                                   verdict=verdict, comment=comment)

            def require_human_decisions():
                blocked = self.action('accept', version, status=409)
                self.assertEqual(blocked['detail'], 'MANUAL_REVIEWS_REQUIRED')

            # Seeing a passing command or trying a revision gives no authority
            # to skip the pending human decisions.
            require_human_decisions()
            blocked = self.action('revise_manual', version, status=409, review_id=EXAMPLE,
                                  review_token=rows[EXAMPLE]['review_token'])
            self.assertEqual(blocked['detail'], 'MANUAL_REVISION_NOT_REQUESTED')
            sign(rows[READABLE], 'passed', '報告段落和診斷用語清楚。')
            require_human_decisions()
            sign(self.rows(self.card())[EXAMPLE], 'changes_requested', COMMENT)
            declined = self.card()
            old = self.rows(declined)
            self.assertEqual(old[READABLE]['result'], 'passed')
            self.assertEqual(old[EXAMPLE]['result'], 'changes_requested')
            for review_id in (READABLE, EXAMPLE):
                evidence = old[review_id]['evidence']
                self.assertEqual(evidence['actor'], 'human')
                self.assertGreaterEqual(evidence['at'], before)
                self.assertLessEqual(evidence['at'], time.time())
                self.assertEqual(evidence['approval_version'], version)
                self.assertEqual(evidence['candidate_fingerprint'], initial['candidate_fingerprint'])
                self.assertEqual(evidence['artifact_sha256'], {REPORT: initial['artifacts'][0]['sha256']})
            negative = old[EXAMPLE]['evidence']
            self.assertEqual(negative['comment'], COMMENT)
            self.assertEqual(negative['verdict'], 'changes_requested')
            require_human_decisions()
            self.assertEqual(self.launch_versions, [])
            self.assertEqual(self.dispatches, 0)
            self.assertEqual(tree_snapshot(project), source_before)
            self.assertEqual(tree_snapshot(candidate), candidate_before)

            self.action('revise_manual', version, review_id=EXAMPLE, review_token=old[EXAMPLE]['review_token'])
            revised = self.finish_round()
            version = revised['approval_version']
            self.assertEqual(version, initial['approval_version'] + 1)
            self.assertEqual(revised['native_session'], initial['native_session'])
            self.assertEqual(revised['round'], 2)
            self.assertEqual(revised['feedback'][-1]['text'], COMMENT)
            self.assertEqual(revised['feedback'][-1]['manual_review']['review_id'], EXAMPLE)
            self.assertIn(COMMENT, self.first_prompt)
            self.assertEqual(revised['round_changes'], [REPORT])
            previous, = revised['round_history']
            self.assertEqual(previous['diff'], initial['diff'])
            self.assertEqual(previous['checks'], initial['checks'])
            self.assertEqual(previous['manual_reviews'], [old[READABLE]['evidence'], negative])
            fresh = self.rows(revised)
            self.assertEqual([row['result'] for row in fresh.values()], ['pending', 'pending'])
            for review_id, row in fresh.items():
                self.assertIsNone(row['evidence'])
                self.assertNotEqual(row['review_token'], old[review_id]['review_token'])
            blocked = self.action('manual_review', version, status=409, review_id=READABLE,
                                  review_token=old[READABLE]['review_token'], verdict='passed', comment='')
            self.assertEqual(blocked['detail'], 'MANUAL_REVIEW_STALE')
            require_human_decisions()
            final_preview = self.artifact(revised, SECOND_REPORT)
            self.assertNotEqual(revised['artifacts'][0]['sha256'], initial['artifacts'][0]['sha256'])
            self.assertEqual(self.artifact(initial, status=409)['detail'], 'ARTIFACT_PREVIEW_CHANGED')
            self.assertEqual((candidate / REPORT).read_text(encoding='utf-8'), SECOND_REPORT)
            self.assertEqual(tree_snapshot(project), source_before)
            self.assertEqual(self.launch_versions, [version])
            self.assertEqual(self.dispatches, len(SECOND_STEPS))
            sign(self.rows(self.card())[READABLE], 'passed')
            require_human_decisions()
            sign(self.rows(self.card())[EXAMPLE], 'passed', '範例正確，診斷結果與程式一致。')
            signed = self.card()
            signed_rows = self.rows(signed)
            self.assertEqual([row['result'] for row in signed_rows.values()], ['passed', 'passed'])
            self.action('accept', version)
            preview = self.action('preview_apply', version)
            self.action('apply', version, preview_token=preview['token'])
            final = self.card()
            self.assertEqual(final['status'], 'ACCEPTED')
            self.assertEqual(final['integration']['status'], 'APPLIED')
            self.assertEqual(len(final['manual_reviews']), 4)
            self.assertIn(negative, final['manual_reviews'])
            self.assertEqual(final['completion']['manual_reviews'], [row['evidence'] for row in signed_rows.values()])
            self.assertEqual((project / REPORT).read_text(encoding='utf-8'), SECOND_REPORT)
            self.assertEqual((project / PLAN).read_bytes(), (candidate / PLAN).read_bytes())
            self.assertEqual((project / PLAN_TEST).read_bytes(), (candidate / PLAN_TEST).read_bytes())
            self.assertEqual(self.artifact(final, SECOND_REPORT), final_preview)
            return {
                'pid': os.getpid(), 'initial_card': initial, 'initial_artifact': initial_artifact,
                'saved_negative_verdict': negative, 'revised_card': revised, 'applied_card': final,
                'final_artifact': final_preview, 'synthetic_dispatches': self.dispatches,
                'approval_gates': {'before_signoff': 409, 'after_changes_requested': 409,
                                   'old_token_reused': 409, 'fresh_signoff_pending': 409, 'all_passed': 200},
            }
        finally:
            self.close()


if __name__ == '__main__':
    phase = sys.argv[1:2]
    scenario = MixedGoalE2E()
    if phase == ['seed']:
        print(json.dumps(scenario.seed(Path(sys.argv[2]).resolve())))
    elif phase == ['review']:
        print(json.dumps(scenario.revise_and_complete(Path(sys.argv[3]).resolve(), sys.argv[2])))
    elif phase == ['read']:
        scenario.ident = sys.argv[2]
        scenario.configure(Path(sys.argv[3]).resolve(), [])
        with scenario.client:
            card = scenario.card()
            artifact = scenario.artifact(card, SECOND_REPORT)
            # The hosted preview is the signed SQLite snapshot even while a
            # later edit changes the corresponding disposable candidate file.
            candidate_report = scenario.service.candidate(scenario.ident) / REPORT
            original = candidate_report.read_bytes()
            scenario.assertEqual(original, SECOND_REPORT.encode('utf-8'))
            try:
                candidate_report.write_text('later candidate edit\n', encoding='utf-8')
                scenario.assertEqual(scenario.artifact(card, SECOND_REPORT), artifact)
            finally:
                candidate_report.write_bytes(original)
            print(json.dumps({'pid': os.getpid(), 'applied_card': card, 'final_artifact': artifact,
                              'preview_unchanged_during_file_edit': True}))
    else:
        unittest.main()
