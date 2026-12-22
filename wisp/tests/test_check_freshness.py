"""最後一次修改後，應以主機留存的檢查結果為準。"""

import unittest
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


path = Path(__file__).resolve().parents[1] / 'extensions' / 'core' / 'progress_text.py'
spec = spec_from_file_location('progress_text', path)
progress = module_from_spec(spec)
spec.loader.exec_module(progress)


def check(command, code=0):
    return {'id': command, 'version': 2, 'fingerprint': 'current-files', 'exit_code': code}


class CheckFreshnessTests(unittest.TestCase):
    def setUp(self):
        self.task = {
            'status': 'REVIEW', 'approval_version': 2, 'candidate_fingerprint': 'current-files',
            'allowed_commands': [{'id': 'unit'}, {'id': 'smoke'}], 'checks': [],
            'summary': '測試全部通過。',
        }

    def test_write_notice_only_when_clearing_existing_checks(self):
        self.assertIsNone(progress.check_reset_notice(self.task))
        self.task['checks'] = [check('unit')]
        notice = progress.check_reset_notice(self.task)
        for phrase in ('清空', '最後一次修改後', '已核准', '重新驗證'):
            self.assertIn(phrase, notice)
        self.task['workspace_mode'] = 'general'
        self.assertIsNone(progress.check_reset_notice(self.task))

    def test_empty_checks_override_claim_without_changing_task(self):
        before = deepcopy(self.task)
        tests, notice = progress.check_progress(self.task)
        self.assertEqual(tests, {'passed': 0, 'required': 2})
        self.assertIn('最新版本', notice)
        self.assertIn('0/2', notice)
        self.assertIn('缺少有效結果', notice)
        self.assertIn('重驗', notice)
        self.assertNotIn('失敗', notice)
        self.assertEqual(self.task, before)

    def test_changed_version_or_files_invalidate_success_and_failure(self):
        self.task['checks'] = [check('unit'), check('smoke', 1)]
        for changes in ({'approval_version': 3}, {'candidate_fingerprint': 'edited'},
                        {'candidate_fingerprint': None}):
            with self.subTest(changes=changes):
                tests, notice = progress.check_progress({**self.task, **changes})
                self.assertEqual(tests['passed'], 0)
                self.assertIn('2 項缺少有效結果', notice)
                self.assertNotIn('失敗', notice)

    def test_partial_counts_each_required_command_once(self):
        self.task['checks'] = [check('unit'), check('unit'), check('other'), check('unused', 1)]
        tests, notice = progress.check_progress(self.task)
        self.assertEqual(tests, {'passed': 1, 'required': 2})
        self.assertIn('1/2', notice)
        self.assertIn('1 項缺少有效結果', notice)
        self.assertNotIn('失敗', notice)
        for private in ('unit', 'current-files', 'approval_version', 'exit_code'):
            self.assertNotIn(private, notice)

    def test_failure_is_distinct_from_missing(self):
        self.task['checks'] = [check('unit', 1)]
        tests, notice = progress.check_progress(self.task)
        self.assertEqual(tests['passed'], 0)
        self.assertIn('1 項失敗', notice)
        self.assertIn('1 項缺少有效結果', notice)
        self.assertIn('修正', notice)
        self.task['checks'].append(check('smoke'))
        tests, notice = progress.check_progress(self.task)
        self.assertEqual(tests['passed'], 1)
        self.assertIn('失敗', notice)
        self.assertNotIn('缺少', notice)

    def test_unknown_exit_is_neither_pass_nor_failure(self):
        self.task['checks'] = [check('unit'), check('smoke', None)]
        tests, notice = progress.check_progress(self.task)
        self.assertEqual(tests['passed'], 1)
        self.assertNotIn('失敗', notice)
        self.assertIn('不要重送', notice)

    def test_reverification_removes_notice(self):
        self.task['checks'] = [check('unit')]
        self.assertIsNotNone(progress.check_progress(self.task)[1])
        self.task['checks'].append(check('smoke'))
        self.assertEqual(progress.check_progress(self.task), ({'passed': 2, 'required': 2}, None))

    def test_other_flows_keep_their_own_guidance(self):
        for status in ('DRAFT', 'RUNNING', 'WAITING_APPROVAL', 'WAITING_CHECKPOINT',
                       'ACCEPTED', 'TERMINATION_UNKNOWN', 'FAILED'):
            with self.subTest(status=status):
                self.assertIsNone(progress.check_progress({**self.task, 'status': status})[1])
        for changes in ({'allowed_commands': []}, {'workspace_mode': 'general'},
                        {'integration': {'status': 'APPLIED'}}, {'integration': {'status': 'ROLLED_BACK'}}):
            with self.subTest(changes=changes):
                self.assertIsNone(progress.check_progress({**self.task, **changes})[1])
        self.assertIsNone(progress.check_progress(self.task, manual=True)[1])
        self.assertIsNone(progress.check_progress(self.task, intermediate=True)[1])


if __name__ == '__main__':
    unittest.main()
