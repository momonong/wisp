"""Model attempts use the task's normal budget, clock, cancellation and receipt ledger."""
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import Mock

from test_core import load_core


class ModelQueueTests(unittest.TestCase):
    def setUp(self):
        Service = load_core()
        from wisp_test_core.model_retry import dispatch_model
        self.dispatch = dispatch_model
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        repo = root / 'repo'
        repo.mkdir()
        (repo / 'app.py').write_text('pass\n')
        self.service = Service(root / 'state', launch=lambda task: None)
        proposed = self.service.propose('chat', repo, {
            'objective':'Test delivery', 'allowed_paths':['app.py'],
            'model':'fixture', 'provider':'hermes-openai-codex',
        })
        self.task = self.service.approve('chat', proposed['objective_id'], 1)
        self.wait = Mock(return_value=False)
        self.wire = {'body':{'instructions':'private prompt sentinel'}}

    def call(self, *responses):
        self.transport = Mock(side_effect=responses)
        return self.dispatch(self.service, self.task['objective_id'], 1, 'worker-id',
                             self.wire, self.transport, 'chat', self.wait)

    def task_state(self):
        return self.service.store.load(self.task['objective_id'])

    @staticmethod
    def refused(status=429, kind='rate_limit_exceeded', retry_after=None):
        return {'status':status, 'body':json.dumps({'error':{'code':kind,'message':'private error sentinel'}}),
                'headers':{'retry-after':retry_after} if retry_after is not None else {}}

    def test_rate_limit_retries_same_wire_and_accounts_each_attempt(self):
        ok = {'status':200, 'body':'done'}
        self.assertEqual(self.call(self.refused(), ok), ok)
        attempts = self.task_state()['requests']
        self.assertEqual([a['status'] for a in attempts], ['failed','completed'])
        self.assertNotEqual(attempts[0]['id'], attempts[1]['id'])
        self.assertEqual(attempts[0]['retry']['status'], 'dispatched')
        self.assertEqual(attempts[0]['retry']['request_id'], attempts[1]['id'])
        self.assertTrue(all(call.args[0] is self.wire for call in self.transport.call_args_list))
        self.assertNotIn('private', json.dumps(attempts))

    def test_delays_increase_for_explicit_provider_overload(self):
        problem = self.refused(503, 'server_is_overloaded')
        self.call(problem, problem, {'status':200})
        first, second = [c.args[0] for c in self.wait.call_args_list]
        self.assertGreater(second, first)
        self.assertEqual(self.task_state()['requests_used'], 3)

    def test_provider_retry_after_is_a_lower_bound(self):
        self.call(self.refused(retry_after='8'), {'status':200})
        self.assertGreaterEqual(self.wait.call_args.args[0], 7.98)

    def test_transport_retains_only_typed_retry_advice_for_refusals(self):
        from wisp_test_core.provider import responses_result
        for kind, retryable in [('rate_limit_exceeded', True), ('insufficient_quota', False)]:
            with self.subTest(kind=kind):
                refusal = self.refused(kind=kind, retry_after='1')
                result = responses_result(429, refusal['headers'], refusal['body'].encode())
                self.assertEqual(result['body'], '')
                self.assertIs(result['retryable'], retryable)
                self.assertNotIn('private', json.dumps(result))
                self.assertNotIn(kind, json.dumps(result))

    def test_persistent_rate_limit_stops_after_three_known_attempts(self):
        problem = self.refused()
        with self.assertRaisesRegex(ValueError, 'PROVIDER_REFUSED_429'):
            self.call(problem, problem, problem)
        self.assertEqual(self.transport.call_count,3)
        self.assertTrue(all(row['status']=='failed' for row in self.task_state()['requests']))

    def test_no_replay_for_quota_exhaustion_even_if_header_is_present(self):
        with self.assertRaisesRegex(ValueError,'PROVIDER_REFUSED_429'):
            self.call(self.refused(kind='insufficient_quota',retry_after='1'))
        self.wait.assert_not_called()

    def test_gateway_timeout_on_model_post_is_indeterminate(self):
        with self.assertRaisesRegex(ValueError,'PROVIDER_RESULT_UNKNOWN'):
            self.call({'status':504,'headers':{},'body':'Gateway Timeout'})
        self.assertEqual(self.task_state()['requests'][-1]['status'],'unknown')
        self.wait.assert_not_called()

    def test_unclassified_network_timeout_is_indeterminate(self):
        with self.assertRaisesRegex(ValueError, 'PROVIDER_RESULT_UNKNOWN'):
            self.call(TimeoutError('private error sentinel'))
        self.assertEqual(self.task_state()['requests'][-1]['status'],'unknown')
        self.wait.assert_not_called()

    def test_refused_connection_before_any_post_is_retried(self):
        self.call(ConnectionRefusedError(), {'status':200})
        self.assertEqual(self.transport.call_count,2)

    def test_cancel_during_backoff_never_sends_again(self):
        self.wait.return_value = True
        with self.assertRaisesRegex(ValueError,'CANCELLED'):
            self.call(self.refused(), {'status':200})
        self.assertEqual(self.transport.call_count,1)
        self.assertEqual(self.task_state()['requests'][0]['retry']['status'],'cancelled')

    def test_exhausted_budget_prevents_even_queueing_another_attempt(self):
        self.service.store.update(self.task['objective_id'],lambda task:task['limits'].update(max_requests=1))
        with self.assertRaisesRegex(ValueError,'REQUEST_LIMIT'):
            self.call(self.refused(), {'status':200})
        self.assertEqual(self.task_state()['requests_used'],1)
        self.wait.assert_not_called()

    def test_retry_after_beyond_the_deadline_is_not_shortened(self):
        with self.assertRaisesRegex(ValueError,'PROVIDER_REFUSED_429'):
            self.call(self.refused(retry_after='99999999'))
        self.assertEqual(self.transport.call_count,1)
        self.wait.assert_not_called()

    def test_invalid_provider_receipt_remains_unknown(self):
        for response in (None, {'status':'200'}, {'status':True}):
            with self.subTest(response=response):
                # Each indeterminate attempt belongs to its own session.
                if self.task_state()['requests']:
                    self.renew()
                with self.assertRaisesRegex(ValueError,'PROVIDER_RESULT_UNKNOWN'):
                    self.call(response)
                self.assertEqual(self.task_state()['requests'][-1]['status'],'unknown')

    def renew(self):
        old = self.task_state()
        self.task = self.service.propose('another-'+old['objective_id'],Path(old['repo']),{
            'objective':'separate receipt', 'allowed_paths':['app.py'],
            'model':'fixture', 'provider':'hermes-openai-codex',
        })
        self.task = self.service.approve(self.task['session_id'],self.task['objective_id'],1)

    def test_indeterminate_500_does_not_unlock_new_work(self):
        with self.assertRaisesRegex(ValueError,'PROVIDER_RESULT_UNKNOWN'):
            self.call({'status':500,'body':'Gateway error'})
        self.assertEqual(self.task_state()['requests'][-1]['status'],'unknown')

    def test_authenticated_transport_denial_never_retries(self):
        with self.assertRaisesRegex(ValueError,'PROVIDER_REFUSED_403'):
            self.call({'status':403,'body':'','headers':{'retry-after':'1'}})
        self.assertEqual(self.task_state()['requests'][-1]['status'],'failed')
        self.wait.assert_not_called()

    def test_old_worker_terminal_event_never_redispatches(self):
        def owner_stops(_delay):
            self.service.terminated(self.task['objective_id'],1,confirmed=False)
            return False
        self.wait.side_effect=owner_stops
        with self.assertRaisesRegex(ValueError,'NOT_RUNNING'):
            self.call(self.refused(),{'status':200})
        self.assertEqual(self.transport.call_count,1)
        self.assertEqual(self.task_state()['requests'][0]['retry']['status'],'cancelled')

    def test_user_cancel_is_durable_even_if_owner_has_not_woken(self):
        def user_cancels(_delay):
            self.service.cancel('chat',self.task['objective_id'],1)
            self.assertEqual(self.task_state()['requests'][0]['retry']['status'],'cancelled')
            return True
        self.wait.side_effect=user_cancels
        with self.assertRaisesRegex(ValueError,'CANCELLED'):
            self.call(self.refused(),{'status':200})
        self.assertEqual(self.transport.call_count,1)

    def test_non_numeric_retry_hint_on_generic_429_cannot_trigger_replay(self):
        with self.assertRaisesRegex(ValueError,'PROVIDER_REFUSED_429'):
            self.call({'status':429,'headers':{'retry-after':'an upstream page'},'body':'Busy'})
        self.wait.assert_not_called()

    def test_http_date_backoff_honors_requested_time(self):
        from wisp_test_core.model_retry import retry_delay
        self.assertEqual(retry_delay(1,'Wed, 21 Oct 2015 07:28:00 GMT',now=1445412470),10)

    def test_completed_sse_charges_only_one_slot_and_keeps_usage(self):
        transport=Mock(return_value={'status':200,'body':'data: {"type":"response.completed","response":{"usage":{"total_tokens":8}}}\n\n'})
        result=self.dispatch(self.service,self.task['objective_id'],1,'sse',self.wire,transport,'responses',self.wait)
        self.assertEqual(result['status'],200)
        self.assertEqual(self.task_state()['requests'][0]['usage'],{'total_tokens':8})
        self.wait.assert_not_called()

    def test_retry_claim_is_not_a_dispatched_model_request_until_commit(self):
        ident = self.task['objective_id']
        self.service.reserve_request(ident, 1, 'first')
        self.service.commit_request(ident, 1, 'first')
        self.service.finish_request(ident, 1, 'first', 'failed')
        self.service.store.update(ident, lambda task: task['requests'][0].update(
            retry={'request_id':'next','status':'queued','due_at':0,'attempt':2}))
        self.service.reserve_request(ident, 1, 'next', retry_of='first')
        self.assertEqual(self.task_state()['requests'][0]['retry']['status'],'reserved')
        self.service.cancel('chat',ident,1)
        records=self.task_state()['requests']
        self.assertEqual(records[0]['retry']['status'],'cancelled')
        self.assertEqual(records[1]['status'],'cancelled')
        with self.assertRaisesRegex(ValueError,'NOT_RUNNING'):
            self.service.commit_request(ident,1,'next')

    def test_real_worker_protocol_recovers_offer_without_restarting_worker(self):
        import sys
        from unittest.mock import patch
        from wisp_test_core.executor import run_task
        from wisp_test_core.provider import CodexTransport
        from types import SimpleNamespace

        program = """import json, sys
start = json.loads(sys.stdin.readline())
body = {'model':'fixture', 'input':'test'}
print(json.dumps({'kind':'model','id':'ask','data':{'url':'https://wisp.invalid/v1/responses','body':body}}), flush=True)
reply = json.loads(sys.stdin.readline())
assert reply['reply']=='ask' and reply['result']['status']==200
print(json.dumps({'kind':'settled','data':{'text':'finished','success':True,'native_session':'original'}}), flush=True)
"""
        refused = self.refused()
        accepted = b'data: {"type":"response.completed","response":{"usage":{"total_tokens":6}}}\n\n'
        provider = Mock(side_effect=[
            SimpleNamespace(status=429,headers={},body=refused['body'].encode()),
            SimpleNamespace(status=200,headers={},body=accepted)])
        runtime = {'bun':sys.executable,'sdk':'','worker':'fixture','protocol':'responses'}
        with patch('wisp_test_core.executor.require_support'), patch(
                'wisp_test_core.executor.worker_invocation',return_value=([sys.executable,'-c',program],{})):
            run_task(self.service,self.task['objective_id'],1,runtime,CodexTransport('fixture',request=provider))
        records=self.task_state()['requests']
        self.assertEqual([row['status'] for row in records],['failed','completed'])
        self.assertEqual(records[-1]['usage']['total_tokens'],6)
        self.assertEqual(self.task_state()['native_session'],'original')
        self.assertEqual(provider.call_count,2)


if __name__ == '__main__':
    unittest.main()
