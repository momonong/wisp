"""Offline goal dispatch. Only the agents are simulated."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wisp.experiments.dispatch import agents, demo, orca, routing, workflow


class RoutingTests(unittest.TestCase):
    def test_cli_batches_independent_trials_with_a_consistent_manual_override(self):
        manual = demo.scenarios('mobile', 'google-pro')
        self.assertEqual(manual, {'mobile': {'example': 'mobile', 'requested': 'google-pro'}})
        items = demo.scenarios('all', 'auto')
        self.assertIn('question', items['decision'])
        self.assertIn('memory', items)
        self.assertIn('mobile', items)
        self.assertEqual(items['manual']['requested'], 'google-pro')
        self.assertIn('unavailable', items)
        self.assertEqual(items['fallback']['exhausted'], 'codex-pro')

    def setUp(self):
        self.available = (
            routing.Resource('hermes-local', 'ready'),
            routing.Resource('codex-pro', 'ready'),
            routing.Resource('google-pro', 'ready'),
            routing.Resource('google-plus', 'inactive'),
        )
        self.permit = ('hermes-local', 'google-pro', 'google-plus', 'codex-pro')

    def choose(self, kind='review', **kw):
        return routing.choose(kind, self.available, kw.pop('permit', self.permit), **kw)

    def test_auto_by_work_and_available_subscription(self):
        self.assertEqual(self.choose('organize').route, 'hermes-local')
        self.assertEqual(self.choose('implement').route, 'codex-pro')
        self.assertEqual(self.choose().route, 'google-pro')
        self.available = tuple(replace(r, state='empty') if r.name == 'google-pro' else r
                               for r in self.available)
        choice = self.choose()
        self.assertEqual(choice.route, 'codex-pro')
        self.assertEqual(dict(choice.excluded)['google-plus'], 'inactive')

    def test_manual_is_binding_and_never_broadens_access(self):
        self.assertEqual(self.choose(requested='codex-pro').route, 'codex-pro')
        self.assertEqual(self.choose(requested='google-plus').reason, 'inactive')
        self.assertEqual(self.choose(requested='google-pro', permit=('codex-pro',)).reason, 'not-approved')
        for route in ('muse-personal', 'unknown', 'paid-api', ''):
            with self.subTest(route=route):
                self.assertIsNone(self.choose(requested=route, permit=(route,)).route)

    def test_data_stays_local_even_if_manual_or_local_offline(self):
        self.assertEqual(self.choose(local_only=True).route, 'hermes-local')
        self.assertIsNone(self.choose(local_only=True, requested='codex-pro').route)
        self.available = self.available[1:]
        self.assertIsNone(self.choose(local_only=True).route)

    def test_plus_can_be_selected_only_when_explicitly_active_and_permitted(self):
        self.available = (routing.Resource('google-pro', 'inactive'),
                          routing.Resource('google-plus', 'ready'), routing.Resource('codex-pro', 'empty'))
        self.assertEqual(self.choose('implement').route, 'google-plus')
        self.assertIsNone(self.choose('implement', permit=('codex-pro',)).route)
        self.assertEqual(self.choose('implement', requested='codex-pro').reason, 'empty')

    def test_no_account_switch_implicit_permission_or_unverified_quota(self):
        self.available = (routing.Resource('google-plus', 'unknown'),)
        self.assertIsNone(self.choose().route)
        self.assertIsNone(self.choose(permit=()).route)
        self.available = (routing.Resource('google-plus', 'ready'), routing.Resource('google-pro', 'ready'))
        self.assertIsNone(self.choose().route)
        self.assertIsNone(self.choose(requested='google-plus').route)
        self.assertIsNone(self.choose(kind='deploy').route)


class OrcaContractTests(unittest.TestCase):
    def setUp(self):
        self.target = orca.Target('4090', 'orca_session_id:lab', 'codex')
        self.admission = {'status': 'accepted', 'receipt': {
            'v': 1, 'kind': 'chat', 'requestId': 'req-1', 'delivery': 'admitted_queued',
            'orcaSessionId': 'orca_session_id:lab',
            'chat': {'sessionId': 'native', 'operationId': 'op-1',
                     'fingerprint': 'opaque', 'epoch': 'epoch-1', 'fence': 3}}}
        self.wait = {'status': 'done', 'requestId': 'req-1', 'orcaSessionId': 'orca_session_id:lab',
                     'turn': 'own', 'outcome': 'success'}
        self.read = {'orcaSessionId': 'orca_session_id:lab', 'agent': 'codex', 'state': 'done',
                     'kind': 'chat', 'source': 'chat', 'limited': False, 'entries': [
                         {'kind': 'message', 'role': 'user', 'text': 'scope:1'},
                         {'kind': 'message', 'role': 'assistant', 'text': 'candidate'}]}

    def test_admission_binds_chat_and_request_before_waiting(self):
        receipt = orca.admit(self.admission, self.target)
        self.assertEqual(receipt['requestId'], 'req-1')
        for change in ({'kind': 'terminal'}, {'orcaSessionId': 'other'}, {'requestId': ''},
                       {'chat': {}}, {'delivery': 'ok'}, {'v': 2}):
            with self.subTest(change=change), self.assertRaises(orca.Uncertain):
                orca.admit({'status': 'accepted', 'receipt': {**receipt, **change}}, self.target)
        with self.assertRaises(orca.Refused):
            orca.admit({'status': 'refused', 'code': 'off', 'message': 'no'}, self.target)

    def test_only_completed_own_turn_is_readable(self):
        self.assertEqual(orca.verdict(self.wait, self.target, 'req-1'), 'read')
        for change, result in [
                ({'status': 'timed_out', 'stage': 'queued'}, 'pending'),
                ({'status': 'timed_out', 'blockedOn': 'permission'}, 'decision'),
                ({'status': 'timed_out', 'blockedOn': 'question'}, 'decision'),
                ({'outcome': 'failure'}, 'failed'), ({'outcome': 'cancellation'}, 'failed'),
                ({'status': 'refused'}, 'failed')]:
            with self.subTest(change=change):
                self.assertEqual(orca.verdict({**self.wait, **change}, self.target, 'req-1'), result)
        for change in ({'status': 'fenced'}, {'status': 'unproven'}, {'turn': 'shared'},
                       {'requestId': 'req-2'}, {'orcaSessionId': 'other'}, {'outcome': 'unknown'}):
            with self.subTest(change=change), self.assertRaises(orca.Uncertain):
                orca.verdict({**self.wait, **change}, self.target, 'req-1')

    def test_read_cannot_borrow_another_reply(self):
        self.assertEqual(orca.answer(self.read, self.target, 'scope:1'), 'candidate')
        entries = self.read['entries']
        for change in ({'orcaSessionId': 'other'}, {'kind': 'terminal'}, {'agent': 'agy'},
                       {'source': 'transcript'}, {'limited': True}, {'state': 'working'},
                       {'entries': []}, {'entries': [entries[0], dict(entries[1], shortened=True)]},
                       {'entries': entries + [{'kind': 'approval', 'text': 'publish', 'pending': True}]},
                       {'entries': [dict(entries[0], text='scope:2'), entries[1]]}):
            with self.subTest(change=change), self.assertRaises(orca.Uncertain):
                orca.answer({**self.read, **change}, self.target, 'scope:1')


class TrialTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'mobile'

    def test_goal_uses_wisp_scope_and_preserves_hermes_conversation(self):
        trial = workflow.start(self.root)
        task = trial.card()
        self.assertEqual(task['status'], 'RUNNING')
        self.assertEqual(task['mode'], 'focused_goal')
        self.assertEqual(task['locked_version'], 1)
        self.assertEqual(task['source']['kind'], 'delegated-operator')
        self.assertEqual(task['provider'], 'hermes-openai-codex')
        self.assertEqual(task['allowed_paths'], ['result.json'])
        self.assertEqual(task['simulation']['route'], 'codex-pro')
        self.assertEqual(task['requests_used'], 0)
        self.assertIsNone(task['completion'])
        self.assertEqual(workflow.Trial(self.root).card()['objective_id'], task['objective_id'])
        with self.assertRaisesRegex(ValueError, 'WRITE_NOT_ALLOWED'):
            trial.service.tool(trial.ident, 1, {'action': 'edit', 'path': 'verify.py', 'content': ''})
        with self.assertRaises(FileExistsError):
            workflow.start(self.root)

    def test_core_question_blocks_only_its_own_goal(self):
        question = '要把私人對話交給雲端嗎？'
        a = workflow.start(self.root, question=question)
        b = workflow.start(self.root.with_name('memory'), example='memory')
        self.assertEqual(a.card()['status'], 'DRAFT')
        self.assertFalse(a.card()['spec_ready'])
        self.assertEqual(a.card()['spec']['questions'][0]['text'], question)
        self.assertEqual(a.card()['requests_used'], 0)
        self.assertFalse(Path(a.card()['candidate_directory']).exists())
        self.assertEqual(b.card()['status'], 'RUNNING')
        self.assertEqual(b.card()['simulation']['route'], 'hermes-local')

    def test_manual_only_and_private_only_apply_before_any_dispatch(self):
        no = workflow.start(self.root, example='memory', requested='google-pro')
        self.assertEqual(no.card()['status'], 'DRAFT')
        self.assertEqual(no.card()['simulation']['reason'], 'local-only')
        yes = workflow.start(self.root.with_name('manual'), requested='google-pro')
        self.assertEqual(yes.card()['simulation']['route'], 'google-pro')
        self.assertEqual(yes.card()['simulation']['reason'], 'manual')

    def test_false_success_corrected_in_same_task_only_after_check(self):
        trial = workflow.start(self.root)
        task = trial.run()
        self.assertEqual(task['status'], 'REVIEW')
        self.assertEqual(task['changes'], ['result.json'])
        self.assertEqual([r['status'] for r in task['requests']], ['completed', 'completed'])
        first, second = task['simulation']['attempts']
        self.assertEqual(first['check']['exit_code'], 1)
        self.assertEqual(first['check']['issues'], ['unknown'])
        self.assertEqual(second['check']['exit_code'], 0)
        self.assertEqual(second['check']['fingerprint'], task['candidate_fingerprint'])
        self.assertEqual(second['receipt']['orcaSessionId'], first['receipt']['orcaSessionId'])
        self.assertNotEqual(second['receipt']['requestId'], first['receipt']['requestId'])
        self.assertTrue(all(a['result'] == 'passed' for a in task['acceptance_results']))
        self.assertEqual([p['decision_actor'] for p in task['permissions']], ['delegated-operator'] * 2)
        self.assertIsNone(task['completion'])
        self.assertFalse(task.get('integration'))
        self.assertEqual((self.root / 'source/result.json').read_text(), '{}\n')
        actual = json.loads((Path(task['candidate_directory']) / 'result.json').read_text())
        self.assertEqual(actual['unknown'], {'compute': 'origin', 'action': 'lookup', 'label': '查詢原工作'})
        self.assertNotIn('error', actual['done'])
        resumed = workflow.Trial(self.root).run()
        self.assertEqual(resumed['requests'], task['requests'])
        self.assertEqual(resumed['native_session'], task['native_session'])

    def test_internal_task_stays_local_and_retains_superseded_decision(self):
        task = workflow.start(self.root, example='memory').run()
        self.assertEqual(task['status'], 'REVIEW')
        self.assertEqual(task['requests_used'], 1)
        self.assertNotIn('receipt', task['simulation']['attempts'][0])
        self.assertFalse((self.root / 'peer').exists())
        actual = json.loads((Path(task['candidate_directory']) / 'result.json').read_text())
        self.assertEqual(actual['entry']['source'], 'U2')
        self.assertEqual(actual['entry']['supersedes'], 'U1')
        self.assertEqual(actual['framework']['status'], '建議')
        self.assertEqual(actual['web']['source'], 'U3')

    def test_spent_budget_stops_instead_of_silently_accepting_or_retrying(self):
        task = workflow.start(self.root, limit=1).run()
        self.assertEqual(task['status'], 'FAILED')
        self.assertEqual(task['requests_used'], 1)
        self.assertEqual(task['checks'][0]['exit_code'], 1)
        self.assertEqual(task['error'], 'REQUEST_LIMIT')
        self.assertEqual(workflow.Trial(self.root).run()['requests_used'], 1)

    def test_timed_out_then_reopened_polls_same_request_and_repairs_once(self):
        trial = workflow.start(self.root)
        with patch.object(agents.Chat, 'wait', queued):
            for _ in range(2):
                task = workflow.Trial(self.root).run()
                self.assertEqual(task['status'], 'RUNNING')
                self.assertEqual(task['requests_used'], 1)
                self.assertEqual(task['requests'][0]['status'], 'inflight')
                self.assertEqual(task['simulation']['phase'], 'waiting')
                self.assertEqual(task['checks'], [])
        before = task['simulation']['attempts'][0]['receipt']
        current = workflow.Trial(self.root).run()
        self.assertEqual(current['status'], 'REVIEW')
        self.assertEqual(current['simulation']['attempts'][0]['receipt'], before)
        self.assertEqual(current['requests_used'], 2)
        self.assertEqual(len(list((self.root / 'peer').glob('*.json'))), 2)
        self.assertEqual(trial.card()['objective_id'], current['objective_id'])

    def test_two_workers_cannot_send_the_same_job(self):
        workflow.start(self.root)
        with ThreadPoolExecutor(max_workers=3) as pool:
            cards = list(pool.map(lambda _: workflow.Trial(self.root).run(), range(3)))
        self.assertEqual([t['status'] for t in cards], ['REVIEW'] * 3)
        self.assertEqual(len(list((self.root / 'peer').glob('*.json'))), 2)
        self.assertEqual(len({t['candidate_fingerprint'] for t in cards}), 1)

    def test_lost_ack_never_allows_new_request_or_new_charge(self):
        trial = workflow.start(self.root)
        send = agents.Chat.send

        def lost(peer, target, prompt):
            send(peer, target, prompt)
            raise TimeoutError('response lost')

        with patch.object(agents.Chat, 'send', lost):
            result = trial.run()
        self.assertEqual(result['status'], 'TERMINATION_UNKNOWN')
        self.assertEqual(result['requests'][0]['status'], 'unknown')
        self.assertEqual(workflow.Trial(self.root).run()['requests_used'], 1)
        self.assertEqual(len(list((self.root / 'peer').glob('*.json'))), 1)

    def test_unproven_or_foreign_turn_cannot_start_repair(self):
        for i, fault in enumerate(({'status': 'fenced'}, {'status': 'unproven'}, {'turn': 'shared'},
                                   {'orcaSessionId': 'not-this-chat'}, {'requestId': 'not-this-request'})):
            trial = workflow.start(self.root.with_name(str(i)))
            def wrong(peer, target, request_id):
                base = dict(requestId=request_id, orcaSessionId=target.session,
                            status='done', outcome='success', turn='own')
                return {**base, **fault}
            with self.subTest(fault=fault), patch.object(agents.Chat, 'wait', wrong):
                result = trial.run()
                self.assertEqual(result['status'], 'TERMINATION_UNKNOWN')
                self.assertEqual(result['requests_used'], 1)
                self.assertEqual(result['changes'], [])
                self.assertEqual(result['checks'], [])

    def test_question_from_agent_stops_without_approving(self):
        trial = workflow.start(self.root)
        def permission(peer, target, request_id):
            return {**queued(peer, target, request_id), 'blockedOn': 'permission'}
        with patch.object(agents.Chat, 'wait', permission):
            first = trial.run()
        self.assertEqual(first['simulation']['phase'], 'decision')
        second = workflow.Trial(self.root).run()
        self.assertEqual(second['simulation']['phase'], 'decision')
        self.assertEqual(second['permissions'], [])
        self.assertEqual(second['requests_used'], 1)

    def test_cancel_and_expiry_during_wait_do_not_repeat(self):
        for action in ('cancel', 'expire'):
            trial = workflow.start(self.root.with_name(action))
            with patch.object(agents.Chat, 'wait', queued):
                trial.run()
            if action == 'cancel':
                trial.service.cancel(workflow.SESSION, trial.ident, 1)
            else:
                trial.service.store.update(trial.ident, lambda t: t.update(deadline=0))
            task = trial.run()
            self.assertEqual(task['status'], 'TERMINATION_UNKNOWN')
            self.assertEqual(task['requests_used'], 1)
            self.assertEqual(task['checks'], [])

    def test_refusal_and_bad_output_do_not_touch_candidate_or_trigger_fallback(self):
        for mode in ('refusal', 'bad-path', 'text', 'other-host'):
            trial = workflow.start(self.root.with_name(mode))
            if mode == 'refusal':
                fail = patch.object(agents.Chat, 'send', return_value={'status': 'refused',
                                    'code': 'no', 'message': 'no admission'})
            elif mode == 'other-host':
                fail = patch.object(agents.Chat, 'host', 'other')
            else:
                doc = '{"path":"verify.py","content":{}}' if mode == 'bad-path' else 'Done!'
                fail = patch.object(agents, 'reply', return_value=doc)
            with self.subTest(mode=mode), fail:
                task = trial.run()
                self.assertEqual(task['status'], 'FAILED')
                self.assertEqual(task['requests_used'], 0 if mode == 'other-host' else 1)
                self.assertEqual(task['changes'], [])
                self.assertIsNone(task['completion'])


class RestartTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'trial'

    def test_restart_checks_approved_data_route_and_command_before_sending(self):
        changes = (
            lambda t: t['simulation'].update(route='google-pro'),
            lambda t: t['locked_spec']['fields'].update(boundary='可以對外公開'),
            lambda t: t['allowed_commands'][0].update(argv=['python3', 'changed.py']),
            lambda t: t['limits'].update(max_requests=31),
        )
        for i, alter in enumerate(changes):
            root = self.root.with_name(str(i))
            trial = workflow.start(root, example='memory')
            trial.service.store.update(trial.ident, alter)
            with self.subTest(change=i):
                card = workflow.Trial(root).run()
                self.assertEqual(card['status'], 'FAILED')
                self.assertEqual(card['error'], 'SCOPE_CHANGED')
                self.assertEqual(card['requests_used'], 0)
                self.assertFalse((root / 'peer').exists())

    def test_changed_dispatch_during_wait_preserves_uncertainty_without_switching(self):
        trial = workflow.start(self.root)
        first = trial.run(until_admitted=True)
        trial.service.store.update(trial.ident, lambda t: t['simulation'].update(route='google-pro'))
        last = workflow.Trial(self.root).run()
        self.assertEqual(last['status'], 'TERMINATION_UNKNOWN')
        self.assertEqual(last['requests'][0]['status'], 'unknown')
        self.assertEqual(last['requests'][0]['id'], first['requests'][0]['id'])
        self.assertEqual(len(list((self.root / 'peer').glob('*.json'))), 1)

    def test_unknown_result_does_not_turn_into_revision_after_epoch_change(self):
        trial = workflow.start(self.root)
        send = agents.Chat.send

        def moved(peer, target, prompt):
            result = send(peer, target, prompt)
            if '檢查失敗項目' in prompt:
                result['receipt']['chat']['epoch'] = 'different-conversation'
            return result

        with patch.object(agents.Chat, 'send', moved):
            card = trial.run()
        self.assertEqual(card['status'], 'TERMINATION_UNKNOWN')
        self.assertEqual([r['status'] for r in card['requests']], ['completed', 'unknown'])
        self.assertEqual(card['checks'][0]['exit_code'], 1)

    def test_sandbox_failure_is_not_a_retryable_content_failure(self):
        trial = workflow.start(self.root)
        error = {'exit_code': 1, 'stdout': '', 'stderr': 'sandbox unavailable'}
        with patch.object(workflow, 'execute_check', return_value=error):
            task = trial.run()
        self.assertEqual(task['status'], 'FAILED')
        self.assertEqual(task['error'], 'CHECK_INFRASTRUCTURE')
        self.assertEqual(task['requests_used'], 1)

    def test_starting_a_core_decision_does_not_imply_it_has_a_selected_provider(self):
        task = workflow.start(self.root, question='是否跨機傳輸？').run()
        self.assertEqual(task['status'], 'DRAFT')
        self.assertIsNone(task['simulation']['route'])
        self.assertEqual(task['simulation']['reason'], 'decision')
        self.assertEqual(task['requests_used'], 0)

    def test_invalid_reply_with_duplicate_actions_is_not_accepted_as_json(self):
        trial = workflow.start(self.root)
        reply = agents.reply

        def conflicting(prompt):
            return reply(prompt).replace('"action": "open"', '"action": "resubmit", "action": "open"')

        with patch.object(agents, 'reply', conflicting):
            task = trial.run()
        self.assertEqual(task['status'], 'FAILED')
        self.assertEqual(task['error'], 'OUTPUT_FORMAT')
        self.assertEqual(task['requests_used'], 1)
        self.assertEqual(task['changes'], [])

    def test_crash_after_remote_admission_before_local_ack_does_not_resend(self):
        trial = workflow.start(self.root)
        send = agents.Chat.send

        def crash(peer, target, prompt):
            send(peer, target, prompt)
            raise SystemExit(1)

        with patch.object(agents.Chat, 'send', crash), self.assertRaises(SystemExit):
            trial.run()
        task = workflow.Trial(self.root).run()
        self.assertEqual(task['status'], 'TERMINATION_UNKNOWN')
        self.assertEqual(task['requests_used'], 1)
        self.assertEqual(len(list((self.root / 'peer').glob('*.json'))), 1)

    def test_pending_check_can_only_resume_its_authorized_command(self):
        for changed in (True, False):
            root = self.root.with_name(str(changed))
            trial = workflow.start(root)
            with patch.object(trial.service, 'decide_check', side_effect=SystemExit), self.assertRaises(SystemExit):
                trial.run()
            self.assertEqual(trial.card()['status'], 'WAITING_APPROVAL')
            if changed:
                trial.service.store.update(trial.ident, lambda t: t['permissions'][-1].update(argv=['other']))
            reopened = workflow.Trial(root).run()
            if changed:
                self.assertEqual(reopened['status'], 'WAITING_APPROVAL')
                self.assertEqual(reopened['permissions'][0]['decision'], 'pending')
            else:
                self.assertEqual(reopened['status'], 'REVIEW')
                self.assertEqual(len(reopened['permissions']), 2)

    def test_reopening_after_check_does_not_approve_it_twice(self):
        trial = workflow.start(self.root)
        original = trial.service.record_check

        def crash(*args, **kwargs):
            original(*args, **kwargs)
            raise SystemExit

        with patch.object(trial.service, 'record_check', crash), self.assertRaises(SystemExit):
            trial.run()
        card = workflow.Trial(self.root).run()
        self.assertEqual(card['status'], 'REVIEW')
        self.assertEqual(len(card['permissions']), 2)
        self.assertEqual(len([e for e in card['events'] if e['kind'] == 'check-result']), 2)

    def test_replaced_candidate_is_not_overwritten_when_an_answer_arrives(self):
        trial = workflow.start(self.root)
        with patch.object(agents.Chat, 'wait', queued):
            pending = trial.run()
        path = Path(pending['candidate_directory']) / 'result.json'
        path.write_text('{"mine":true}')
        task = workflow.Trial(self.root).run()
        self.assertEqual(path.read_text(), '{"mine":true}')
        self.assertEqual(task['status'], 'FAILED')
        self.assertEqual(task['error'], 'CANDIDATE_CHANGED')
        self.assertEqual(task['requests_used'], 1)

    def test_edited_candidate_between_verification_and_settle_never_claims_success(self):
        trial = workflow.start(self.root, example='memory')
        with patch.object(trial.service, 'settle', side_effect=SystemExit), self.assertRaises(SystemExit):
            trial.run()
        path = Path(trial.card()['candidate_directory']) / 'result.json'
        path.write_text('{}')
        task = workflow.Trial(self.root).run()
        self.assertEqual(task['status'], 'FAILED')
        self.assertEqual(task['error'], 'CANDIDATE_CHANGED')
        self.assertEqual(task['requests_used'], 1)

    def test_only_summary_is_in_the_outgoing_brief(self):
        trial = workflow.start(self.root)
        trial.service.store.update(trial.ident, lambda t: t.update(private_note='PRIVATE-NOTE'))
        task = trial.run()
        messages = [json.loads(p.read_text())['entries'][0]['text']
                    for p in sorted((self.root / 'peer').glob('*.json'))]
        self.assertEqual(len(messages), 2)
        for message in messages:
            self.assertNotIn('PRIVATE-NOTE', message)
            self.assertNotIn(str(self.root), message)
            self.assertNotIn('verify.py', message)
            self.assertIn(task['objective'], message)
            self.assertIn('查詢原工作', message)
        self.assertNotEqual(messages[0], messages[1])
        self.assertIn('unknown', task['simulation']['attempts'][1]['feedback'])


@unittest.skipUnless(importlib.util.find_spec('hermes_state'), 'Hermes Python required')
class HermesTests(unittest.TestCase):
    def test_exhaustion_allows_pre_dispatch_selection_but_never_a_second_agent(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'fallback'
            result = demo.run_case(path, **demo.scenarios('all', 'auto')['fallback'])
            self.assertEqual(result['route'], 'google-pro')
            self.assertEqual(result['reason'], 'automatic')
            self.assertIn(['codex-pro', 'empty'], result['excluded'])
            self.assertEqual(result['status'], 'REVIEW')
            agents_used = {json.loads(p.read_text())['agent'] for p in (path / 'peer').glob('*.json')}
            self.assertEqual(agents_used, {'antigravity'})

    def test_manual_option_runs_authorized_chat_and_declines_inactive_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            chosen = demo.run_case(root / 'manual', requested='google-pro')
            self.assertEqual(chosen['status'], 'REVIEW')
            self.assertEqual(chosen['reason'], 'manual')
            self.assertEqual(chosen['route'], 'google-pro')
            self.assertEqual(chosen['agent'], 'antigravity')
            self.assertTrue(chosen['simulated'])
            held = demo.run_case(root / 'blocked', requested='google-plus')
            self.assertEqual(held['status'], 'DRAFT')
            self.assertEqual(held['attempts'], [])
            self.assertIn('未登入', held['message'])
            self.assertFalse((root / 'blocked/peer').exists())

    def test_reopen_in_fresh_process_binds_original_chat_and_candidate(self):
        with tempfile.TemporaryDirectory() as root:
            evidence = demo.run_case(Path(root) / 'trial')
            self.assertEqual(evidence['status'], 'REVIEW')
            self.assertEqual(evidence['project'], 'Wisp')
            self.assertEqual(evidence['session_id'], 'offline-dispatch')
            self.assertEqual(evidence['other_session'], 'SESSION_MISMATCH')
            self.assertEqual(evidence['messages'], 2)
            self.assertEqual(len(set(evidence['pids'])), 3)
            self.assertEqual(evidence['handoff']['first_request'], evidence['attempts'][0]['request'])
            self.assertEqual(evidence['handoff']['objective'], evidence['objective_id'])
            self.assertEqual(evidence['attempts'][1]['check']['fingerprint'], evidence['fingerprint'])
            self.assertEqual(evidence['check_on_reopen'], 0)
            self.assertTrue(evidence['source_unchanged'])
            self.assertIn('查詢原工作', evidence['message'])
            self.assertIn('原機', evidence['message'])
            self.assertNotIn('::wisp-task', evidence['message'])


def queued(peer, target, request_id):
    return {'requestId': request_id, 'orcaSessionId': target.session,
            'status': 'timed_out', 'stage': 'queued'}
