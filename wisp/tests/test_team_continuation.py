"""Exercise server-side continuation using only the original proposal's scope."""
import json
import os
import time
import unittest
from unittest.mock import patch

import test_team_development as setup


class WorkerExit(BaseException):
    pass


class Continuation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        setup.TeamTests.setUpClass()

    def setUp(self):
        self.c = c = setup.TeamTests('test_one_goal_plans_in_dependency_order_repairs_and_rechecks')
        c.setUp()
        self.addCleanup(c.doCleanups)
        self.team = c.team
        self.core = c.core

    def interrupt(self, uncertain=False):
        c = self.c
        c.goal()
        ident = c.scope['task_id']
        original = self.team._request

        def receive(*args, **kwargs):
            files = original(*args, **kwargs)
            raise WorkerExit()

        def dispatch(*args):
            if uncertain and len(c.calls) == 1:
                raise WorkerExit()
            return c.step(*args)

        self.team._dispatch.side_effect = dispatch
        with patch.object(self.team, '_request', side_effect=receive):
            approval = self.team.preview(c.service, 'chat', ident, 1)['confirmation']
            with self.assertRaises(WorkerExit):
                self.team.approve(c.service, 'chat', ident, 1, approval)
        c.service.terminated(ident, 1, confirmed=True)
        c.service = self.core.service.Service(c.service.root, launch=c.launch)
        self.team._dispatch.side_effect = c.step
        return ident

    def test_same_card_resumes_without_repeating_planner_or_first_worker(self):
        c = self.c
        self.interrupt()
        original = c.row()
        self.assertEqual(original['status'], 'PROCESS_TERMINATED')
        self.assertNotIn('_team_auth', c.service.public(original))
        self.assertEqual(c.calls, ['codex', 'codex'])
        self.assertEqual(c.request('resume').status_code, 200)
        last = c.row()
        self.assertEqual(last['status'], 'REVIEW', last.get('error'))
        self.assertTrue(c.service.public(last)['team_verified'])
        self.assertEqual([r['phase'] for r in last['requests']], ['plan', 'work', 'work', 'repair'])
        self.assertEqual(last['requests'][:2], original['requests'])
        self.assertEqual(last['limits'], original['limits'])
        self.assertEqual(last['requests_used'], 4)
        self.assertEqual(last['approval_version'], 1)
        self.assertEqual(c.request('resume').status_code, 409)
        self.assertEqual((c.repo/'a.py').read_text(), original['baseline']['a.py'])
        self.assertEqual(len(c.calls), 4)

    def test_inflight_never_returns_to_dispatch(self):
        c = self.c
        self.interrupt(uncertain=True)
        self.assertEqual(c.row()['status'], 'TERMINATION_UNKNOWN')
        self.assertEqual(c.request('resume').status_code, 409)
        self.assertEqual(len(c.calls), 1)
        self.assertEqual(c.row()['requests'][-1]['status'], 'inflight')

    def test_changed_source_or_candidate_stops_continuation(self):
        c = self.c
        self.interrupt()
        before = (c.repo/'a.py').read_text()
        (c.repo/'a.py').write_text('x=42\n')
        self.assertEqual(c.request('resume').status_code, 409)
        (c.repo/'a.py').write_text(before)
        (c.service.task_workspace(c.row())/'a.py').write_text('x=42\n')
        self.assertEqual(c.request('resume').status_code, 409)
        self.assertEqual(len(c.calls), 2)

    def test_no_extra_budget_and_no_approval_drift(self):
        c = self.c
        ident = self.interrupt()
        for change in (
            lambda t: t.update(seconds_used=t['limits']['max_seconds']),
            lambda t: t['limits'].update(max_requests=20),
            lambda t: t['requests'][1].update(status='unknown'),
            lambda t: t['_team_auth'].pop('progress'),
            lambda t: t['team']['parts'][0].update(patch='0'*64),
        ):
            before = c.row()
            c.service.store.update(ident, change)
            self.assertEqual(c.request('resume').status_code, 409)
            c.service.store.update(ident, lambda t: t.update(before))
            self.assertEqual(len(c.calls), 2)
        self.assertEqual(c.request('resume', version=2).status_code, 409)
        self.assertEqual(c.request('resume', session_id='other').status_code, 409)

    def test_quota_pause_can_continue_only_undispatched_work(self):
        c = self.c
        c.goal()

        def dispatch(*args):
            result = c.step(*args)
            if len(c.calls) == 2:
                c.remaining.update(codex=0, gemini=0)
            return result
        self.team._dispatch.side_effect = dispatch
        c.execute()
        stopped = c.row()
        self.assertEqual(stopped['error'], 'TEAM_NO_QUOTA')
        self.assertTrue(c.service.public(stopped)['team_can_resume'])
        self.assertNotIn('x=1', json.dumps(c.service.public(stopped)))
        c.remaining.update(gemini=.8)
        self.assertEqual(c.request('resume').status_code, 200)
        self.assertEqual(c.row()['status'], 'REVIEW')
        self.assertEqual(c.row()['requests'][:2], stopped['requests'])
        self.assertEqual(c.calls, ['codex', 'codex', 'gemini', 'gemini'])

    def test_quota_stop_during_repair_never_offers_a_pre_merge_checkpoint(self):
        c = self.c
        c.goal()

        def dispatch(*args):
            result = c.step(*args)
            if len(c.calls) == 3:
                c.remaining.update(codex=0, gemini=0)
            return result

        self.team._dispatch.side_effect = dispatch
        c.execute()
        stopped = c.row()
        self.assertEqual(stopped['error'], 'TEAM_NO_QUOTA')
        self.assertTrue(stopped['team']['repairs'])
        self.assertFalse(c.service.public(stopped)['team_can_resume'])
        c.remaining.update(gemini=.8)
        self.assertEqual(c.request('resume').status_code, 409)
        self.assertEqual(len(c.calls), 3)

    def test_explicit_cancellation_never_turns_into_a_resume(self):
        c = self.c
        c.goal()
        ident = c.scope['task_id']
        original = self.team._request

        def stopped(*args, **kwargs):
            original(*args, **kwargs)
            c.service.cancel('chat', ident, 1)
            raise WorkerExit()

        with patch.object(self.team, '_request', side_effect=stopped):
            confirmation = self.team.preview(c.service, 'chat', ident, 1)['confirmation']
            with self.assertRaises(WorkerExit):
                self.team.approve(c.service, 'chat', ident, 1, confirmation)
        c.service.terminated(ident, 1, confirmed=True)
        self.assertFalse(c.service.public(c.row())['team_can_resume'])
        self.assertEqual(c.request('resume').status_code, 409)
        self.assertEqual(len(c.calls), 2)

    def test_manual_brief_cannot_claim_the_extended_limit(self):
        c = self.c
        with self.assertRaisesRegex(ValueError, 'INVALID_LIMITS'):
            c.proposal(allowed_paths=['a.py', 'b.py', 'c.py', 'd.py', 'e.py'],
                       limits=dict(max_seconds=3600, max_requests=5))


    def test_six_modules_three_checks_one_review(self):
        c = self.c
        paths = ['alpha', 'bravo', 'charlie', 'delta', 'echo', 'foxtrot']
        for i, name in enumerate(paths):
            deps = '' if not i else f'import {paths[i-1]}\n'
            (c.repo/(name+'.py')).write_text(deps+'amount=0\n')
        for index in (0, 2, 4):
            left, right = paths[index:index+2]
            (c.repo/f'test_{left}.py').write_text(
                f'import unittest, {left}, {right}\nclass Pair(unittest.TestCase):\n'
                f'    def test_total(self): self.assertEqual({left}.amount+{right}.amount,2)\n')
        selected = {'primary': str(c.repo), 'references': []}
        brief = {k: c.brief[k] for k in ('provider', 'model', 'reasoning_effort')}
        brief.update(objective='修正金額 ' + ' '.join(paths), auto_develop=True)
        t = c.service.propose('chat', c.repo, brief, workspace_selection=selected)
        self.assertEqual(len(t['allowed_commands']), 3)
        self.assertGreater(t['limits']['max_seconds'], 1800)
        self.assertEqual(t['allowed_paths'][-6:], [p + '.py' for p in paths])
        c.scope = dict(session_id='chat', task_id=t['objective_id'], version=1)
        received = []
        clock = time.time

        def dispatch(task, job, name, principal, prompt, store, transport):
            data = json.loads(prompt.split('\n', 1)[1])
            c.calls.append(name)
            if 'writable' in data:
                return json.dumps({'steps': [dict(path=p+'.py', goal='金額設為一')
                                              for p in reversed(paths)]}), {}
            path, = data['write_only_these']
            if received:
                self.assertIn('amount=1', data['files'][received[-1]])
            received.append(path)
            if len(received) == 2:
                c.remaining['codex'] = 0
            return json.dumps(dict(edits=[dict(path=path, old='amount=0', new='amount=1')],
                                   checks=data['run_checks'])), {}

        def check(directory, argv, seconds, **kwargs):
            c.commands.append(argv)
            if os.environ.get('WISP_OFFLINE_INTEGRATION'):
                return c.real_check(directory, argv, seconds, **kwargs)
            ok = all('amount=1' in (directory/(p+'.py')).read_text() for p in paths)
            return dict(exit_code=0 if ok else 1, stderr='Ran 1 test in 0.001s\n', stdout='')

        self.team._dispatch.side_effect = dispatch
        c.core.executor.execute_check.side_effect = check
        # Advance the clock between mock deliveries only. Real sandbox checks still run.
        with patch.object(time, 'time', side_effect=lambda: clock() + 350 * len(received)):
            self.assertEqual(c.execute().status_code, 200)
        last = c.row()
        self.assertEqual(last['status'], 'REVIEW', last.get('error'))
        self.assertEqual(received, [p+'.py' for p in paths])
        self.assertEqual(c.calls[3:], ['gemini'] * 4)
        self.assertEqual(last['requests_used'], 7)
        self.assertGreaterEqual(last['seconds_used'], 2100)
        self.assertEqual(len(last['team']['batches']), 6)
        self.assertTrue(c.service.public(last)['team_verified'])
        self.assertEqual(len(c.commands), 9)
        self.assertNotIn('_team_auth', c.service.public(last))


if __name__ == '__main__':
    unittest.main()
