"""Exercise the wording used by Wisp chat, task cards and the project reviewer."""
import importlib.util
from pathlib import Path
import unittest


def load_summary():
    path = Path(__file__).resolve().parents[1] / 'extensions/core/progress_text.py'
    spec = importlib.util.spec_from_file_location('progress_text', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.describe_delivery


class DeliveryText(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.describe = staticmethod(load_summary())

    def test_saved_document_is_not_a_repository_change(self):
        for props in [{'completion': {'source_apply_required': False}},
                      {'integration': {'status': 'APPLIED', 'kind': 'profile_delivery'}}]:
            task = {'status': 'ACCEPTED', 'integration': {'status': 'APPLIED'}, **props}
            text = self.describe(task)
            self.assertEqual(set(text), {'kind', 'label', 'result', 'next_step'})
            self.assertEqual(text['kind'], 'document')
            self.assertIn('文件', text['label'])
            self.assertIn('文件', text['result'])
            self.assertNotIn('套回', str(text))
            self.assertNotIn('部署', str(text))

    def test_local_is_not_a_claim_about_a_remote(self):
        text = self.describe({'status': 'ACCEPTED', 'integration': {'status': 'APPLIED'}})
        self.assertEqual(text['kind'], 'local')
        self.assertIn('本機', text['result'])
        self.assertNotIn('尚未', str(text))
        self.assertNotIn('已部署', str(text))

    def test_recovery_and_rollback_win_over_document(self):
        for state, kind in [('ROLLED_BACK', 'reverted'), ('RECOVERY_REQUIRED', 'pending'),
                            ('ROLLING_BACK', 'pending'), ('APPLYING', 'pending')]:
            text = self.describe({'status': 'ACCEPTED', 'completion': {'source_apply_required': False},
                                  'integration': {'status': state}})
            self.assertEqual(text['kind'], kind)
            self.assertNotIn('已保存', str(text))

    def test_acceptance_is_not_application(self):
        self.assertIsNone(self.describe({'status': 'ACCEPTED'}))
        self.assertIsNone(self.describe({'status': 'REVIEW', 'completion': {'source_apply_required': False}}))
        self.assertIsNone(self.describe({'status': 'TERMINATION_UNKNOWN'}))


if __name__ == '__main__':
    unittest.main()
