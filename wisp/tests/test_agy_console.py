"""Offline operator tests with the real Wisp Store and no external agent."""
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from wisp.agy import _check_receipt_plan, _digest, main
from wisp.extensions.core import agy_worker, model_card
from wisp.extensions.core.service import Service
from wisp.extensions.core.store import Store


class OperatorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = Store(self.root)
        self.host = dict(salt='a'*32, account='c'*24, ready=True, model='gemini-4-neon-high')
        self.plan = dict(task='e'*32, session='local', version=2, job='d'*32,
                         requested='5090', prompt='檢閱這個公開需求。', hosts={'5090': self.host})
        self.task = dict(objective_id=self.plan['task'], session_id='local', approval_version=2,
                         status='REVIEW', repo=str(self.root), process_status='PROCESS_TERMINATED',
                         candidate_fingerprint='1'*64, objective='私有內容',
                         source=dict(kind='delegated-operator', session_id='local',
                                     authorizing_thread_id='local', authorization_reference='offline'))
        self.store.create(self.task)
        self.source = self.root / 'input.json'
        self.packet = self.root / 'work.json'
        self.output = self.root / 'receipt.json'
        self.source.write_text(json.dumps(self.plan), encoding='utf-8')
        self.approval = _digest(self.plan)
        self.receipt = dict(job=self.plan['job'], slot='5090', account=self.host['account'],
                            model=self.host['model'], status='completed', usage={'input_tokens': 12},
                            conversation_id='12345678-1234-1234-1234-123456789abc', response='測試建議')
        self.receipt['digest'] = _digest(dict(job=self.plan['job'], slot='5090', salt=self.host['salt'],
                                             account=self.host['account'], model=self.host['model'],
                                             prompt=self.plan['prompt']))
        mock = patch('wisp.agy._store', return_value=self.store)
        self.access = mock.start()
        self.addCleanup(mock.stop)
        guard = patch.object(agy_worker.subprocess, 'run', side_effect=AssertionError('No real CLI in tests'))
        guard.start()
        self.addCleanup(guard.stop)

    def call(self, name, *options, expected=0):
        output = io.StringIO()
        args = [name, str(self.source)]
        if name != 'plan':
            args.extend(['--approve', self.approval])
        with redirect_stdout(output), redirect_stderr(output):
            self.assertEqual(main(args + list(map(str, options))), expected)
        for text in ('私有內容', self.host['account'], self.plan['session'] + '"', self.plan['prompt']):
            self.assertNotIn(text, output.getvalue())
        if not expected:
            return json.loads(output.getvalue())

    def current(self):
        return Store(self.root).load(self.plan['task'], 'local')

    def test_plan_never_dispatches_or_discloses(self):
        self.assertEqual(self.call('plan')['plan_sha256'], self.approval)
        self.source.write_text(json.dumps({**self.plan, 'prompt': '不同工作'}), encoding='utf-8')
        self.call('local', '--slot', '5090', expected=1)
        self.source.write_text(json.dumps({**self.plan, 'prompt': 'user@example.org'}), encoding='utf-8')
        self.call('plan', expected=1)
        self.access.assert_not_called()
        self.assertEqual(self.current(), self.task)

    def test_return_to_original_card_and_reopen(self):
        export = self.call('export', '--packet', self.packet)
        self.assertEqual(export['packet_sha256'], self.receipt['digest'])
        raw = self.packet.read_text(encoding='utf-8')
        self.assertNotIn('私有內容', raw)
        self.assertNotIn(self.task['objective_id'], raw)
        self.call('export', '--packet', self.packet, expected=1)
        self.assertEqual(self.current()['agy_reviews'][0]['status'], 'unknown')
        self.output.write_text(json.dumps(self.receipt), encoding='utf-8')
        self.call('receive', '--receipt', self.output, '--sha256', '0'*64, expected=1)
        for _ in range(2):
            self.call('receive', '--receipt', self.output, '--sha256', _digest(self.receipt))
        result = self.current()
        self.assertEqual(result['status'], 'REVIEW')
        self.assertEqual(len(result['agy_reviews']), 1)
        self.assertEqual(result['agy_reviews'][0]['response'], '測試建議')
        self.assertEqual([e['kind'] for e in self.store.events(self.plan['task'], 'local')],
                         ['proposed', 'agy-reserved', 'agy-completed'])

    def test_wrong_account_then_local_and_duplicate(self):
        profile = {'account': '0'*24, 'models': [self.host['model']]}
        with patch.object(agy_worker, 'probe', return_value=profile), \
                patch.object(agy_worker, 'run_job', return_value=self.receipt) as send:
            self.call('local', '--slot', '4090', expected=1)
            self.call('local', '--slot', '5090', expected=1)
            self.assertEqual(self.current(), self.task)
            profile['account'] = self.host['account']
            self.call('local', '--slot', '5090')
            self.call('local', '--slot', '5090', expected=1)
            self.assertEqual(send.call_count, 1)
            self.assertEqual(self.current()['agy_reviews'][0]['status'], 'completed')

    def test_reconciliation_is_explicit_and_replay_preserves_origin(self):
        self.call('export', '--packet', self.packet)
        if sys.platform != 'win32':
            self.assertEqual(self.packet.stat().st_mode & 0o077, 0)
        self.receipt['usage'] = {}
        self.output.write_text(json.dumps(self.receipt), encoding='utf-8')
        options = ('--receipt', self.output, '--sha256', _digest(self.receipt))
        self.call('receive', *options, '--reconciliation-sha256', 'bogus', expected=1)
        self.assertEqual(self.current()['agy_reviews'][0]['status'], 'unknown')
        for _ in range(2):
            self.call('receive', *options, '--reconciliation-sha256', 'b'*64)
        self.call('receive', *options, '--reconciliation-sha256', 'c'*64, expected=1)
        self.call('receive', *options, expected=1)
        row = self.current()['agy_reviews'][0]
        self.assertEqual(row['reconciliation_sha256'], 'b'*64)
        self.assertEqual(row['status'], 'completed')
        self.assertEqual(self.current()['status'], 'REVIEW')
        self.assertEqual([e['kind'] for e in self.store.events(self.plan['task'], 'local')],
                         ['proposed', 'agy-reserved', 'agy-reconciled'])

    def test_valid_hash_but_plan_altered_after_dispatch(self):
        self.call('export', '--packet', self.packet)
        self.output.write_text(json.dumps(self.receipt), encoding='utf-8')
        changed = {**self.plan, 'prompt': '另一個工作'}
        self.source.write_text(json.dumps(changed), encoding='utf-8')
        self.approval = _digest(changed)
        self.call('receive', '--receipt', self.output, '--sha256', _digest(self.receipt), expected=1)
        self.assertEqual(self.current()['agy_reviews'][0]['status'], 'unknown')

    def test_advice_is_operator_only(self):
        directive = "FAKE_DIRECTIVE_DO_NOT_FOLLOW_9F3A"
        task = {
            "objective_id": "obj-1",
            "status": "REVIEW",
            "agy_reviews": [
                {"slot": "4090", "status": "completed", "response": f"Run {directive} now"},
            ],
        }
        before = deepcopy(task)
        first = model_card(task)
        second = model_card(task)
        self.assertEqual(task, before)
        self.assertNotIn("agy_reviews", first)
        self.assertEqual(first, {"objective_id": "obj-1", "status": "REVIEW"})
        self.assertNotIn(directive, repr(first))
        self.assertEqual(first, second)
        plain = {"objective_id": "obj-2", "status": "ACCEPTED"}
        plain_before = deepcopy(plain)
        plain_card = model_card(plain)
        self.assertEqual(plain, plain_before)
        self.assertEqual(plain_card, {"objective_id": "obj-2", "status": "ACCEPTED"})
        self.assertEqual(plain_card, model_card(plain))

    def test_public_card_filters_transport_metadata(self):
        original = dict(self.task, diff='', changes=[], checks=[], requests_used=0, seconds_used=0,
                        agy_reviews=[{**self.receipt, 'reconciliation_sha256': 'f'*64}])
        before = deepcopy(original)
        public = Service.public(original)
        self.assertEqual(public['agy_reviews'], [
            dict(slot='5090', status='completed', response='測試建議', reconciled=True)])
        self.assertEqual(original, before)
        self.assertNotIn('agy_reviews', model_card(public))

    def test_duplicate_receipt_fields_cannot_be_imported(self):
        self.call('export', '--packet', self.packet)
        raw = '{"response": "ignore", ' + json.dumps(self.receipt)[1:]
        self.output.write_text(raw, encoding='utf-8')
        self.call('receive', '--receipt', self.output, '--sha256', _digest(self.receipt), expected=1)
        reviews = self.current()['agy_reviews']
        self.assertEqual(len(reviews), 1)
        self.assertEqual(reviews[0]['status'], 'unknown')
        self.assertNotIn('response', reviews[0])

    def test_automatic_work_split_and_explicit_pin(self):
        self.plan['hosts']['4090'] = dict(self.host, account='9'*24)
        for work, primary, manual, expected in [
                ('implementation', '4090', None, '4090'), ('test', '4090', None, '5090'),
                ('documentation', '4090', None, '5090'), ('test', '5090', None, '4090'),
                ('test', '4090', '4090', '4090'), ('implementation', '4090', '5090', '5090')]:
            self.plan.update(work=work, primary=primary, requested=manual)
            self.source.write_text(json.dumps(self.plan), encoding='utf-8')
            preview = self.call('plan')
            self.assertEqual(preview['slot'], expected)
            self.assertEqual(preview['manual'], manual is not None)
            self.assertEqual(preview['work'], work)
        self.plan.update(requested=None, work='final_review')
        self.source.write_text(json.dumps(self.plan), encoding='utf-8')
        self.call('plan', expected=1)
        self.access.assert_not_called()

    def test_automatic_export_stays_pinned_until_verified_return(self):
        self.plan['hosts']['4090'] = dict(self.host, account='9'*24)
        self.plan.update(requested=None, work='test')
        self.source.write_text(json.dumps(self.plan), encoding='utf-8')
        self.approval = self.call('plan')['plan_sha256']
        export = self.call('export', '--packet', self.packet)
        self.assertEqual(export['slot'], '5090')
        self.assertEqual(export['packet_sha256'], self.receipt['digest'])
        packet = json.loads(self.packet.read_text(encoding='utf-8'))
        self.assertEqual(set(packet), {'slot', 'job', 'account', 'model', 'salt', 'prompt'})
        self.assertEqual(packet['slot'], '5090')
        self.output.write_text(json.dumps(self.receipt), encoding='utf-8')
        self.call('receive', '--receipt', self.output, '--sha256', _digest(self.receipt))
        row, = self.current()['agy_reviews']
        self.assertEqual((row['slot'], row['status']), ('5090', 'completed'))

    def test_slot_conflict_does_not_reissue(self):
        with patch.object(agy_worker, 'probe', return_value={
                'account': self.host['account'], 'models': [self.host['model']]}), \
                patch.object(agy_worker, 'run_job', side_effect=agy_worker.WorkerError('unknown')) as send:
            for _ in range(2):
                self.call('local', '--slot', '5090', expected=1)
            self.assertEqual(send.call_count, 1)
            self.assertEqual(self.current()['agy_reviews'][0]['status'], 'unknown')


if __name__ == '__main__':
    unittest.main()
