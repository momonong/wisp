"""Bound write access and preserve the checks selected for each goal."""
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import patch

package = ModuleType('_reservation_case')
package.__path__ = [str(Path(__file__).resolve().parents[1] / 'extensions' / 'core')]
sys.modules[package.__name__] = package
from _reservation_case import project_goal


class EvidenceTests(unittest.TestCase):
    def test_an_unrelated_filename_cannot_add_a_second_implementation(self):
        for name in ('test_vendor.py', 'test_matrix.py'):
            files = {'vendor.py': '', 'area.py': '', name: 'import unittest, area'}
            rows = project_goal.goal_index.rank('vendor area', files)
            self.assertEqual(project_goal._related(rows, files)[2][name], ['area.py'])

    def test_dynamic_loader_uses_unambiguous_filename_as_fallback(self):
        files = {'area.py': '', 'test_area.py': 'import unittest'}
        rows = project_goal.goal_index.rank('area', files)
        self.assertEqual(project_goal._related(rows, files)[2], {'test_area.py': ['area.py']})


class ScopeTests(unittest.TestCase):
    """A joint check can exercise a helper without granting edit rights to it."""

    def select(self, *, direct=9, joint=12, second=1, independent=False, cycle=False):
        rows = [
            dict(path='panel.py', score=10, uses=['codec.py']),
            dict(path='codec.py', score=second, uses=['panel.py'] if cycle else []),
            dict(path='test_combined.py', score=joint, uses=['codec.py', 'panel.py']),
            dict(path='test_panel.py', score=direct, uses=['panel.py']),
        ]
        if independent:
            rows.append(dict(path='test_codec.py', score=25, uses=['codec.py']))
        links = {row['path']: row['uses'] for row in rows if row['path'].startswith('test_')}
        return project_goal.goal_steps.select(rows, links, '調整呈現', max_writers=3)

    def test_close_single_subject_check(self):
        targets, checks = self.select()
        self.assertEqual(targets, ['panel.py'])
        self.assertIn('test_panel.py', checks)

    def test_a_joint_goal_still_allows_both(self):
        self.assertEqual(self.select(direct=0, joint=30)[0], ['codec.py', 'panel.py'])
        self.assertEqual(self.select(second=9)[0], ['codec.py', 'panel.py'])
        self.assertEqual(self.select(independent=True)[0], ['codec.py', 'panel.py'])

    def test_a_dependency_cycle_is_not_hidden_by_pruning(self):
        with self.assertRaisesRegex(ValueError, 'PROJECT_DEPENDENCY_CYCLE'):
            self.select(cycle=True)



class ReservationTests(unittest.TestCase):
    def reserve(self, names, selected, pytest=()):
        files = {'area.py': 'def area(): return 1\n'}
        for name in names:
            text = 'def test_area(): pass' if name in pytest else 'import unittest'
            files[name] = 'import area\n' + text + '\n'

        class Snapshot:
            def current(self, path):
                return files.get(path), 0o644

        # Supply a chosen order to isolate command construction from ranking.
        with patch.object(project_goal, 'inventory', return_value=(files, {})), \
                patch.object(project_goal.goal_steps, 'select', return_value=(['area.py'], selected)):
            spec, plan = project_goal.discover(Snapshot(), 'change area')
        self.assertEqual(spec['read_paths'], selected)
        self.assertEqual(spec['allowed_paths'], ([plan['regression']] if plan['regression'] else []) + ['area.py'])
        self.assertNotIn(plan['regression'], files)
        return plan['regression'], [cmd['argv'] for cmd in spec['allowed_commands']]

    def test_ranked_child_does_not_grow_a_second_suffix(self):
        tests = ['test_area_goal_2.py', 'test_area.py', 'test_area_goal.py']
        name, commands = self.reserve(tests, tests)
        self.assertEqual(name, 'test_area_goal_3.py')
        self.assertEqual(len(commands), 1)
        self.assertEqual(commands[0][-1], 'test_area*.py')

    def test_no_available_sibling_does_not_create_a_new_family(self):
        tests = ['test_area_goal.py', 'test_area.py', 'test_area_goal_2.py', 'test_area_goal_3.py']
        name, commands = self.reserve(tests, tests[:1])
        self.assertIsNone(name)
        self.assertEqual(commands[0][-1], tests[0])

    def test_real_goal_in_a_name_is_retained_without_a_unittest_parent(self):
        child = 'test_customer_goal.py'
        for other in ([], ['test_customer.py']):
            name, commands = self.reserve([child, *other], [child], pytest=other)
            self.assertEqual(name, 'test_customer_goal_goal.py')
            self.assertEqual(commands[0][-1], 'test_customer_goal*.py')

    def test_near_name_and_other_directory_keep_their_own_checks(self):
        tests = ['test_area_goal.py', 'b/test_area.py', 'test_areas.py']
        name, commands = self.reserve([*tests, 'test_area.py'], tests, pytest=tests[-1:])
        self.assertEqual(name, 'test_area_goal_2.py')
        self.assertEqual(len(commands), 3)
        self.assertEqual(commands[1][-3:], ['b', '-p', 'test_area.py'])
        self.assertIn('pytest', commands[2])


if __name__ == '__main__':
    unittest.main()
