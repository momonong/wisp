"""A sealed conversation reply drives real isolated team cards with fake providers."""
import hashlib
import importlib
import json
import time
import unittest

import test_team_development as setup


class QueueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        setup.TeamTests.setUpClass()

    def setUp(self):
        self.c = c = setup.TeamTests('test_one_goal_plans_in_dependency_order_repairs_and_rechecks')
        c.setUp()
        self.addCleanup(c.doCleanups)
        self.queue = importlib.import_module(c.api.name + '.goal_queue')
        self.source = dict(kind='delegated-operator', session_id='chat',
                           authorizing_thread_id='user-thread', authorization_reference='Approved one hour')
        self.selection = dict(primary=str(c.repo), references=[])
        for name in ('alpha', 'bravo'):
            (c.repo/(name+'.py')).write_text('value=0\n')
            (c.repo/('test_'+name+'.py')).write_text(
                'import unittest, '+name+'\nclass Case(unittest.TestCase):\n'
                '    def test_value(self):\n        self.assertEqual('+name+'.value,1)\n')
        self.objectives = ['只改 alpha。修正值', '只改 alpha。再次修正', '只改 bravo。修正值']
        self.sent = []
        self.ready = True
        c.team._dispatch.side_effect = self.dispatch
        c.core.executor.execute_check.side_effect = self.check

    def dispatch(self, task, job, name, principal, prompt, store, transport):
        data = json.loads(prompt.split('\n', 1)[1])
        self.sent.append((name, job))
        if 'writable' in data:
            return json.dumps(dict(steps=[dict(path=data['writable'][0], goal='修正值')])), {}
        path, = data['write_only_these']
        if path.startswith('test_alpha'):
            raise TimeoutError()
        content = 'regression\n' if path.startswith('test_') else 'value=1\n'
        return json.dumps(dict(edits=[dict(path=path, content=content)], checks=data['run_checks'])), {}

    def check(self, directory, argv, seconds, **kwargs):
        regression = any(p.read_text() == 'regression\n' for p in directory.glob('*.py'))
        success = not regression or any(p.read_text() == 'value=1\n' for p in directory.glob('*.py'))
        result = '' if success else 'FAIL: test_value\nAssertionError: wrong value\n'
        return dict(exit_code=0 if success else 1, stderr=result+f'Ran {2 if regression else 1} tests in 0.001s\n', stdout='')

    def execute(self, *, sha=None, permit=lambda t: True, **kw):
        raw = json.dumps(kw or {'objectives':self.objectives})
        receipt = dict(prompt_id=1, reply_id=2, started=time.time()-3,
                       reply_sha=sha or hashlib.sha256(raw.encode()).hexdigest())
        return self.queue.run(self.c.service, 'chat', raw, receipt, self.source, self.selection,
                              guard=lambda: self.ready, permit=permit)

    def test_unknown_holds_conflicts_and_continues_independent_goal(self):
        self.c.remaining.update(codex=.2, gemini=.95)
        rows = self.execute()
        self.assertEqual([e['state'] for e in rows], ['TERMINATION_UNKNOWN','overlap','REVIEW'], rows)
        first, last = [self.c.service.store.load(r['id']) for r in (rows[0], rows[-1])]
        self.assertEqual(first['requests'][-1]['status'], 'unknown')
        self.assertTrue(self.c.service.public(last)['team_verified'])
        self.assertEqual(len(self.sent), 5)
        self.assertEqual(len(set(job for _,job in self.sent)), 5)
        self.assertEqual({name for name,_ in self.sent}, {'gemini','codex'})
        self.assertEqual((self.c.repo/'bravo.py').read_text(), 'value=0\n')
        self.assertEqual(last['source'], self.source)
        with self.assertRaises(ValueError):
            self.execute()
        self.assertEqual(len(self.sent), 5)

    def test_bad_scope_does_not_consume_a_request_or_stop_next_goal(self):
        rows = self.execute(objectives=['只改 nonexistent。修正值', self.objectives[-1]])
        self.assertEqual([r['state'] for r in rows], ['scope_blocked', 'REVIEW'], rows)
        self.assertEqual(len(self.sent), 3)

    def test_no_approval_by_model_no_reordered_or_duplicate_inputs(self):
        for args in [dict(sha='f'*64), dict(objectives=self.objectives, actor='human'),
                     dict(objectives=['x','x']), dict(objectives=[{}])]:
            with self.assertRaises(ValueError):
                self.execute(**args)
        self.assertFalse(self.sent)

    def test_guard_and_permit_are_mandatory(self):
        self.ready = False
        self.assertEqual(self.execute()[0]['state'], 'stopped')
        self.assertFalse(self.sent)

    def test_no_send_if_scope_is_denied(self):
        rows = self.execute(permit=lambda t: False)
        self.assertTrue(rows)
        self.assertFalse(self.sent)

    def test_expired_turn_and_expired_dispatch_cannot_start_work(self):
        from unittest.mock import patch
        with patch.object(self.queue.time, 'time', return_value=10_000):
            with self.assertRaises(ValueError):
                self.queue.run(self.c.service, 'chat', '{"objectives":["x"]}',
                               dict(prompt_id=1, reply_id=2, started=6000,
                                    reply_sha=hashlib.sha256(b'{"objectives":["x"]}').hexdigest()),
                               self.source, self.selection, guard=lambda:True, permit=lambda t:True)
        service = self.c.service
        original = service.commit_request
        def expire(ident, version, job):
            service.store.update(ident, lambda t:t['_team_auth'].update(until=time.time()-1))
            original(ident, version, job)
        with patch.object(service, 'commit_request', side_effect=expire):
            rows = self.execute(objectives=[self.objectives[0]])
        self.assertEqual(rows[0]['state'], 'FAILED')
        self.assertFalse(self.sent)

    def test_explicit_cancellation_stops_the_batch(self):
        def cancel(t, *args):
            self.c.service.cancel('chat', t['objective_id'], 1)
            raise TimeoutError()
        self.c.team._dispatch.side_effect = cancel
        rows = self.execute()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['state'], 'TERMINATION_UNKNOWN')
        self.assertTrue(self.c.service.store.load(rows[0]['id'])['cancel_requested'])

    def test_both_subscriptions_required(self):
        self.c.remaining['gemini'] = 0
        rows = self.execute()
        self.assertEqual(rows[0]['state'],'quota_blocked')
        self.assertFalse(self.sent)
