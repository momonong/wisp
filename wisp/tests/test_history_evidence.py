"""The real local memory ledger is private. Only synthetic quotes belong here."""
from pathlib import Path
import importlib.util
import unittest


def entry(n, kind='決定', role='本人', source='T07U001'):
    return dict(id=f'H{n:04}', time=1000+n, kind=kind, role=role, source=source,
                quote=f'原句 {n}', statement='不應帶入的推論', context='不應帶入的其他討論')


class ProjectHistory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[1] / 'extensions/core/history_evidence.py'
        spec = importlib.util.spec_from_file_location('history_evidence', path)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        cls.select = staticmethod(m.select_evidence)

    def test_allow_list_and_provenance(self):
        data = {'entries': [entry(1), entry(2, '需求'), entry(3, '探索'), entry(4, '當次操作'),
                            entry(5, '備案'), entry(6, role='AI'), entry(7, source='T08U001'),
                            entry(8, source='T07A009'), entry(9, source='T07U001x')]}
        self.assertEqual(self.select(data, set()), [])
        rows = self.select(data, {'T07'})
        self.assertEqual([r['id'] for r in rows], ['H0002', 'H0001'])
        self.assertEqual(set(rows[0]), {'id', 'source', 'time', 'quote', 'kind', 'revises', 'partial'})
        self.assertEqual(rows[0]['quote'], '原句 2')
        self.assertEqual(rows[0]['revises'], [])
        self.assertFalse(rows[0]['partial'])

    def test_changed_decision_keeps_trace_and_hides_superseded_wording(self):
        data = {'entries': [entry(1), entry(2), entry(3, source='T08U003')],
                'revisions': [{'earlier':'H0001','later':'H0002','full_replacement':False},
                              {'earlier':'H0002','later':'H0003','full_replacement':True}]}
        rows = self.select(data, {'T07'})
        self.assertEqual([r['id'] for r in rows], ['H0002'])
        self.assertEqual(rows[0]['revises'], ['H0001'])
        self.assertTrue(rows[0]['partial'])
        self.assertEqual(self.select(data, {'T07', 'T08'})[0]['revises'], ['H0002'])
        self.assertFalse(self.select(data, {'T07', 'T08'})[0]['partial'])

    def test_ambiguous_id_fails_closed(self):
        with self.assertRaises(ValueError):
            self.select({'entries':[entry(3), entry(3)]}, {'T07'})


if __name__ == '__main__':
    unittest.main()
