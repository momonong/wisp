"""Run directly with Python 3.10+. All agy interactions are intercepted."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


source = Path(__file__).resolve().parents[1] / 'extensions' / 'core' / 'agy_worker.py'
spec = importlib.util.spec_from_file_location('agy_worker', source)
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)

SALT = 'ab' * 16
ACCOUNT = hashlib.sha256((SALT + '|user+dev@example.org').encode()).hexdigest()[:24]
MODEL = 'gemini-4-neon-high'
LOGIN = 'Logged in as User+Dev@Example.ORG\n'
MODELS_NOTICE = 'Fetching available models...\n'


def digest(packet):
    text = json.dumps(packet, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


class WorkerTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.state = self.root / 'state'
        self.packet = {'job': '12' * 16, 'slot': '4090', 'salt': SALT, 'account': ACCOUNT,
                       'model': MODEL, 'prompt': '--help "任務"\n請說明 a & b | c'}
        self.answer = {'status': 'SUCCESS', 'conversation_id': '81c05345-3fa3-494b-b01d-b267395838b7',
                       'num_turns': 1, 'response': '文字結果', 'permission_denials': [],
                       'usage': {'input_tokens': 2, 'output_tokens': 0, 'total_tokens': -1,
                                 'cached_tokens': True, 'cost': 33, 'debug': 'private'},
                       'debug': LOGIN, 'credential': 'private'}
        self.login = LOGIN
        self.models = 'Name  Details\nother-model ignored\n  ' + MODEL + '  High\ngemini-3.1-pro\n'
        self.prints = []
        self.exe = str(self.root / 'agy.exe')
        lookup = patch.object(worker.shutil, 'which', return_value=self.exe)
        lookup.start()
        self.addCleanup(lookup.stop)
        runner = patch.object(worker.subprocess, 'run', side_effect=self.cli)
        self.mock_run = runner.start()
        self.addCleanup(runner.stop)

    @property
    def record(self):
        return self.state / (self.packet['job'] + '.json')

    def cli(self, argv, **kwargs):
        args = argv[1:]
        if args == ['--version']:
            out = 'agy version 1.2.3\n'
        elif args == ['login', '--status']:
            out = self.login
        elif args == ['models']:
            out = self.models
        elif '--print' in args:
            self.prints.append(args)
            self.workdir = Path(kwargs['cwd'])
            self.files = list(self.workdir.iterdir())
            self.reservation = json.loads(self.record.read_text(encoding='utf-8'))
            return self.send(argv)
        else:
            self.fail('unexpected command')
        return subprocess.CompletedProcess(argv, 0, out, '')

    def send(self, argv):
        return subprocess.CompletedProcess(argv, 0, json.dumps(self.answer), '')

    def submit(self):
        return worker.run_job(self.packet, slot='4090', digest=digest(self.packet), state_dir=self.state)

    def test_probe(self):
        self.assertEqual(worker.probe(SALT), {'account': ACCOUNT, 'version': '1.2.3',
                                             'models': [MODEL, 'gemini-3.1-pro']})
        self.assertEqual([call.args[0] for call in self.mock_run.call_args_list], [
            [self.exe, '--version'], [self.exe, 'login', '--status'], [self.exe, 'models']])

    def test_probe_accepts_models_progress_line(self):
        def progress(argv, **kwargs):
            proc = self.cli(argv, **kwargs)
            if argv[1:] == ['models']:
                proc.stderr = MODELS_NOTICE
            return proc

        self.mock_run.side_effect = progress
        self.assertEqual(worker.probe(SALT)['models'], [MODEL, 'gemini-3.1-pro'])

    def test_models_notice_is_strictly_scoped(self):
        self.mock_run.side_effect = None
        cases = [
            (('models',), 1, MODELS_NOTICE),
            (('models',), 0, MODELS_NOTICE + 'Warning: incomplete list\n'),
            (('models',), 0, 'Permission denied\n' + MODELS_NOTICE),
            (('models',), 0, MODELS_NOTICE.rstrip()),
            (('models',), 0, MODELS_NOTICE + '\n'),
            (('models', '--extra'), 0, MODELS_NOTICE),
            (('login', '--status'), 0, MODELS_NOTICE),
            (('--version',), 0, MODELS_NOTICE),
        ]
        for args, code, stderr in cases:
            with self.subTest(args=args, code=code, stderr=stderr):
                self.mock_run.return_value = subprocess.CompletedProcess(
                    [self.exe, *args], code, self.models, stderr)
                with self.assertRaises(ValueError):
                    worker._call(self.exe, *args)

    def test_probe_fails_closed(self):
        with self.assertRaisesRegex(worker.WorkerError, '^invalid_salt$'):
            worker.probe('bad')
        self.mock_run.assert_not_called()
        for self.login in ('signed out', LOGIN + 'other@example.com', 'Not logged in: ' + LOGIN):
            with self.assertRaisesRegex(worker.WorkerError, '^probe_failed$'):
                worker.probe(SALT)
        self.login = LOGIN
        self.models = 'unavailable ' + MODEL
        with self.assertRaisesRegex(worker.WorkerError, '^probe_failed$'):
            worker.probe(SALT)

    def test_success_and_no_resubmission(self):
        receipt = self.submit()
        self.assertEqual(self.reservation['status'], 'unknown')
        self.assertNotIn('prompt', self.reservation)
        self.assertEqual(self.files, [])
        self.assertFalse(self.workdir.exists())
        self.assertEqual(receipt, {'job': self.packet['job'], 'slot': '4090', 'account': ACCOUNT,
                                   'model': MODEL, 'digest': digest(self.packet), 'status': 'completed',
                                   'conversation_id': self.answer['conversation_id'], 'response': '文字結果',
                                   'usage': {'input_tokens': 2, 'output_tokens': 0}})
        self.assertEqual(json.loads(self.record.read_text(encoding='utf-8')), receipt)
        for call in self.mock_run.call_args_list:
            self.assertIs(call.kwargs['shell'], False)
            self.assertEqual(call.kwargs['stdin'], subprocess.DEVNULL)
            self.assertTrue(0 < call.kwargs['timeout'] <= 240)
        self.assertEqual(self.mock_run.call_args.args[0], [self.exe, 'login', '--status'])
        args, = self.prints
        self.assertEqual(args[:-3], ['--no-server', '--sandbox',
                                     '--disable-slash-commands', '--model', MODEL, '--effort', 'high',
                                     '--print-timeout', '180s', '--output-format', 'json', '--settings'])
        self.assertEqual(json.loads(args[-3]), {'agentMode': 'plan', 'permissions': {'deny': [
            'command(*)', 'read_file(*)', 'write_file(*)', 'mcp(*)', 'read_url(*)',
            'execute_url(*)', 'download_url(*)']}})
        self.assertEqual(args[-2], '--print')
        self.assertIn('Do not use tools', args[-1])
        self.assertTrue(args[-1].endswith(self.packet['prompt']))
        with self.assertRaisesRegex(worker.WorkerError, '^duplicate_job$'):
            self.submit()
        self.assertEqual(len(self.prints), 1)


    def test_development_stays_within_card_deadline(self):
        self.packet['slot'] = 'development'
        def send(remaining):
            return worker.run_job(self.packet, slot='development', digest=digest(self.packet),
                                  state_dir=self.state, deadline=worker.time.time()+remaining)
        with self.assertRaisesRegex(worker.WorkerError, 'deadline'):
            send(15)
        self.assertFalse(self.prints)
        send(900)
        argv = self.prints[-1]
        self.assertEqual(argv[argv.index('--print-timeout')+1], '480s')
        self.packet['job'] = '73'*16
        send(100)
        argv = self.prints[-1]
        self.assertIn(argv[argv.index('--print-timeout')+1], ('69s', '70s'))

    def test_resume_only_a_matching_completed_development_job(self):
        self.packet['slot']='development'
        def send(previous=None):
            return worker.run_job(self.packet, slot='development', digest=digest(self.packet),
                                  state_dir=self.state, resume_job=previous)
        first=send()
        record=self.record
        self.packet['job']='34'*16
        for change in [dict(status='unknown'),dict(slot='other'),dict(account='other'),
                       dict(conversation_id='not-an-id')]:
            record.write_text(json.dumps({**first,**change}))
            with self.assertRaisesRegex(worker.WorkerError,'invalid_prior_receipt'):
                send(first['job'])
        self.assertEqual(len(self.prints),1)
        record.write_text(json.dumps(first))
        second=send(first['job'])
        self.assertEqual(second['conversation_id'],first['conversation_id'])
        self.assertEqual(self.prints[-1][2:4],['--conversation',first['conversation_id']])
        self.packet['job']='56'*16
        self.answer['conversation_id']='5a0746cc-b219-412c-822b-b4d436736b61'
        with self.assertRaisesRegex(worker.WorkerError,'unknown'):
            send(first['job'])
        self.assertEqual(json.loads(self.record.read_text())['status'],'unknown')

    def test_no_cli_for_invalid_packet_or_wrong_file(self):
        for change in ({'extra': 'ok'}, {'prompt': ' '}, {'prompt': 'x' * 12001},
                       {'prompt': '\0'}, {'job': '../x'}, {'model': 'gemini-3.1-pro'}, {'slot': '5090'}):
            with self.subTest(change=list(change)), self.assertRaises(worker.WorkerError):
                packet = dict(self.packet, **change)
                worker.run_job(packet, slot='4090', digest=digest(packet), state_dir=self.state)
        path = self.root / 'packet.json'
        expected = digest(self.packet)
        for text, code in [('not-json', 'invalid_packet'),
                           (json.dumps(dict(self.packet, prompt='changed')), 'digest_mismatch')]:
            path.write_text(text, encoding='utf-8')
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = worker.main(['run', '--packet', str(path), '--slot', '4090',
                                  '--digest', expected, '--state-dir', str(self.state)])
            self.assertEqual((rc, out.getvalue(), err.getvalue().strip()), (1, '', code))
        self.mock_run.assert_not_called()

    def test_wrong_login_or_missing_local_model(self):
        self.login = 'different@example.org'
        with self.assertRaisesRegex(worker.WorkerError, '^account_mismatch$'):
            self.submit()
        self.login = LOGIN
        self.models = 'gemini-4-carbon-high'
        with self.assertRaisesRegex(worker.WorkerError, '^model_unavailable$'):
            self.submit()
        self.assertFalse(self.record.exists())
        self.assertFalse(self.prints)

    def test_competing_reservation_during_probe(self):
        def race(argv, **kwargs):
            if argv[1:] == ['models']:
                self.state.mkdir()
                self.record.write_text('occupied', encoding='utf-8')
            return self.cli(argv, **kwargs)

        self.mock_run.side_effect = race
        with self.assertRaisesRegex(worker.WorkerError, '^duplicate_job$'):
            self.submit()
        self.assertEqual(self.record.read_text(encoding='utf-8'), 'occupied')
        self.assertFalse(self.prints)

    def test_verified_development_reply_survives_interrupted_publication(self):
        self.packet['slot'] = 'development'
        kw = dict(slot='development', digest=digest(self.packet), state_dir=self.state)
        with patch.object(worker, '_commit', side_effect=OSError('publication error')):
            with self.assertRaisesRegex(worker.WorkerError, 'unknown'):
                worker.run_job(self.packet, **kw)
        self.assertEqual(json.loads(self.record.read_text())['status'], 'unknown')
        self.assertTrue(hasattr(worker, 'recover_job'))
        other = dict(self.packet, prompt='different task')
        with self.assertRaises(worker.WorkerError):
            worker.recover_job(other, **{**kw, 'digest':digest(other)})
        self.login = 'someone-else@example.org'
        with self.assertRaises(worker.WorkerError):
            worker.recover_job(self.packet, **kw)
        self.login = LOGIN
        receipt = worker.recover_job(self.packet, **kw)
        self.assertEqual(receipt['response'], self.answer['response'])
        self.assertEqual(receipt['conversation_id'], self.answer['conversation_id'])
        self.assertEqual(worker.recover_job(self.packet, **kw), receipt)
        self.assertEqual(json.loads(self.record.read_text()), receipt)
        self.assertEqual(len(self.prints), 1)

    def test_altered_verified_response_cannot_be_reconciled(self):
        self.packet['slot'] = 'development'
        kw = dict(slot='development', digest=digest(self.packet), state_dir=self.state)
        receipt = worker.run_job(self.packet, **kw)
        self.record.write_text(json.dumps(dict(receipt, response='substituted')))
        with self.assertRaises(worker.WorkerError):
            worker.recover_job(self.packet, **kw)
        self.assertEqual(len(self.prints), 1)

    def test_no_receipt_means_no_redispatch_or_guessed_result(self):
        self.packet['slot'] = 'development'
        kw = dict(slot='development', digest=digest(self.packet), state_dir=self.state)
        self.send = lambda argv: subprocess.CompletedProcess(argv, 1, '', 'private')
        with self.assertRaises(worker.WorkerError):
            worker.run_job(self.packet, **kw)
        self.assertTrue(hasattr(worker, 'recover_job'))
        with self.assertRaises(worker.WorkerError):
            worker.recover_job(self.packet, **kw)
        self.assertEqual(len(self.prints), 1)
        self.assertEqual(json.loads(self.record.read_text())['status'], 'unknown')

    def test_commit_failure_preserves_unknown(self):
        with patch.object(worker.os, 'replace', side_effect=OSError('private')):
            with self.assertRaisesRegex(worker.WorkerError, '^unknown$'):
                self.submit()
        self.assertEqual(list(self.state.iterdir()), [self.record])
        self.assertEqual(json.loads(self.record.read_text(encoding='utf-8')), self.reservation)
        with self.assertRaisesRegex(worker.WorkerError, '^duplicate_job$'):
            self.submit()
        self.assertEqual(len(self.prints), 1)

    def test_timeout_leaves_unknown(self):
        def timeout(argv):
            raise subprocess.TimeoutExpired(argv, 210, stderr=b'private')

        self.send = timeout
        with self.assertRaisesRegex(worker.WorkerError, '^unknown$'):
            self.submit()
        saved = json.loads(self.record.read_text(encoding='utf-8'))
        self.assertEqual(saved['status'], 'unknown')
        self.assertNotIn('prompt', saved)
        with self.assertRaisesRegex(worker.WorkerError, '^duplicate_job$'):
            self.submit()
        self.assertEqual(len(self.prints), 1)

    def test_malformed_results_are_not_completed(self):
        changes = [{'status': 'FAILURE'}, {'conversation_id': 'not-a-uuid'}, {'num_turns': 0},
                   {'num_turns': True}, {'response': ' '}, {'response': 'x' * 16001},
                   {'error': 'private'}, {'permission_denials': ['command']}, {'response': LOGIN}]
        cases = [(0, json.dumps(dict(self.answer, **change))) for change in changes]
        cases.extend([(1, json.dumps(self.answer)), (0, 'bad JSON'), (0, '[]'),
                      (0, '{"status":"FAILURE",' + json.dumps(self.answer)[1:]),
                      (0, '{"cost":NaN,' + json.dumps(self.answer)[1:])])
        for number, (code, raw) in enumerate(cases):
            with self.subTest(case=number):
                self.packet['job'] = f'{number:032x}'
                self.send = lambda argv: subprocess.CompletedProcess(argv, code, raw, '')
                with self.assertRaisesRegex(worker.WorkerError, '^unknown$'):
                    self.submit()
                self.assertEqual(json.loads(self.record.read_text(encoding='utf-8'))['status'], 'unknown')

    def test_unsupported_status_is_not_a_logged_out_account(self):
        def old_cli(argv, **kwargs):
            if argv[1:] == ['login', '--status']:
                return subprocess.CompletedProcess(argv, 2, '', 'unknown flag --status')
            return self.cli(argv, **kwargs)

        self.mock_run.side_effect = old_cli
        with self.assertRaisesRegex(worker.WorkerError, '^status_unsupported$'):
            self.submit()
        self.assertEqual(self.prints, [])
        self.assertFalse(self.record.exists())

    def test_stdout_success_with_stderr_never_silently_succeeds(self):
        self.send = lambda argv: subprocess.CompletedProcess(
            argv, 0, json.dumps(self.answer), 'warning: --mode plan has no effect while slash command expansion is disabled.\n')
        with self.assertRaisesRegex(worker.WorkerError, '^unknown$') as ctx:
            self.submit()
        self.assertEqual(ctx.exception.phase, 'cli_diagnostic')
        self.assertEqual(json.loads(self.record.read_text(encoding='utf-8')), self.reservation)
        self.assertEqual(len(self.prints), 1)

    def test_login_changed_after_print(self):
        def change(argv):
            self.login = 'second@example.org'
            return subprocess.CompletedProcess(argv, 0, json.dumps(self.answer), '')

        self.send = change
        with self.assertRaisesRegex(worker.WorkerError, '^unknown$'):
            self.submit()
        self.assertEqual(json.loads(self.record.read_text(encoding='utf-8'))['status'], 'unknown')


if __name__ == '__main__':
    unittest.main()
