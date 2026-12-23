"""Regression tests for explicit-name priority in goal_steps.select."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'extensions' / 'core'))
from goal_steps import select


def _row(path, score, uses=()):
    return {'path': path, 'score': score, 'uses': list(uses)}


class GoalStepsSelectTest(unittest.TestCase):
    def _assert_select(self, rows, links, goal, *, max_writers, targets, checks):
        try:
            got_targets, got_checks = select(rows, links, goal, max_writers=max_writers)
        except ValueError as exc:
            self.fail(
                f'unexpected ValueError({exc!r}) for goal={goal!r}, '
                f'max_writers={max_writers!r}, links={links!r}'
            )
        self.assertEqual(got_targets, targets)
        self.assertEqual(got_checks, checks)

    def test_named_module_prioritized_over_unrelated_higher_score(self):
        rows = [
            _row('src/noise.py', 30),
            _row('tests/test_noise.py', 10, ['src/noise.py']),
            _row('src/billing.py', 6),
            _row('tests/test_billing.py', 4, ['src/billing.py']),
        ]
        links = {
            'tests/test_noise.py': ['src/noise.py'],
            'tests/test_billing.py': ['src/billing.py'],
        }
        for goal in ('Improve billing validation', 'Improve BILLING.py validation'):
            self._assert_select(
                rows,
                links,
                goal,
                max_writers=3,
                targets=['src/billing.py'],
                checks=['tests/test_billing.py'],
            )

    def test_named_module_prioritized_over_tied_leaders(self):
        tied_rows = [
            _row('src/alpha.py', 10),
            _row('tests/test_alpha.py', 5, ['src/alpha.py']),
            _row('src/zeta.py', 10),
            _row('tests/test_zeta.py', 5, ['src/zeta.py']),
        ]
        tied_links = {
            'tests/test_alpha.py': ['src/alpha.py'],
            'tests/test_zeta.py': ['src/zeta.py'],
        }
        self._assert_select(
            tied_rows,
            tied_links,
            'Fix zeta behavior',
            max_writers=3,
            targets=['src/zeta.py'],
            checks=['tests/test_zeta.py'],
        )
        self._assert_select(
            tied_rows,
            tied_links,
            'Fix alpha behavior',
            max_writers=3,
            targets=['src/alpha.py'],
            checks=['tests/test_alpha.py'],
        )

        higher_tied_rows = [
            _row('src/alpha.py', 20),
            _row('tests/test_alpha.py', 10, ['src/alpha.py']),
            _row('src/beta.py', 20),
            _row('tests/test_beta.py', 10, ['src/beta.py']),
            _row('src/zeta.py', 6),
            _row('tests/test_zeta.py', 2, ['src/zeta.py']),
        ]
        higher_tied_links = {
            'tests/test_alpha.py': ['src/alpha.py'],
            'tests/test_beta.py': ['src/beta.py'],
            'tests/test_zeta.py': ['src/zeta.py'],
        }
        self._assert_select(
            higher_tied_rows,
            higher_tied_links,
            'Fix zeta behavior',
            max_writers=3,
            targets=['src/zeta.py'],
            checks=['tests/test_zeta.py'],
        )

    def test_partial_and_duplicate_stems_are_ignored(self):
        partial_rows = [
            _row('src/noise.py', 20),
            _row('tests/test_noise.py', 10, ['src/noise.py']),
            _row('src/bill.py', 8),
            _row('tests/test_bill.py', 4, ['src/bill.py']),
        ]
        partial_links = {
            'tests/test_noise.py': ['src/noise.py'],
            'tests/test_bill.py': ['src/bill.py'],
        }
        self._assert_select(
            partial_rows,
            partial_links,
            'Improve billing and pre-bill flow',
            max_writers=3,
            targets=['src/noise.py'],
            checks=['tests/test_noise.py'],
        )

        partial_tied_rows = [
            _row('src/alpha.py', 10),
            _row('tests/test_alpha.py', 5, ['src/alpha.py']),
            _row('src/bill.py', 10),
            _row('tests/test_bill.py', 5, ['src/bill.py']),
        ]
        partial_tied_links = {
            'tests/test_alpha.py': ['src/alpha.py'],
            'tests/test_bill.py': ['src/bill.py'],
        }
        with self.assertRaisesRegex(ValueError, r'^PROJECT_AMBIGUOUS$'):
            select(partial_tied_rows, partial_tied_links, 'Improve billing flow', max_writers=3)

        dup_rows = [
            _row('src/noise.py', 20),
            _row('tests/test_noise.py', 10, ['src/noise.py']),
            _row('a/billing.py', 8),
            _row('tests/test_a_billing.py', 4, ['a/billing.py']),
            _row('b/billing.py', 8),
            _row('tests/test_b_billing.py', 4, ['b/billing.py']),
        ]
        dup_links = {
            'tests/test_noise.py': ['src/noise.py'],
            'tests/test_a_billing.py': ['a/billing.py'],
            'tests/test_b_billing.py': ['b/billing.py'],
        }
        self._assert_select(
            dup_rows,
            dup_links,
            'Fix billing totals',
            max_writers=3,
            targets=['src/noise.py'],
            checks=['tests/test_noise.py'],
        )

        dup_tied_rows = [
            _row('a/billing.py', 10),
            _row('tests/test_a_billing.py', 5, ['a/billing.py']),
            _row('b/billing.py', 10),
            _row('tests/test_b_billing.py', 5, ['b/billing.py']),
        ]
        dup_tied_links = {
            'tests/test_a_billing.py': ['a/billing.py'],
            'tests/test_b_billing.py': ['b/billing.py'],
        }
        with self.assertRaisesRegex(ValueError, r'^PROJECT_AMBIGUOUS$'):
            select(dup_tied_rows, dup_tied_links, 'Fix billing totals', max_writers=3)

    def test_dependency_expansion_and_topological_order_with_named_leader(self):
        rows = [
            _row('src/noise.py', 30),
            _row('tests/test_noise.py', 10, ['src/noise.py']),
            _row('src/billing.py', 10, ['src/money.py']),
            _row('tests/test_billing.py', 6, ['src/billing.py']),
            _row('src/invoice.py', 8, ['src/billing.py']),
            _row('tests/test_invoice.py', 4, ['src/invoice.py']),
            _row('src/money.py', 6),
            _row('tests/test_money.py', 4, ['src/money.py']),
        ]
        links = {
            'tests/test_noise.py': ['src/noise.py'],
            'tests/test_billing.py': ['src/billing.py'],
            'tests/test_invoice.py': ['src/invoice.py'],
            'tests/test_money.py': ['src/money.py'],
        }
        self._assert_select(
            rows,
            links,
            'Refine billing summary',
            max_writers=3,
            targets=['src/money.py', 'src/billing.py', 'src/invoice.py'],
            checks=[
                'tests/test_billing.py',
                'tests/test_invoice.py',
                'tests/test_money.py',
            ],
        )

    def test_named_coverage_includes_low_scoring_named_module(self):
        rows = [
            _row('src/noise.py', 30),
            _row('tests/test_noise.py', 10, ['src/noise.py']),
            _row('src/billing.py', 12, ['src/ledger.py']),
            _row('tests/test_billing.py', 8, ['src/billing.py']),
            _row('src/ledger.py', 4),
            _row('tests/test_ledger.py', 2, ['src/ledger.py']),
        ]
        links = {
            'tests/test_noise.py': ['src/noise.py'],
            'tests/test_billing.py': ['src/billing.py'],
            'tests/test_ledger.py': ['src/ledger.py'],
        }
        self._assert_select(
            rows,
            links,
            'Update billing and ledger',
            max_writers=3,
            targets=['src/ledger.py', 'src/billing.py'],
            checks=['tests/test_billing.py', 'tests/test_ledger.py'],
        )

    def test_three_check_limit_caps_optional_checks_and_rejects_four_required(self):
        optional_rows = [
            _row('src/noise.py', 40),
            _row('tests/test_noise.py', 10, ['src/noise.py']),
            _row('src/billing.py', 10),
            _row('tests/test_billing_1.py', 8, ['src/billing.py']),
            _row('tests/test_billing_2.py', 7, ['src/billing.py']),
            _row('tests/test_billing_3.py', 6, ['src/billing.py']),
            _row('tests/test_billing_4.py', 5, ['src/billing.py']),
        ]
        optional_links = {
            'tests/test_noise.py': ['src/noise.py'],
            'tests/test_billing_1.py': ['src/billing.py'],
            'tests/test_billing_2.py': ['src/billing.py'],
            'tests/test_billing_3.py': ['src/billing.py'],
            'tests/test_billing_4.py': ['src/billing.py'],
        }
        self._assert_select(
            optional_rows,
            optional_links,
            'Fix billing',
            max_writers=3,
            targets=['src/billing.py'],
            checks=[
                'tests/test_billing_1.py',
                'tests/test_billing_2.py',
                'tests/test_billing_3.py',
            ],
        )

        four_rows = [
            _row('src/alpha.py', 10),
            _row('tests/test_alpha.py', 5, ['src/alpha.py']),
            _row('src/beta.py', 8),
            _row('tests/test_beta.py', 4, ['src/beta.py']),
            _row('src/gamma.py', 6),
            _row('tests/test_gamma.py', 3, ['src/gamma.py']),
            _row('src/delta.py', 4),
            _row('tests/test_delta.py', 2, ['src/delta.py']),
        ]
        four_links = {
            'tests/test_alpha.py': ['src/alpha.py'],
            'tests/test_beta.py': ['src/beta.py'],
            'tests/test_gamma.py': ['src/gamma.py'],
            'tests/test_delta.py': ['src/delta.py'],
        }
        with self.assertRaisesRegex(ValueError, r'^PROJECT_NARROW_GOAL$'):
            select(four_rows, four_links, 'Update alpha, beta, gamma, delta', max_writers=4)

    def test_preserves_max_writers_ambiguity_and_existing_exceptions(self):
        two_rows = [
            _row('src/billing.py', 10),
            _row('tests/test_billing.py', 6, ['src/billing.py']),
            _row('src/ledger.py', 8),
            _row('tests/test_ledger.py', 4, ['src/ledger.py']),
        ]
        two_links = {
            'tests/test_billing.py': ['src/billing.py'],
            'tests/test_ledger.py': ['src/ledger.py'],
        }
        with self.assertRaisesRegex(ValueError, r'^PROJECT_NARROW_GOAL$'):
            select(two_rows, two_links, 'Update billing and ledger', max_writers=1)
        with self.assertRaisesRegex(ValueError, r'^PROJECT_NARROW_GOAL$'):
            select(two_rows, two_links, 'Update billing', max_writers=True)

        ambiguous_rows = [
            _row('src/alpha.py', 10),
            _row('tests/test_alpha.py', 5, ['src/alpha.py']),
            _row('src/beta.py', 10),
            _row('tests/test_beta.py', 5, ['src/beta.py']),
        ]
        ambiguous_links = {
            'tests/test_alpha.py': ['src/alpha.py'],
            'tests/test_beta.py': ['src/beta.py'],
        }
        with self.assertRaisesRegex(ValueError, r'^PROJECT_AMBIGUOUS$'):
            select(ambiguous_rows, ambiguous_links, 'Improve formatting', max_writers=3)

        zero_rows = [
            _row('src/billing.py', 0),
            _row('tests/test_billing.py', 5, ['src/billing.py']),
        ]
        zero_links = {'tests/test_billing.py': ['src/billing.py']}
        with self.assertRaisesRegex(ValueError, r'^PROJECT_TEST_REQUIRED$'):
            select(zero_rows, zero_links, 'Improve billing', max_writers=3)

        cycle_rows = [
            _row('src/noise.py', 30),
            _row('tests/test_noise.py', 10, ['src/noise.py']),
            _row('src/billing.py', 10, ['src/ledger.py']),
            _row('tests/test_billing.py', 6, ['src/billing.py']),
            _row('src/ledger.py', 8, ['src/billing.py']),
            _row('tests/test_ledger.py', 4, ['src/ledger.py']),
        ]
        cycle_links = {
            'tests/test_noise.py': ['src/noise.py'],
            'tests/test_billing.py': ['src/billing.py'],
            'tests/test_ledger.py': ['src/ledger.py'],
        }
        with self.assertRaisesRegex(ValueError, r'^PROJECT_DEPENDENCY_CYCLE$'):
            select(cycle_rows, cycle_links, 'Fix billing', max_writers=3)


if __name__ == '__main__':
    unittest.main()
