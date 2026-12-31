"""One approval, two bounded workers, one original task with a combined check."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import os
import time
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_core import CORE


class TeamTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location('wisp_team_api', CORE/'dashboard/plugin_api.py')
        cls.api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.api)
        cls.core = sys.modules[cls.api.name]
        cls.team = cls.core.team_development
        app = FastAPI()
        app.include_router(cls.api.router)
        cls.app = app

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)/'repo'
        self.repo.mkdir()
        (self.repo/'a.py').write_text('x=0\n')
        (self.repo/'test.py').write_text('import a,b\nassert a.x+b.y==3\n')
        self.calls, self.commands = [], []
        self.remaining = dict(codex=.7, gemini=.9)
        self.account = dict(codex='one', gemini='two')
        self.service = self.core.service.Service(Path(tmp.name)/'store', launch=self.launch)
        self.api.get_service = lambda: self.service
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        self.brief = dict(objective='fix the sum', read_paths=['test.py'], allowed_paths=['a.py','b.py'],
                          allowed_commands=[{'id':'unit','argv':['python3','-B','test.py']}],
                          provider='hermes-openai-codex', model='gpt-6.3-astra', reasoning_effort='high')
        self.scope = self.proposal()
        self.real_check = self.core.executor.execute_check
        for obj, method, call in [(self.team.subscriptions,'_probe',self.quota),
                                  (self.team,'_dispatch',self.worker),
                                  (self.core.executor,'execute_check',self.check)]:
            hook = patch.object(obj, method, side_effect=call)
            hook.start()
            self.addCleanup(hook.stop)

    def proposal(self, **changes):
        task = self.service.propose('chat',self.repo,{**self.brief, **changes})
        return dict(session_id='chat',task_id=task['objective_id'],version=task['approval_version'])

    def quota(self, name, salt):
        now = int(time.time())
        return (dict(state='ready' if self.remaining[name] else 'exhausted',checked_at=now,
                     windows=[dict(seconds=18000,remaining=self.remaining[name],reset_at=now+900)]),
                self.account[name])

    def launch(self, task):
        self.team.run_team(self.service,task['objective_id'],task['approval_version'])

    def worker(self, task, job, name, principal, prompt, store, transport):
        self.calls.append(name)
        body = json.loads(prompt.split('\n',1)[1])
        self.assertNotIn(self.account[name]+'@',prompt)
        self.assertNotIn(str(self.repo),prompt)
        self.assertNotIn('chat',body)
        path, = body['write_only_these']
        if path == 'a.py':
            edits = [{'path':path,'old':'x=0','new':'x=1'}]
        else:
            self.assertEqual(body['files']['a.py'],'x=1\n')
            edits = [{'path':path,'content':'y=2\n'}]
        return json.dumps(dict(edits=edits,checks=body['run_checks'])), {'total_tokens':3}

    def check(self, directory, argv, seconds, **kwargs):
        self.commands.append(argv)
        self.assertEqual((directory/'a.py').read_text(), 'x=1\n')
        self.assertEqual((directory/'b.py').read_text(), 'y=2\n')
        self.assertFalse(kwargs['cancelled']())
        return dict(exit_code=0)

    def request(self, name, **extra):
        return self.client.post('/subscriptions/team/'+name, json={**self.scope,**extra})

    def preview(self, requested=None):
        return self.request('preview', requested=requested).json()

    def execute(self, data=None):
        return self.request('approve', confirmation=(data or self.preview())['confirmation'])

    def row(self):
        return self.service.store.load(self.scope['task_id'])


    def goal(self):
        (self.repo/'a.py').write_text('x=0\n# 收據金額\n')
        (self.repo/'b.py').write_text('from a import x\ny=0\n# 收據金額\n')
        (self.repo/'test_amount.py').write_text(
            'import unittest, a, b\nclass Receipt(unittest.TestCase):\n'
            '    def test_sum(self):\n        self.assertEqual(a.x+b.y,3)\n')
        self.selected = {'primary':str(self.repo), 'references':[]}
        self.auto = {k:self.brief[k] for k in ('provider','model','reasoning_effort')}
        self.auto.update(objective='收據金額加總', auto_develop=True)
        task = self.service.propose('chat', self.repo, self.auto, workspace_selection=self.selected)
        self.scope = dict(session_id='chat', task_id=task['objective_id'], version=task['approval_version'])
        self.team._dispatch.side_effect = self.step
        self.core.executor.execute_check.side_effect = self.fixed_test
        return task

    def step(self, task, job, name, principal, prompt, store, transport):
        data = json.loads(prompt.split('\n', 1)[1])
        self.calls.append(name)
        if 'writable' in data:
            return json.dumps(dict(steps=[dict(path=p,goal='收據金額') for p in ['b.py','a.py']])), {}
        path, = data['write_only_these']
        repair = data.get('phase') == 'repair'
        if repair:
            self.assertEqual(data['failed_check']['id'], 'check_1')
            self.assertNotIn('PRIVATE', prompt)
        content = 'x=1\n' if path=='a.py' else ('y=2\n' if repair else 'y=1\n')
        return json.dumps(dict(edits=[dict(path=path,content=content)],checks=data['run_checks'])), {}

    def fixed_test(self, directory, argv, seconds, **kwargs):
        self.commands.append(list(argv))
        ok = (directory/'b.py').read_text() == 'y=2\n'
        result = '' if ok else 'FAIL: test_sum\nPRIVATE LOG\nAssertionError: sum\n'
        return dict(exit_code=0 if ok else 1, stderr=result+'Ran 1 test in 0.001s\n', stdout='')

    def test_one_goal_plans_in_dependency_order_repairs_and_rechecks(self):
        proposal = self.goal()
        self.assertEqual(proposal['allowed_paths'], ['test_amount_goal.py','a.py','b.py'])
        self.assertEqual(proposal['read_paths'], ['test_amount.py'])
        self.assertEqual(proposal['limits']['max_requests'], 6)
        self.assertEqual(proposal['project_plan']['dependencies']['b.py'], ['a.py'])
        self.assertEqual(self.calls, [])
        with self.assertRaisesRegex(ValueError,'PROJECT_TEAM_PREVIEW_REQUIRED'):
            self.service.approve('chat', self.scope['task_id'], 1)
        original = self.preview()
        response = self.execute(original)
        t = self.row()
        self.assertEqual(t['status'], 'REVIEW', (t.get('error'), response.status_code, self.calls))
        self.assertEqual(self.calls, ['codex','codex','gemini','gemini'])
        self.assertEqual([item['phase'] for item in t['requests']], ['plan','work','work','repair'])
        self.assertEqual(t['team']['baseline_checks'][0]['exit_code'], 1)
        repair, = t['team']['repairs']
        self.assertEqual(repair['state'], 'received')
        self.assertNotEqual(repair['before'], repair['after'])
        self.assertEqual(repair['after'], t['candidate_fingerprint'])
        self.assertEqual(repair['results'][0]['exit_code'], 1)
        self.assertEqual(t['checks'][0]['fingerprint'],repair['after'])
        self.assertTrue(self.service.public(t)['team_verified'])
        self.assertEqual(self.commands,[proposal['allowed_commands'][0]['argv']]*4)
        self.assertEqual((self.repo/'b.py').read_text(), t['baseline']['b.py'])
        self.assertNotIn('_team_auth',response.json())
        self.assertEqual(self.execute(original).status_code,409)
        self.assertEqual(len(self.calls),4)

    def test_reconcile_saved_work_then_continue_without_replaying_it(self):
        self.goal()
        class LostWorker(BaseException):
            pass
        self.account['gemini'] = 'b' * 24
        worker = self.team.agy_worker
        saved = []
        def interrupted(task, job, name, principal, prompt, store, transport):
            answer, _ = self.step(task, job, name, principal, prompt, store, transport)
            if name != 'gemini' or saved:
                return answer, {}
            packet = dict(job=job, slot='development', salt=task['_team_auth']['salt'],
                          account=principal, model=self.team.subscriptions.MODELS[name], prompt=prompt)
            raw = json.dumps(dict(status='SUCCESS', num_turns=1, usage={'total_tokens':7},
                                  conversation_id='12121212-1212-1212-1212-121212121212', response=answer))
            with patch.object(worker, '_call', return_value=raw), \
                    patch.object(worker, '_login', return_value=(principal, 'private@example.org')):
                saved.append(worker.run_job(packet, slot='development', state_dir=store.root/'agy-jobs',
                                            digest=self.team.agy_dispatch._digest(packet)))
            raise LostWorker()

        self.team._dispatch.side_effect = interrupted
        probe = ('agy', dict(account=self.account['gemini'], models=[self.team.subscriptions.MODELS['gemini']]))
        with patch.object(worker, '_inspect', return_value=probe):
            ident = self.scope['task_id']
            token = self.team.preview(self.service, 'chat', ident, 1)['confirmation']
            with self.assertRaises(LostWorker):
                self.team.approve(self.service, 'chat', ident, 1, token)
            owner = {'pid':72, 'start':103}
            running = self.service.store.update(ident, lambda t: t.update(worker=owner))
            child = type('Child', (), {'wait':lambda self:1})()
            self.core.executor.observe_owner_exit(self.service, running, child, owner)
            t = self.row()
            self.assertEqual(t['status'], 'TERMINATION_UNKNOWN')
            self.assertEqual(t['requests'][-1]['id'], saved[0]['job'])
            self.assertTrue(hasattr(self.team, 'reconcile_work'))
            args = (self.service, 'chat', self.scope['task_id'], 1)
            with self.assertRaises(ValueError):
                self.team.reconcile_work(*args, actor='delegated-operator')
            self.assertEqual(t, self.row())
            self.team.reconcile_work(*args, actor='human')
            self.assertEqual(self.row()['requests'][-1]['usage']['total_tokens'], 7)
            with self.assertRaises(ValueError):
                self.team.reconcile_work(*args, actor='human')
            importlib.import_module(self.api.name + '.team_resume').resume(*args)
        t = self.row()
        self.assertEqual(t['status'], 'REVIEW', t.get('error'))
        self.assertEqual([r['phase'] for r in t['requests']], ['plan','work','work','repair'])
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(t['requests'][2]['id'], saved[0]['job'])

    def test_bad_plan_replans_once_and_keeps_receipts_and_repair(self):
        self.goal()
        seen = []
        def broken(*args):
            prompt = args[4]
            if 'writable' in json.loads(prompt.split('\n', 1)[1]):
                seen.append(prompt)
                if len(seen) == 1:
                    return 'not json PRIVATE_BAD_ANSWER', {}
            return self.step(*args)
        self.team._dispatch.side_effect = broken
        self.execute()
        task = self.row()
        self.assertEqual(task['status'], 'REVIEW', task.get('error'))
        self.assertEqual(len(seen), 2)
        self.assertIn('invalid_json', seen[1])
        self.assertNotIn('PRIVATE_BAD_ANSWER', str(task) + seen[1])
        self.assertEqual([r['phase'] for r in task['requests']], ['plan','plan','work','work','repair'])
        self.assertEqual(task['requests_used'], 5)
        self.assertLessEqual(task['requests_used'], task['limits']['max_requests'])
        self.assertEqual(task['team']['plan_errors'][0]['job'], task['requests'][0]['id'])
        self.assertTrue(self.service.public(task)['team_verified'])

    def test_planner_retry_is_bounded_and_explains_the_rejection(self):
        self.goal()
        self.team._dispatch.side_effect = lambda *args: ('{"steps":[]}', {})
        self.execute()
        task = self.row()
        self.assertEqual(task['requests_used'], 2)
        self.assertEqual(task['status'], 'FAILED')
        self.assertEqual(task['team']['plan_error'], 'empty')
        summary = importlib.import_module(self.api.name + '.team_summary')
        self.assertIn('沒有列出', summary.brief(task))
        self.assertEqual(task['changes'], [])

    def test_unconfirmed_plan_is_not_a_bad_format_retry(self):
        self.goal()
        self.team._dispatch.side_effect = TimeoutError()
        self.execute()
        task = self.row()
        self.assertEqual(task['requests_used'], 1)
        self.assertEqual(task['requests'][0]['status'], 'unknown')
        self.assertNotIn('plan_errors', task['team'])

    def test_plan_may_not_add_work_or_write_the_test(self):
        self.goal()
        self.team._dispatch.side_effect = lambda *a: (json.dumps(
            {'steps':[dict(path='test_amount.py',goal='weaken test')]}), {})
        self.execute()
        t=self.row()
        self.assertEqual(t['error'],'TEAM_PLAN_INVALID')
        self.assertEqual(t['requests_used'],1)
        self.assertEqual(t['changes'],[])

    def test_repair_budget_covers_completed_invalid_json(self):
        self.goal()
        def step(*args):
            if len(self.calls)==1:
                self.calls.append(args[2])
                return 'not json',{}
            return self.step(*args)
        self.team._dispatch.side_effect=step
        self.execute()
        t=self.row()
        self.assertEqual(t['status'],'REVIEW', t.get('error'))
        self.assertEqual(t['requests_used'],5)
        self.assertEqual(len(t['team']['format_errors']),1)
        self.assertEqual(len(t['team']['repairs']),1)

    def test_no_repair_on_unknown(self):
        self.goal()
        def worker(*args):
            if len(self.calls)==2:
                raise TimeoutError('PRIVATE')
            return self.step(*args)
        self.team._dispatch.side_effect=worker
        self.execute()
        t=self.row()
        self.assertEqual(t['requests'][-1]['status'],'unknown')
        self.assertEqual(t['team']['state'],'unknown')
        self.assertEqual(t['requests_used'],3)
        self.assertEqual(t['changes'],[])
        self.assertEqual(len(self.commands),1)

    def test_cannot_inject_scope_or_reuse_a_stale_preview(self):
        self.goal()
        with self.assertRaisesRegex(ValueError,'PROJECT_AUTOMATIC_SCOPE'):
            self.service.propose('chat',self.repo,{**self.auto,'allowed_commands':[]},
                                 workspace_selection=self.selected)
        preview=self.preview()
        t=self.service.edit_draft('chat',self.repo,self.scope['task_id'],1,{'objective':'修正收據金額'})
        self.assertEqual(t['approval_version'],2)
        self.assertEqual(self.execute(preview).status_code,409)
        self.assertFalse(self.calls)

    def test_no_dispatch_if_zero_tests_were_discovered(self):
        self.goal()
        self.core.executor.execute_check.side_effect=lambda *a,**k: dict(exit_code=0,stderr='Ran 0 tests in 0.001s')
        self.execute()
        self.assertEqual(self.row()['error'],'TEAM_BASELINE_FAILED')
        self.assertFalse(self.calls)

    def test_cannot_dispatch_on_missing_import_or_accept_fewer_tests(self):
        self.goal()
        self.core.executor.execute_check.side_effect = lambda *a,**kw: dict(
            exit_code=1, stderr='ImportError: Failed to import test module: test_sum\nRan 1 test in 0s')
        self.execute()
        self.assertFalse(self.calls)
        self.assertEqual(self.row()['error'], 'TEAM_BASELINE_FAILED')

        self.goal()
        self.core.executor.execute_check.side_effect = [
            dict(exit_code=1, stderr='Ran 4 tests in 0s'),
            dict(exit_code=0, stderr='Ran 3 tests in 0s')]
        self.execute()
        self.assertEqual(self.row()['error'], 'TEAM_TEST_FAILED')
        self.assertFalse(self.service.public(self.row())['team_verified'])

    def test_invalid_scope_and_hidden_files_do_not_become_context(self):
        (self.repo/'.private.py').write_text('收據金額')
        (self.repo/'credentials.py').write_text('收據金額')
        (self.repo/'link.py').symlink_to(self.repo/'a.py')
        t=self.goal()
        self.assertEqual(t['project_plan']['indexed'],4)
        self.assertEqual(set(self.row()['baseline']),{'a.py','b.py','test_amount.py','test_amount_goal.py'})
        with self.assertRaisesRegex(ValueError,'PROJECT_TEST_REQUIRED'):
            self.service.propose('chat',self.repo,{**self.auto,'objective':'unmatchedword'},
                                 workspace_selection=self.selected)


    def test_goal_tool_from_conversation(self):
        self.goal()
        with patch.object(self.core.runtime,'current_workspace',return_value=self.selected), \
             patch.object(self.core,'get_service',return_value=self.service), \
             patch.object(self.core,'current_session',return_value='goal-chat'), \
             patch.object(self.core,'current_development_route',return_value=('hermes-openai-codex','gpt-6.3-astra','high')):
            result=json.loads(self.core.propose({'objective':'收據金額'}))
            self.assertIn('批准整批開發',result.get('next',''))
            self.assertNotIn('error',result)
            self.assertTrue(result['task']['team_available'])
            self.assertEqual(result['task']['project_plan']['checks'],['test_amount.py'])
            self.assertIn('::wisp-task',result['card'])
            self.assertFalse(self.calls)

    def test_plan_with_cycle_or_duplicate_selection_is_invalid(self):
        self.goal()
        t=self.row()
        for steps in [['a.py','a.py'],[],['secret.py']]:
            answer=json.dumps(dict(steps=[dict(path=p, goal='edit') for p in steps]))
            with self.assertRaisesRegex(ValueError,'TEAM_PLAN_INVALID'):
                self.team.goal_cycle.parse_plan(t,answer)
        t['project_plan']['dependencies']['a.py']=['b.py']
        answer=json.dumps(dict(steps=[dict(path=p,goal='edit') for p in t['allowed_paths']]))
        with self.assertRaisesRegex(ValueError,'TEAM_PLAN_INVALID'):
            self.team.goal_cycle.parse_plan(t,answer)

    def test_repair_limit_also_covers_final_recheck(self):
        self.goal()
        def never_green(directory,argv,seconds,**kwargs):
            result=self.fixed_test(directory,argv,seconds,**kwargs)
            result['exit_code']=int(len(self.commands)!=2)
            return result
        def more_changes(*args):
            answer, usage = self.step(*args)
            if len(self.calls)==5:
                answer=answer.replace('x=1','x=5')
            return answer, usage
        self.core.executor.execute_check.side_effect=never_green
        self.team._dispatch.side_effect=more_changes
        self.execute()
        t=self.row()
        self.assertEqual(t['requests_used'],5)
        self.assertEqual(t['status'],'FAILED')
        self.assertEqual(t['error'],'TEAM_TEST_FAILED')
        self.assertEqual(len(t['team']['repairs']),2)
        self.assertFalse(self.service.public(t)['team_verified'])
        self.assertNotIn('integration',t)


    def test_automatic_red_then_green_with_real_isolated_tests(self):
        if not os.environ.get('WISP_OFFLINE_INTEGRATION'):
            self.skipTest('requires the Linux test sandbox')
        self.goal()
        # Restore a green baseline and replan the same card. The model must
        # supply a failing test first and may not edit it to repair a failure.
        (self.repo/'test_amount.py').write_text(
            'import unittest, a, b\nclass Receipt(unittest.TestCase):\n'
            '    def test_x(self):\n        self.assertGreaterEqual(a.x,0)\n')
        task = self.service.edit_draft('chat', self.repo, self.scope['task_id'], 1,
                                       dict(objective='收據金額加總要等於三'))
        self.scope['version'] = task['approval_version']
        def run(*args, **kwargs):
            self.commands.append(args[1])
            return self.real_check(*args, **kwargs)
        self.core.executor.execute_check.side_effect=run
        def worker(*args):
            data = json.loads(args[4].split('\n',1)[1])
            if data.get('role') != 'test':
                return self.step(*args)
            self.calls.append(args[2])
            new = ('import unittest, a, b\nclass Total(unittest.TestCase):\n'
                   '    def test_three(self):\n        self.assertEqual(a.x+b.y,3)\n')
            return json.dumps({'edits':[dict(path=data['write_only_these'][0],content=new)],'checks':[]}), {}
        self.team._dispatch.side_effect=worker
        self.execute()
        t=self.row()
        self.assertEqual(t['status'],'REVIEW',(t.get('error'),self.calls,len(self.commands)))
        self.assertEqual(t['team']['regression']['original_count'],1)
        self.assertEqual(t['team']['regression']['count'],2)
        self.assertEqual(t['team']['regression']['test'],t['team']['parts'][0]['patch'])
        self.assertEqual(t['team']['repairs'][0]['paths'],['b.py'])
        self.assertEqual(len(self.commands),5)
        self.assertTrue(self.service.public(t)['team_verified'])
        self.assertFalse((self.repo/'test_amount_goal.py').exists())
        self.assertEqual(t['requests_used'],5)

    def test_no_implementation_if_new_check_does_not_expose_missing_behavior(self):
        self.goal()
        self.core.executor.execute_check.side_effect=lambda *a,**kw:dict(exit_code=0,stderr='Ran 1 test in 0s')
        self.execute()
        t=self.row()
        self.assertEqual(t['error'],'TEAM_REGRESSION_REQUIRED')
        self.assertEqual(t['requests_used'],2)
        self.assertEqual(t['changes'],[])


    def test_once_with_joint_check(self):
        plan = self.preview()
        self.assertEqual([v['service'] for v in plan['plan']],['codex','gemini'])
        self.assertEqual(self.calls,[])
        self.assertEqual(self.execute(plan).json()['status'],'REVIEW')
        t=self.row()
        self.assertEqual(t['team']['state'],'verified')
        self.assertEqual(self.calls,['codex','gemini'])
        self.assertEqual(self.commands,[['python3','-B','test.py']]*2)
        self.assertEqual(t['requests_used'],2)
        self.assertEqual(t['permissions'],[])
        self.assertEqual(t['checks'][0]['fingerprint'],t['candidate_fingerprint'])
        self.assertEqual(t['team']['parts'][-1]['results'][0]['fingerprint'],t['candidate_fingerprint'])
        self.assertNotIn('_team_auth',self.service.public(t))
        self.assertEqual((self.repo/'a.py').read_text(),'x=0\n')
        self.assertFalse((self.repo/'b.py').exists())
        usage=self.core.model_ledger.summary(self.service.store,'chat')['subscriptions']['current_session']
        for name in ['codex','gemini']:
            self.assertEqual(usage[name]['worker_requests'],1)
            self.assertEqual(usage[name]['total_tokens'],3)
        self.assertEqual(self.execute(plan).status_code,409)
        self.assertEqual(self.calls,['codex','gemini'])

    def test_recheck_quota_only_before_dispatch(self):
        original=self.worker
        def after_first(*args):
            answer=original(*args)
            self.remaining['gemini']=0
            return answer
        self.team._dispatch.side_effect=after_first
        self.execute()
        self.assertEqual(self.calls,['codex','codex'])
        self.assertEqual(self.row()['status'],'REVIEW')

    def test_changed_identity_and_changed_card_block_confirmation(self):
        plan=self.preview()
        self.account['gemini']='different'
        self.assertEqual(self.execute(plan).status_code,409)
        self.account['gemini']='two'
        self.service.store.update(self.scope['task_id'],lambda t:t.update(objective='a different goal'))
        self.assertEqual(self.execute(plan).status_code,409)
        self.assertFalse(self.calls)
        self.assertEqual(self.row()['status'],'PROPOSED')

    def test_manual_quota_and_untrusted_outputs(self):
        plan=self.preview(requested='gemini')
        self.assertEqual([p['service'] for p in plan['plan']],['gemini']*2)
        self.remaining['gemini']=0
        self.assertEqual(self.execute(plan).status_code,409)
        self.assertFalse(self.calls)
        self.remaining['gemini']=.9
        self.team._dispatch.side_effect=lambda *a: (json.dumps(dict(edits=[
            dict(path='a.py',content='x=7'),dict(path='test.py',content='pass')],checks=[])),{})
        self.execute()
        self.assertEqual(self.row()['status'],'FAILED')
        self.assertEqual(self.row()['changes'],[])
        self.assertFalse(self.commands)

    def test_no_retry_after_unknown(self):
        self.team._dispatch.side_effect=TimeoutError('do not leak')
        plan=self.preview()
        self.execute(plan)
        self.assertEqual(self.row()['status'],'TERMINATION_UNKNOWN')
        self.assertEqual(self.execute(plan).status_code,409)
        self.team._dispatch.assert_called_once()
        self.assertEqual(self.row()['requests'][0]['status'],'unknown')
        self.assertNotIn('do not leak',json.dumps(self.row()))

    def test_failed_final_test_is_never_a_pass(self):
        self.core.executor.execute_check.side_effect=[dict(exit_code=0),dict(exit_code=1)]
        self.execute()
        self.assertEqual(self.row()['status'],'FAILED')
        self.assertEqual(self.row()['checks'][0]['exit_code'],1)
        self.assertFalse((self.repo/'b.py').exists())

    def test_private_input_and_wrong_session_never_reach_provider(self):
        self.scope=self.proposal(objective='bearer privatecredential')
        self.assertEqual(self.preview()['blocked'],'TEAM_PRIVATE_CONTENT')
        self.scope.update(session_id='wrong')
        self.assertIn('blocked',self.preview())
        self.team.subscriptions._probe.assert_not_called()

    def test_reject_additional_tools_and_supplied_commands(self):
        f=self.team.team_tools.changes
        for packet in [dict(edits=[dict(path='a.py',content='x=5')],checks=['unit','other']),
                       dict(edits=[dict(path='a.py',content='x=5')],checks=['unit'],argv=['whoami']),
                       dict(edits=[dict(path='../a.py',content='x=5')],checks=['unit'])]:
            with self.assertRaises(ValueError):
                f(json.dumps(packet),{'paths':['a.py']},{'a.py':'x=1'},['unit'])

    def test_recovered_service_counts_only_actual_assignments(self):
        self.remaining['codex']=.08
        def recover(*args):
            self.remaining['codex']=.7
            return self.worker(*args)
        self.team._dispatch.side_effect=recover
        plan=self.preview()
        self.assertEqual([p['service'] for p in plan['plan']],['gemini','gemini'])
        self.assertEqual(self.execute(plan).json()['status'],'REVIEW')
        self.assertEqual(self.calls,['gemini','codex'])

    def test_bound_focused_goal_and_summary_on_real_integration_schema(self):
        fields=dict(boundary='same project', scope='sum', approach='split into two modules')
        spec=dict(fields=fields,acceptance=[dict(command_id='unit',steps='check',expected='three')])
        self.scope=self.proposal(mode='focused_goal',spec=spec)
        self.assertTrue(self.service.public(self.row())['team_available'])
        self.assertEqual(self.execute().json()['status'],'REVIEW')
        sent=json.loads(self.team._dispatch.call_args.args[4].split('\n',1)[1])
        self.assertEqual(sent['specification'],fields)
        self.assertEqual(sent['expected'],['three'])
        row=self.row()
        self.assertEqual(row['locked_spec'],spec)
        self.assertIn('可檢閱',self.service.public(row)['team_summary'])
        ident=self.scope['task_id']
        accepted=self.service.accept('chat',ident,1)
        self.assertIn('尚未套回',accepted['team_summary'])
        preview=self.service.preview_apply('chat',ident,1)
        self.service.apply('chat',ident,1,preview['token'])
        self.assertIn('已套回專案',self.service.public(self.row())['team_summary'])
        self.assertEqual((self.repo/'b.py').read_text(),'y=2\n')

    def test_evidence_required_before_acceptance(self):
        self.execute()
        ident=self.scope['task_id']
        self.service.store.update(ident,lambda row:row['team']['parts'][-1].update(results=[]))
        with self.assertRaisesRegex(ValueError,'TEAM_EVIDENCE_REQUIRED'):
            self.service.accept('chat',ident,1)
        self.assertEqual(self.row()['status'],'REVIEW')

    def test_unquoted_credentials_or_home_paths_do_not_leave_workspace(self):
        for text in ['api_key='+'x'*16, 'password: '+'x'*11,'/home/example/project']:
            self.scope=self.proposal(objective=text)
            self.assertEqual(self.preview()['blocked'],'TEAM_PRIVATE_CONTENT')
        self.team.subscriptions._probe.assert_not_called()

    def test_switch_account_after_first_worker_never_exposes_the_source_to_it(self):
        def swap(*args):
            self.account['gemini']='unapproved'
            return self.worker(*args)
        self.team._dispatch.side_effect=swap
        self.assertEqual(self.execute().json()['status'],'REVIEW')
        self.assertEqual(self.calls,['codex','codex'])
        self.assertTrue(self.service.public(self.row())['team_verified'])

    def test_lost_quota_after_first_response_preserves_the_first_request(self):
        def exhausted(*args):
            self.remaining.update(codex=0,gemini=0)
            return self.worker(*args)
        self.team._dispatch.side_effect=exhausted
        self.assertEqual(self.execute().json()['status'],'FAILED')
        self.assertEqual(self.calls,['codex'])
        t=self.row()
        self.assertEqual(t['requests_used'],1)
        self.assertEqual(t['team']['parts'][0]['state'],'received')
        self.assertNotIn('job',t['team']['parts'][1])
        self.assertEqual(t['error'],'TEAM_NO_QUOTA')
        self.assertEqual(t['changes'],[])
        self.assertFalse(self.commands)

    def test_preview_expiry_or_attempt_to_add_provider_is_not_authorization(self):
        plan=self.preview(requested='codex')
        plan['confirmation']['services'].append('gemini')
        self.assertEqual(self.execute(plan).status_code,409)
        plan=self.preview()
        with patch.object(self.team.time,'time',return_value=plan['confirmation']['issued']+121):
            self.assertEqual(self.execute(plan).status_code,409)
        self.assertEqual(self.row()['status'],'PROPOSED')
        self.assertEqual(self.calls,[])

    def test_changed_original_file_during_approval_does_not_leave_the_host(self):
        plan=self.preview()
        (self.repo/'test.py').write_text('local edit\n')
        self.assertEqual(self.execute(plan).status_code,409)
        self.assertEqual(self.calls,[])
        self.assertEqual(self.row()['requests_used'],0)
        self.assertEqual((self.repo/'test.py').read_text(),'local edit\n')
