"""Acceptance for the in-memory project map used by the Wisp goal planner."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'extensions' / 'core'))
from goal_index import rank
from goal_steps import order


class IndexTest(unittest.TestCase):
    def setUp(self):
        self.files = {
            'src/ticket.py': 'from .money import cents\n# 訂單收據的金額顯示',
            'tests/test_ticket.py': 'from package.ticket import receipt\n# 一張收據',
            'src/money.py': 'def cents(): return 4',
            'src/other.py': 'def other(): return 0',
        }

    def test_semantic_terms_and_direct_links(self):
        rows = rank('我想改善訂單收據的金額顯示', self.files)
        self.assertEqual(rows[0]['path'], 'src/ticket.py')
        by_path = {r['path']: r for r in rows}
        self.assertEqual(len(rows), len(self.files))
        self.assertEqual(by_path['src/other.py']['score'], 0)
        self.assertEqual(by_path['tests/test_ticket.py']['uses'], ['src/ticket.py'])
        self.assertEqual(by_path['src/ticket.py']['uses'], ['src/money.py'])
        for r in rows:
            self.assertEqual(set(r), {'path', 'score', 'uses'})
            self.assertIs(type(r['score']), int)
        self.assertEqual(order(rows, ['src/ticket.py', 'src/money.py']), ['src/money.py', 'src/ticket.py'])

    def test_javascript_and_stable_english(self):
        files = {'ui/cards.js':"import {total} from './values.js';", 'ui/values.js':'export function total() {}',
                 'ui/spec.test.js':"const {total} = require('./values');"}
        rows = rank('adjust Cards', files)
        self.assertEqual(rows[0]['path'], 'ui/cards.js')
        self.assertEqual(rows[0]['uses'], ['ui/values.js'])
        self.assertEqual(next(r for r in rows if r['path']=='ui/spec.test.js')['uses'], ['ui/values.js'])
        self.assertEqual(rows, rank('adjust Cards', dict(reversed(list(files.items())))))


    def test_camel_case_and_mixed_javascript_extensions(self):
        files={'lib/calc.cjs':'function invoiceBalance() {}',
               'lib/index.mjs':"export {invoiceBalance} from './calc.cjs';",
               'lib/noise.js':"// I want to improve the show"}
        rows=rank('I want to improve invoice balance',files)
        lookup={r['path']:r for r in rows}
        self.assertTrue(lookup['lib/calc.cjs']['score'])
        self.assertEqual(lookup['lib/index.mjs']['uses'],['lib/calc.cjs'])
        self.assertEqual(lookup['lib/noise.js']['score'],0)

    def test_ambiguous_stems_are_not_guesses(self):
        rows = rank('wafer', {'a/foo.py':'', 'b/foo.py':'', 'glue.py':'import foo'})
        self.assertTrue(all(r['score']==0 for r in rows))
        self.assertTrue(all(not r['uses'] for r in rows))

    def test_no_execution_or_unselected_writes(self):
        rows = rank('cents', self.files)
        self.assertEqual(order(rows, ['src/ticket.py']), ['src/ticket.py'])
        targets = ['src/other.py', 'src/ticket.py', 'src/money.py']
        self.assertEqual(order(rows, targets), ['src/other.py','src/money.py','src/ticket.py'])
        self.assertEqual(targets[1], 'src/ticket.py')
        for bad in [[], ['absent.py'], ['src/ticket.py']*2, 'src/other.py', [None]]:
            with self.assertRaises(ValueError):
                order(rows,bad)
        rows = [dict(path='a',uses=['b'],score=2), dict(path='b',uses=['a'],score=4)]
        with self.assertRaises(ValueError):
            order(rows, ['a','b'])


if __name__ == '__main__':
    unittest.main()
