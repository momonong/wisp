"""Public behavior for multi-module goal discovery and subscription batches."""
from copy import deepcopy
from pathlib import Path
from types import ModuleType
import sys
import unittest

pkg = ModuleType('_goal_batch_case')
pkg.__path__ = [str(Path(__file__).resolve().parents[1] / 'extensions' / 'core')]
sys.modules[pkg.__name__] = pkg
from _goal_batch_case import goal_steps, team_plan


def graph(modules):
    result = []
    links = {}
    for name, score, uses in modules:
        path = name + '.py'
        test = 'test_' + path
        result.extend([dict(path=path, score=score, uses=[p + '.py' for p in uses]),
                       dict(path=test, score=score, uses=[path])])
        links[test] = [path]
    return result, links


class Discovery(unittest.TestCase):
    def test_related_modules_get_their_own_tests(self):
        rows, links = graph([('overview', 10, ['ledger', 'helpers']), ('ledger', 7, []),
                             ('helpers', 0, []), ('weather', 1, [])])
        original = deepcopy((rows, links))
        targets, checks = goal_steps.select(rows, links, '投資概覽與金額', max_writers=4)
        self.assertEqual(targets, ['ledger.py', 'overview.py'])
        self.assertEqual(checks, ['test_overview.py', 'test_ledger.py'])
        self.assertEqual(original, (rows, links))

    def test_distinct_explicit_modules_and_ambiguous_tie(self):
        rows, links = graph([('ledger', 8, []), ('overview', 8, []), ('extra', 1, [])])
        with self.assertRaisesRegex(ValueError, 'PROJECT_AMBIGUOUS'):
            goal_steps.select(rows, links, '修正金額', max_writers=4)
        for seq in (rows, list(reversed(rows))):
            targets, tests = goal_steps.select(seq, links, '修正 ledger 及 overview', max_writers=4)
            self.assertEqual(targets, ['ledger.py', 'overview.py'])
            self.assertEqual(tests, ['test_ledger.py', 'test_overview.py'])

    def test_dependency_chain_cycle_and_excess_scope(self):
        rows, links = graph([('top', 12, ['mid']), ('base', 9, []), ('mid', 10, ['base'])])
        targets, tests = goal_steps.select(rows, links, '修正顯示', max_writers=4)
        self.assertEqual(targets, ['base.py', 'mid.py', 'top.py'])
        self.assertEqual(len(tests), 3)
        with self.assertRaisesRegex(ValueError, 'PROJECT_NARROW_GOAL'):
            goal_steps.select(rows, links, '修正顯示', max_writers=2)
        next(row for row in rows if row['path'] == 'base.py')['uses'] = ['top.py']
        with self.assertRaisesRegex(ValueError, 'PROJECT_DEPENDENCY_CYCLE'):
            goal_steps.select(rows, links, '修正顯示', max_writers=4)


class Batches(unittest.TestCase):
    def setUp(self):
        self.parts = [dict(work='implementation', paths=[name + '.py']) for name in 'abcdef']
        self.deps = {p['paths'][0]: [] for p in self.parts}
        self.deps['b.py'] = ['a.py']
        self.deps['d.py'] = ['c.py', 'b.py']

    def test_stable_dependency_waves_and_capacity(self):
        original = deepcopy((self.parts, self.deps))
        self.assertEqual(team_plan.batches(self.parts, self.deps), [[0, 2, 4, 5], [1], [3]])
        self.assertEqual((self.parts, self.deps), original)
        self.assertEqual(team_plan.batches(self.parts, {p: [] for p in self.deps}),
                         [[0, 1, 2, 3], [4, 5]])

    def test_immutable_test_step_goes_first(self):
        parts = [dict(work='test', paths=['test_new.py']), *self.parts]
        self.assertEqual(team_plan.batches(parts, self.deps), [[0], [1, 3, 5, 6], [2], [4]])

    def test_bad_graph_or_duplicate_is_not_a_schedule(self):
        for use in ('d.py', 'undeclared.py'):
            with self.assertRaises(ValueError):
                team_plan.batches(self.parts, {**self.deps, 'a.py': [use]})
        with self.assertRaises(ValueError):
            team_plan.batches([self.parts[0], *self.parts], self.deps)
        with self.assertRaises(ValueError):
            team_plan.batches([], {})


if __name__ == '__main__':
    unittest.main()
