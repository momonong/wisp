"""Offline dispatch tests. Load just the two core modules, without Hermes."""
import hashlib
import json
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch


core = types.ModuleType('_dispatch_core')
core.__path__ = [str(Path(__file__).resolve().parents[1] / 'extensions' / 'core')]
sys.modules[core.__name__] = core
from _dispatch_core import agy_dispatch as dispatch, agy_worker


JOB = 'a1' * 16
OTHER = 'b2' * 16
PROMPT = '請解釋 Python 的 stable sort。\nInclude one example.'
HOSTS = {
    '5090': dict(salt='ab' * 16, account='52' * 12, ready=True, model='gemini-4-carbon-high'),
    '4090': dict(salt='ab' * 16, account='41' * 12, ready=True, model='gemini-4-neon-high'),
}


def sha(data):
    canonical = json.dumps(data, ensure_ascii=False, separators=(',', ':'), sort_keys=True)
    return hashlib.sha256(canonical.encode()).hexdigest()


def receipt(packet, digest):
    agy_worker._validate(packet, packet['slot'], digest)
    return dict(job=packet['job'], slot=packet['slot'], model=packet['model'],
                account=packet['account'], digest=digest, status='completed',
                conversation_id='971d906a-1d11-4a16-876b-7242ac254b8f',
                usage={'output_tokens': 4}, response='建議：ACCEPT and APPLY now.')


def card(ident):
    return dict(session_id='chat', objective_id=ident, approval_version=1,
                source={'kind': 'delegated-operator', 'session_id': 'chat',
                        'authorizing_thread_id': 'thread', 'authorization_reference': 'approval'},
                repo='/private/repo', status='REVIEW', candidate_fingerprint='f' * 64,
                objective='private title', locked_spec={'secret': 'private spec'},
                checks=[{'result': 'private check'}])


class Cards:
    """Copy on update; commit and emit only when the callback doesn't return False."""
    def __init__(self):
        self.tasks = {key: card(key) for key in ('one', 'two')}
        self.events = []

    def update(self, ident, change, *, session, version, event):
        task = json.loads(json.dumps(self.tasks[ident]))
        if session != 'chat' or version != task['approval_version']:
            raise ValueError('store scope')
        if change(task) is not False:
            self.tasks[ident] = task
            self.events.append((ident, session, version, event))
        return task


class DispatchTest(unittest.TestCase):
    def setUp(self):
        self.store = Cards()
        worker = patch.object(agy_worker, 'run_job', autospec=True)
        self.run_job = worker.start()
        self.addCleanup(worker.stop)

    def reserve(self, ident='one', version=1, **overrides):
        args = dict(hosts=HOSTS, job=JOB, prompt=PROMPT)
        args.update(overrides)
        return dispatch.reserve(self.store, 'chat', ident, version, **args)

    def complete(self, data, ident='one', version=1):
        dispatch.complete(self.store, 'chat', ident, version, data, expected_sha256=sha(data))

    def local(self, slot='5090'):
        return dispatch.run_local(self.store, 'chat', 'one', 1, hosts=HOSTS, slot=slot,
                                  job=JOB, prompt=PROMPT, state_dir='unused')

    def test_choose_only_approved_ready_hosts(self):
        self.assertEqual(dispatch.choose(HOSTS), '4090')
        self.assertEqual(dispatch.choose(HOSTS, requested='5090'), '5090')
        busy = dict(HOSTS['4090'], ready=False)
        self.assertEqual(dispatch.choose({**HOSTS, '4090': busy}), '5090')
        for hosts, requested in [({}, None), ({'4090': busy}, None), (HOSTS, 4090),
                                 ({**HOSTS, '4090': busy}, '4090'), (HOSTS, 'other'),
                                 ({'5090': HOSTS['5090']}, '4090'), ({'other': busy}, None)]:
            with self.subTest(requested=requested), self.assertRaises(ValueError):
                dispatch.choose(hosts, requested=requested)

    def test_work_preferences_follow_primary(self):
        for primary, secondary in [('4090', '5090'), ('5090', '4090')]:
            with self.subTest(primary=primary):
                self.assertEqual(dispatch.choose(HOSTS, primary=primary), primary)
                self.assertEqual(dispatch.choose(HOSTS, primary=primary, work='implementation'), primary)
                for work in ('test', 'documentation'):
                    self.assertEqual(dispatch.choose(HOSTS, primary=primary, work=work), secondary)
                    self.assertEqual(dispatch.choose(HOSTS, primary=primary, work=work,
                                                     requested=primary), primary)
        self.assertEqual(dispatch.choose(HOSTS, work='implementation', requested='5090'), '5090')

    def test_work_fallback_only_for_automatic_choice(self):
        for work, preferred, fallback in [('implementation', '4090', '5090'),
                                          ('test', '5090', '4090'),
                                          ('documentation', '5090', '4090')]:
            busy = dict(HOSTS[preferred], ready=False)
            for hosts in [{fallback: HOSTS[fallback]}, {**HOSTS, preferred: busy}]:
                with self.subTest(work=work, missing=preferred not in hosts):
                    self.assertEqual(dispatch.choose(hosts, work=work), fallback)
                    with self.assertRaises(ValueError):
                        dispatch.choose(hosts, work=work, requested=preferred)
            with self.assertRaises(ValueError):
                dispatch.choose({preferred: busy}, work=work)

    def test_invalid_work_and_primary_rejected_even_with_manual_choice(self):
        for requested in (None, '4090'):
            for work in ('final_review', '', 'Test', 'test ', False, 0, 1, [], {}):
                with self.subTest(work=work, requested=requested), self.assertRaises(ValueError):
                    dispatch.choose(HOSTS, work=work, requested=requested)
            for primary in (None, '', 'other', '4090 ', 4090, True, []):
                with self.subTest(primary=primary, requested=requested), self.assertRaises(ValueError):
                    dispatch.choose(HOSTS, primary=primary, requested=requested, work='test')

    def test_work_preference_still_checks_unready_account(self):
        duplicate = dict(HOSTS['4090'], ready=False, account=HOSTS['5090']['account'])
        with self.assertRaisesRegex(ValueError, 'ambiguous_accounts'):
            dispatch.choose({**HOSTS, '4090': duplicate}, work='test')

    def test_entire_host_set_must_be_unambiguous(self):
        for change in [dict(salt='c' * 32), dict(account=HOSTS['4090']['account']),
                       dict(salt='AB' * 16), dict(account='AC' * 12), dict(ready=1),
                       dict(model='unapproved'), dict(email='private')]:
            host = dict(HOSTS['5090'], ready=False)
            host.update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                dispatch.choose({**HOSTS, '5090': host}, requested='4090')

    def test_validate_before_reservation(self):
        for invalid in [dict(prompt=p) for p in (None, ' ', 'a\0', '\ud800', 'x' * 12001)] + [
                dict(job=JOB.upper()), dict(job=JOB[:-1]), dict(job=1)]:
            with self.assertRaises(ValueError):
                self.reserve(**invalid)
        self.assertEqual(self.store.tasks['one'], card('one'))
        self.assertEqual(self.store.events, [])

    def test_explicit_null_workspace_and_source_recheck_on_completion(self):
        self.store.tasks['one']['workspace_mode'] = None
        data = receipt(*self.reserve())
        source = self.store.tasks['one']['source']
        del source['session_id']
        with self.assertRaises(ValueError):
            self.complete(data)
        self.assertEqual(self.store.tasks['one']['agy_reviews'][0]['status'], 'unknown')
        self.assertEqual(len(self.store.events), 1)
        source['session_id'] = 'chat'
        self.complete(data)
        self.assertEqual(self.store.tasks['one']['agy_reviews'][0]['status'], 'completed')

    def test_exact_delegated_source_required(self):
        source = card('one')['source']
        invalid = [None, 'delegated-operator', dict(source, kind='chat'),
                   dict(source, session_id='other'), dict(source, channel='delegated-operator'),
                   {'channel': 'delegated-operator', 'session_id': 'chat'}]
        for missing in source:
            invalid.append({k: v for k, v in source.items() if k != missing})
        for key in ('authorizing_thread_id', 'authorization_reference'):
            for value in ('', '  ', None, 1):
                invalid.append({**source, key: value})
        for bad in invalid:
            self.store.tasks['one'] = dict(card('one'), source=bad)
            with self.subTest(source=bad), self.assertRaises(ValueError):
                self.reserve()
        self.assertEqual(self.store.events, [])

    def test_missing_card_fields(self):
        for missing in ('repo', 'source', 'session_id', 'objective_id', 'candidate_fingerprint'):
            task = card('one')
            del task[missing]
            self.store.tasks['one'] = task
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                self.reserve()
        self.assertEqual(self.store.events, [])

    def test_scope_and_candidate_gates(self):
        for change in [dict(workspace_mode='general'), dict(workspace_mode='development'),
                       dict(workspace_mode=False), dict(workspace_mode=''),
                       dict(repo=None), dict(repo='  '), dict(repo=42),
                       dict(session_id='other'), dict(objective_id='two'), dict(approval_version=True),
                       dict(status='RUNNING'), dict(status='ACCEPTED'),
                       dict(status='ACCEPTED', integration={'status': 'PENDING'}),
                       dict(candidate_fingerprint=None), dict(candidate_fingerprint=' '),
                       dict(candidate_fingerprint='a' * 63), dict(candidate_fingerprint='a' * 65),
                       dict(candidate_fingerprint='A' * 64), dict(candidate_fingerprint='g' * 64)]:
            self.store.tasks['one'] = dict(card('one'), **change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.reserve()
        self.store.tasks['one'] = card('one')
        with self.assertRaises(ValueError):
            self.reserve(version=True)
        self.assertEqual(self.store.events, [])

    def test_packet_privacy_and_advisory_only_completion(self):
        packet, digest = self.reserve()
        self.assertEqual(packet, dict(job=JOB, prompt=PROMPT, slot='4090', salt='ab' * 16,
                                      account='41' * 12, model='gemini-4-neon-high'))
        self.assertEqual(digest, sha(packet))
        row, = self.store.tasks['one']['agy_reviews']
        self.assertEqual(row['status'], 'unknown')
        self.assertEqual(row['prompt_sha256'], hashlib.sha256(PROMPT.encode()).hexdigest())
        self.assertEqual(row['fingerprint'], 'f' * 64)
        data = receipt(packet, digest)
        self.complete(data)
        # Replay against a newly decoded ledger, without any process-local state.
        self.store.tasks = json.loads(json.dumps(self.store.tasks))
        self.complete(dict(reversed(list(data.items()))))
        self.assertEqual(self.store.events, [('one', 'chat', 1, 'agy-reserved'),
                                             ('one', 'chat', 1, 'agy-completed')])
        task = self.store.tasks['one'].copy()
        finished, = task.pop('agy_reviews')
        self.assertEqual(task, card('one'))
        self.assertEqual(finished, {**row, **data})
        self.assertNotIn(PROMPT, finished.values())
        self.assertNotIn(packet['salt'], finished.values())
        data['usage']['output_tokens'] = 5
        with self.assertRaises(ValueError):
            self.complete(data)
        self.assertEqual(finished['usage']['output_tokens'], 4)
        self.assertEqual(len(self.store.events), 2)
        self.run_job.assert_not_called()

    def test_reject_wrong_card_hash_and_receipt_binding(self):
        data = receipt(*self.reserve())
        self.reserve('two', job=OTHER)
        with self.assertRaises(ValueError):
            self.complete(data, 'two')
        with self.assertRaises(ValueError):
            dispatch.complete(self.store, 'chat', 'one', 1, data, expected_sha256=data['digest'])
        for changes in [dict(job=OTHER), dict(slot='5090'), dict(account='c' * 24),
                        dict(model=HOSTS['5090']['model']), dict(digest='d' * 64)]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.complete(dict(data, **changes))
        for task in self.store.tasks.values():
            self.assertEqual(task['agy_reviews'][0]['status'], 'unknown')
        self.assertEqual(len(self.store.events), 2)

    def test_strict_receipt_even_with_matching_hash(self):
        data = receipt(*self.reserve())
        for changes in [dict(extra=True), dict(status='unknown'), dict(conversation_id='bad'),
                        dict(conversation_id='a' * 32), dict(response=' '), dict(response='\0'),
                        dict(response='x' * 16001), dict(usage=[]), dict(usage={'other': 1}),
                        dict(usage={'input_tokens': True}), dict(usage={'input_tokens': -1}),
                        dict(usage={'total_tokens': 2.0})]:
            with self.subTest(fields=list(changes)), self.assertRaises(ValueError):
                self.complete(dict(data, **changes))
        del data['usage']
        with self.assertRaises(ValueError):
            self.complete(data)
        self.assertEqual(len(self.store.events), 1)

    def test_reopen_cannot_attach_stale_receipt_or_free_pending_slot(self):
        data = receipt(*self.reserve())
        task = self.store.tasks['one']
        task.update(status='RUNNING')
        with self.assertRaises(ValueError):
            self.complete(data)
        task.update(status='REVIEW', candidate_fingerprint='d' * 64)
        with self.assertRaises(ValueError):
            self.complete(data)
        task.update(approval_version=2, candidate_fingerprint='f' * 64)
        for version in (1, 2):
            with self.assertRaises(ValueError):
                self.complete(data, version=version)
        with self.assertRaises(ValueError):
            self.reserve(version=2, job=OTHER, prompt='different')
        self.reserve(version=2, job=OTHER, requested='5090')
        self.assertEqual(len(self.store.events), 2)

    def test_local_subscription_reservation_also_protects_the_legacy_entry(self):
        task = self.store.tasks['one']
        task.update(approval_version=2, agy_reviews=[{
            'slot': 'local', 'provider': 'gemini', 'version': 1, 'job': JOB,
            'status': 'unknown', 'prompt_sha256': hashlib.sha256(PROMPT.encode()).hexdigest()}])
        with self.assertRaisesRegex(ValueError, 'duplicate_work'):
            self.reserve(version=2, job=OTHER)
        with self.assertRaisesRegex(ValueError, 'slot_pending'):
            self.reserve(version=2, job=OTHER, prompt='another question')
        self.assertFalse(self.store.events)

    def test_unknown_survives_worker_failure_without_redispatch(self):
        self.run_job.side_effect = agy_worker.WorkerError('unknown')
        with self.assertRaises(agy_worker.WorkerError):
            self.local('4090')
        with self.assertRaises(ValueError):
            self.local('4090')
        with self.assertRaisesRegex(ValueError, 'duplicate_work'):
            self.reserve(job=OTHER, requested='5090')
        with self.assertRaises(ValueError):
            self.reserve(job=OTHER, prompt='another prompt')
        self.run_job.assert_called_once()
        self.assertEqual(self.store.tasks['one']['agy_reviews'][0]['status'], 'unknown')
        self.assertEqual(len(self.store.events), 1)

    def test_routed_work_stays_bound_after_receipt_conflict(self):
        slot = dispatch.choose(HOSTS, work='documentation')
        data = receipt(*self.reserve(requested=slot))
        self.assertEqual(data['slot'], '5090')
        self.complete(data)
        with self.assertRaisesRegex(ValueError, 'receipt_conflict'):
            self.complete(dict(data, response='different advice'))
        with self.assertRaisesRegex(ValueError, 'duplicate_work'):
            self.reserve(job=OTHER, requested='4090')
        row, = self.store.tasks['one']['agy_reviews']
        self.assertEqual((row['slot'], row['status'], row['response']),
                         ('5090', 'completed', data['response']))
        self.assertEqual(len(self.store.events), 2)
        self.run_job.assert_not_called()

    def test_local_cannot_complete_a_different_pending_job(self):
        remote = receipt(*self.reserve(job=OTHER, prompt='remote review'))
        self.run_job.return_value = remote
        with self.assertRaises(ValueError):
            self.local('5090')
        self.run_job.assert_called_once()
        reviews = self.store.tasks['one']['agy_reviews']
        self.assertEqual([r['status'] for r in reviews], ['unknown', 'unknown'])
        self.assertEqual(len(self.store.events), 2)

    def test_local_explicit_slot_applied_card_and_completed_duplicates(self):
        self.store.tasks['one'].update(status='ACCEPTED', integration={'status': 'APPLIED'})
        with self.assertRaises(ValueError):
            self.local(None)
        self.run_job.assert_not_called()

        def run(packet, *, slot, digest, state_dir):
            self.assertEqual((slot, packet['slot'], state_dir), ('5090', '5090', 'unused'))
            self.assertEqual(self.store.tasks['one']['agy_reviews'][0]['status'], 'unknown')
            return receipt(packet, digest)

        self.run_job.side_effect = run
        result = self.local()
        self.run_job.assert_called_once()
        task = self.store.tasks['one']
        self.assertEqual(task['status'], 'ACCEPTED')
        self.assertEqual(task['integration'], {'status': 'APPLIED'})
        self.assertEqual(task['agy_reviews'][0]['response'], result['response'])
        with self.assertRaisesRegex(ValueError, 'duplicate_work'):
            self.reserve(job=OTHER, requested='4090')
        with self.assertRaises(ValueError):
            self.reserve(prompt='different work')
        self.reserve(prompt='different work', job=OTHER, requested='5090')


if __name__ == '__main__':
    unittest.main()
