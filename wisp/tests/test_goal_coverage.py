"""Independent set-cover regression tests for goal_steps.select."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'extensions' / 'core'))
from goal_steps import select

FOUR_TARGETS = [('src/alpha.py', 10), ('src/beta.py', 8), ('src/gamma.py', 6), ('src/delta.py', 4)]
FOUR_GOAL = 'Update alpha, beta, gamma, delta'
FOUR_PATHS = [path for path, _ in FOUR_TARGETS]


def _case(targets, checks):
    rows = [{'path': p, 'score': s, 'uses': []} for p, s in targets]
    rows += [{'path': t, 'score': s, 'uses': list(c)} for t, s, c in checks]
    return rows, {t: list(c) for t, _, c in checks}


class GoalCoverageTest(unittest.TestCase):
    def _assert_select(self, rows, links, goal, *, max_writers, targets, checks):
        try:
            got_targets, got_checks = select(rows, links, goal, max_writers=max_writers)
        except ValueError as exc:
            self.fail(f'unexpected ValueError({exc!r}) for goal={goal!r}, max_writers={max_writers!r}')
        self.assertEqual(got_targets, targets)
        self.assertEqual(got_checks, checks)
        self.assertLessEqual(len(got_checks), 3)
        self.assertTrue(set(targets).issubset({p for c in got_checks for p in links[c]}))

    def test_drops_highest_scoring_check_to_cover_four_targets_in_three(self):
        rows, links = _case(FOUR_TARGETS, [
            ('tests/test_a.py', 10, ['src/alpha.py']),
            ('tests/test_ab.py', 8, ['src/alpha.py', 'src/beta.py']),
            ('tests/test_c.py', 6, ['src/gamma.py']),
            ('tests/test_d.py', 6, ['src/delta.py']),
        ])
        self._assert_select(
            rows, links, FOUR_GOAL, max_writers=4, targets=FOUR_PATHS,
            checks=['tests/test_ab.py', 'tests/test_c.py', 'tests/test_d.py'],
        )

    def test_five_targets_covered_by_three_checks_succeeds(self):
        five = FOUR_TARGETS + [('src/epsilon.py', 2)]
        rows, links = _case(five, [
            ('tests/test_ab.py', 6, ['src/alpha.py', 'src/beta.py']),
            ('tests/test_cd.py', 5, ['src/gamma.py', 'src/delta.py']),
            ('tests/test_de.py', 4, ['src/delta.py', 'src/epsilon.py']),
        ])
        self._assert_select(
            rows, links, f'{FOUR_GOAL}, epsilon', max_writers=5,
            targets=[path for path, _ in five],
            checks=['tests/test_ab.py', 'tests/test_cd.py', 'tests/test_de.py'],
        )

    def test_four_disjoint_targets_still_raise_narrow_goal(self):
        rows, links = _case(FOUR_TARGETS, [
            ('tests/test_a.py', 5, ['src/alpha.py']),
            ('tests/test_b.py', 4, ['src/beta.py']),
            ('tests/test_c.py', 3, ['src/gamma.py']),
            ('tests/test_d.py', 2, ['src/delta.py']),
        ])
        with self.assertRaisesRegex(ValueError, r'^PROJECT_NARROW_GOAL$'):
            select(rows, links, FOUR_GOAL, max_writers=4)

    def test_selection_is_stable_across_input_orders(self):
        rows, links = _case(FOUR_TARGETS, [
            ('tests/test_a.py', 10, ['src/alpha.py']),
            ('tests/test_ab_1.py', 8, ['src/alpha.py', 'src/beta.py']),
            ('tests/test_ab_2.py', 8, ['src/beta.py', 'src/alpha.py']),
            ('tests/test_c.py', 6, ['src/gamma.py']),
            ('tests/test_d.py', 6, ['src/delta.py']),
        ])
        items = list(links.items())
        for variant_rows, variant_links in (
            (rows, links),
            (list(reversed(rows)), {k: list(reversed(v)) for k, v in reversed(items)}),
            (rows[1::2] + rows[::2], {k: list(reversed(v)) for k, v in items[1::2] + items[::2]}),
        ):
            self._assert_select(
                variant_rows, variant_links, FOUR_GOAL, max_writers=4, targets=FOUR_PATHS,
                checks=['tests/test_ab_1.py', 'tests/test_c.py', 'tests/test_d.py'],
            )


if __name__ == '__main__':
    unittest.main()
