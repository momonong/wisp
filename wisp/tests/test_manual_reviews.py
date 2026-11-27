"""Human decisions are bound to the approved Goal, candidate, and published evidence."""
from concurrent.futures import ThreadPoolExecutor
import copy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from test_core import load_core


class ManualReviewsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.repo = root / 'project'
        self.repo.mkdir()
        (self.repo / 'check.py').write_text('print("ok")\n')
        self.started = []
        self.service = load_core()(root / 'state', launch=self.started.append)
        self.report = 'reports/summary.md'
        self.manual = {'type':'manual_review', 'id':'readability', 'steps':'Open the report',
                       'expected':'A readable finding', 'artifact_paths':[self.report]}
        self.command = {'steps':'Run the check', 'expected':'exit 0', 'command_id':'lint'}
        self.spec = {'fields':{'boundary':'One report','scope':'Summary','approach':'Write and review'},
                     'artifacts':[{'path':self.report,'label':'Report'}], 'acceptance':[self.command, self.manual]}
        self.brief = {'objective':'Produce a report', 'mode':'focused_goal', 'read_paths':['check.py'],
                      'allowed_paths':[self.report], 'allowed_commands':[{'id':'lint','argv':['python3','check.py']}],
                      'spec':self.spec, 'provider':'hermes-openai-api','model':'test-model'}

    def review(self, *, content='# Findings\n', check_exit=0):
        proposal = self.service.propose('chat', self.repo, self.brief)
        self.ident = proposal['objective_id']
        self.service.lock_goal('chat', self.ident, 1)
        return self.finish(1, content, check_exit)

    def finish(self, version, content, check_exit):
        if content is not None:
            self.service.tool(self.ident, version, {'action':'edit','path':self.report,'content':content})
        if self.brief['allowed_commands']:
            self.service.record_check(self.ident, version, 'lint', {'exit_code':check_exit,'stdout':'result'})
        self.service.settle(self.ident, version, native_session='same-session', text='Ready', success=True)
        return self.service.snapshot('chat', self.ident)

    def decide(self, task, verdict='passed', comment='', **kwargs):
        row = next(r for r in task['acceptance_results'] if r['type']=='manual_review')
        return self.service.decide_manual('chat', self.ident, task['approval_version'],
                                          row['id'], row['review_token'], verdict, comment, **kwargs)

    def test_draft_rejects_duplicate_ids_unknown_artifacts_or_ambiguous_mixed_rows(self):
        for criteria in ([self.manual, self.manual], [{**self.manual,'artifact_paths':['other.txt']}],
                         [{**self.manual,'artifact_paths':[]}], [{**self.manual, 'command_id':'lint'}],
                         [{**self.command,'type':'unexpected'}]):
            with self.subTest(criteria=criteria), self.assertRaisesRegex(ValueError, 'GOAL_'):
                self.service.propose('chat', self.repo, {**self.brief,'spec':{**self.spec,'acceptance':criteria}})
        legacy = self.service.propose('chat', self.repo, self.brief)
        self.assertEqual(legacy['spec']['acceptance'][0], self.command)
        updated = self.service.edit_draft('chat', self.repo, legacy['objective_id'], 1,
            {**self.brief,'spec':{**self.spec,'acceptance':[{**self.command,'type':'command'}, self.manual]}})
        self.assertTrue(updated['spec_ready'])

    def test_fully_passed_checks_require_a_current_human_decision(self):
        task = self.review()
        self.assertEqual([(r['type'],r['result']) for r in task['acceptance_results']],
                         [('command','passed'),('manual_review','pending')])
        with self.assertRaisesRegex(ValueError, 'MANUAL_REVIEWS_REQUIRED'):
            self.service.accept('chat', self.ident, 1)
        with self.assertRaisesRegex(ValueError, 'MANUAL_REVIEW_REQUIRES_HUMAN'):
            self.decide(task, actor='delegated-operator')
        signed = self.decide(task, comment='Opened and read.')
        self.assertEqual(len(self.decide(task, comment='Opened and read.')['manual_reviews']), 1)
        audit = signed['manual_reviews'][0]
        self.assertEqual((audit['actor'], audit['comment'], audit['verdict']), ('human','Opened and read.','passed'))
        self.assertGreater(audit['at'], 0)
        self.assertEqual(audit['artifact_sha256'], {self.report:task['artifacts'][0]['sha256']})
        with self.assertRaisesRegex(ValueError, 'MANUAL_REVIEW_STALE'):
            self.decide(task, 'changes_requested')
        accepted = self.service.accept('chat', self.ident, 1)
        self.assertEqual(accepted['completion']['manual_reviews'], [audit])
        self.assertEqual(accepted['completion']['artifacts'], task['artifacts'])
        self.assertTrue(self.service.preview_apply('chat', self.ident, 1)['ready'])

    def test_two_windows_cannot_publish_conflicting_decisions_from_one_view(self):
        task = self.review()
        def attempt(verdict):
            try:
                self.decide(task, verdict)
                return 'saved'
            except ValueError as error:
                return str(error)
        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(list(pool.map(attempt, ['passed','changes_requested'])), ['saved','MANUAL_REVIEW_STALE'])
        self.assertEqual(len(self.service.snapshot('chat',self.ident)['manual_reviews']), 1)

    def test_requested_changes_reuse_feedback_and_leave_other_round_signatures_in_history(self):
        task = self.review()
        changes = self.decide(task, 'changes_requested', 'Please explain the final finding.')
        verdict = changes['acceptance_results'][-1]
        with self.assertRaisesRegex(ValueError, 'MANUAL_REVIEWS_REQUIRED'):
            self.service.accept('chat', self.ident, 1)
        started = self.service.revise_manual('chat', self.ident, 1, 'readability', verdict['review_token'])
        self.assertEqual(started['feedback'][-1]['text'], 'Please explain the final finding.')
        self.assertEqual(started['feedback'][-1]['manual_review']['decision_id'], verdict['evidence']['id'])
        self.assertEqual(started['round_history'][0]['manual_reviews'], changes['manual_reviews'])
        self.assertEqual(started['native_session'], 'same-session')
        updated = self.finish(2, '# Findings\nA concrete example.', 0)
        self.assertEqual(updated['acceptance_results'][-1]['result'], 'pending')
        with self.assertRaisesRegex(ValueError, 'MANUAL_REVIEW_STALE'):
            self.service.decide_manual('chat', self.ident, 2, 'readability', verdict['review_token'], 'passed')
        signed = self.decide(updated)
        self.assertEqual(len(signed['manual_reviews']), 2)
        self.assertEqual(self.service.accept('chat',self.ident,2)['status'], 'ACCEPTED')

    def test_missing_artifact_allows_correction_but_not_signoff_and_failed_command_blocks_accept(self):
        task = self.review(content=None)
        self.assertFalse(task['artifacts'][0]['available'])
        with self.assertRaisesRegex(ValueError, 'ARTIFACT_REQUIRED'):
            self.decide(task)
        changes = self.decide(task, 'changes_requested')
        started = self.service.revise_manual('chat',self.ident,1,'readability',changes['acceptance_results'][-1]['review_token'])
        self.assertIn(self.manual['expected'], started['feedback'][-1]['text'])
        self.decide(self.finish(2, '# Report', 1))
        with self.assertRaisesRegex(ValueError, 'CHECKS_REQUIRED'):
            self.service.accept('chat',self.ident,2)

    def test_manual_only_goal_can_apply_after_human_acceptance(self):
        self.spec['acceptance'] = [copy.deepcopy(self.manual)]
        self.brief['allowed_commands'] = []
        task = self.review()
        self.decide(task)
        self.service.accept('chat',self.ident,1)
        plan = self.service.preview_apply('chat',self.ident,1)
        applied = self.service.apply('chat', self.ident, 1, plan['token'])
        self.assertEqual(applied['integration']['status'], 'APPLIED')
        self.assertEqual((self.repo / self.report).read_text(), '# Findings\n')

    def test_manual_request_for_more_scope_preserves_first_verdict_until_human_approval(self):
        original = self.review()
        first = self.decide(original, 'changes_requested', 'Create `extra.py`.')
        row = first['acceptance_results'][-1]
        pending = self.service.revise_manual('chat', self.ident, 1, row['id'], row['review_token'])
        self.assertEqual(pending['status'], 'WAITING_SCOPE_APPROVAL')
        self.assertEqual(pending['scope_request']['manual_review']['decision_id'], row['evidence']['id'])
        self.assertEqual(len(self.started), 1)
        rejected = self.service.decide_scope('chat', self.ident, 1, pending['scope_request']['id'], False)
        self.assertEqual(rejected['acceptance_results'][-1], row)
        self.assertEqual(rejected['artifacts'], original['artifacts'])
        again = self.service.revise_manual('chat', self.ident, 1, row['id'], row['review_token'])
        next_round = self.service.decide_scope('chat', self.ident, 1, again['scope_request']['id'], True)
        self.assertEqual(next_round['native_session'], first['native_session'])
        self.assertEqual(next_round['feedback'][-1]['manual_review']['decision_id'], row['evidence']['id'])

    def test_reverification_after_a_candidate_edit_invalidates_manual_acceptance(self):
        import os
        if os.getenv('WISP_OFFLINE_INTEGRATION') != '1':
            self.skipTest('explicit offline Linux check sandbox opt-in')
        from wisp_test_core import verification
        initial = self.review()
        signed = self.decide(initial)
        old = initial['artifacts'][0]
        (self.service.candidate(self.ident) / self.report).write_text('# New findings\n')
        self.assertEqual(self.service.open_artifact('chat',self.ident,1,self.report,old['sha256'])['content'], '# Findings\n')
        with self.assertRaisesRegex(ValueError, 'CANDIDATE_CHANGED'):
            self.service.accept('chat',self.ident,1)
        self.service.verify_launch = lambda task: verification.run_verification(self.service, self.ident, task['approval_version'])
        preview = self.service.preview_verify('chat',self.ident,1)
        updated = self.service.verify('chat',self.ident,1,preview['token'])
        self.assertEqual(updated['verification']['status'], 'PASSED')
        self.assertEqual(updated['acceptance_results'][-1]['result'], 'pending')
        self.assertNotEqual(updated['artifacts'][0]['sha256'], old['sha256'])
        with self.assertRaisesRegex(ValueError, 'MANUAL_REVIEW_STALE'):
            self.decide(signed)
        with self.assertRaisesRegex(ValueError, 'MANUAL_REVIEWS_REQUIRED'):
            self.service.accept('chat',self.ident,1)
        self.decide(updated)
        self.assertEqual(self.service.accept('chat',self.ident,1)['status'], 'ACCEPTED')

    def test_png_review_feedback_targets_the_detached_output_without_granting_source_writes(self):
        import base64
        from test_goal_artifacts import png
        path = 'reports/result.png'
        self.manual['artifact_paths'] = [path]
        self.spec['artifacts'].append({'path':path,'label':'Screen'})
        proposal = self.service.propose('chat',self.repo,self.brief)
        self.ident = proposal['objective_id']
        self.service.lock_goal('chat',self.ident,1)
        self.service.tool(self.ident,1,{'action':'publish_image','path':path,'content':base64.b64encode(png()).decode()})
        task = self.finish(1, '# Diagram', 0)
        changed = self.decide(task, 'changes_requested', 'Update `reports/result.png` with a larger title.')
        row = changed['acceptance_results'][-1]
        started = self.service.revise_manual('chat',self.ident,1,row['id'],row['review_token'])
        self.assertEqual(started['status'],'RUNNING')
        self.assertNotIn(path, started['allowed_paths'])
        with self.assertRaisesRegex(ValueError, 'WRITE_NOT_ALLOWED'):
            self.service.tool(self.ident, 2, {'action':'edit','path':path,'content':'not a source file'})

    def test_detached_png_only_goal_finishes_without_reading_or_applying_project_files(self):
        import base64
        from test_goal_artifacts import png
        path = 'review/screen.png'
        self.spec['acceptance'] = [{**self.manual, 'artifact_paths':[path]}]
        self.spec['artifacts'] = [{'path':path, 'label':'Preview'}]
        self.brief.update(allowed_paths=[], read_paths=[], allowed_commands=[])
        task = self.service.propose('chat',self.repo,self.brief)
        self.assertTrue(task['spec_ready'])
        self.ident = task['objective_id']
        self.service.lock_goal('chat',self.ident,1)
        self.assertEqual(list(self.service.candidate(self.ident).iterdir()), [])
        self.service.tool(self.ident,1,{'action':'publish_image','path':path,'content':base64.b64encode(png()).decode()})
        task = self.finish(1,None,0)
        self.decide(task)
        accepted = self.service.accept('chat',self.ident,1)
        self.assertEqual(accepted['status'],'ACCEPTED')
        self.assertFalse(accepted['completion']['source_apply_required'])
        self.assertEqual(accepted['execution_state'],{'kind':'finished','waiting_for':None})
        self.assertEqual(accepted['changes'],[])
        self.assertEqual([p.name for p in self.repo.iterdir()],['check.py'])
        self.assertEqual(self.service.open_artifact('chat',self.ident,1,path,accepted['artifacts'][0]['sha256'])['encoding'],'base64')

    def test_manual_only_reverification_refreshes_artifact_without_model_or_synthetic_checks(self):
        from wisp_test_core import verification
        self.spec['acceptance'] = [self.manual]
        self.brief['allowed_commands'] = []
        first = self.review()
        self.decide(first)
        (self.service.candidate(self.ident) / self.report).write_text('New edition\n')
        self.service.verify_launch = lambda t: verification.run_verification(self.service, self.ident, 1)
        preview = self.service.preview_verify('chat',self.ident,1)
        self.assertEqual(preview['commands'],[])
        updated = self.service.verify('chat',self.ident,1,preview['token'])
        self.assertEqual(updated['checks'],[])
        self.assertEqual(updated['verification']['model_requests'],0)
        self.assertEqual(updated['acceptance_results'][0]['result'],'pending')
        self.assertNotEqual(updated['artifacts'][0]['sha256'], first['artifacts'][0]['sha256'])
        self.decide(updated)
        self.assertEqual(self.service.accept('chat',self.ident,1)['status'],'ACCEPTED')
