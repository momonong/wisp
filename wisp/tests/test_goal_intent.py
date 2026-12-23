"""Limits on the files a goal may change are stronger than its topic."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'extensions' / 'core'))
from goal_steps import select


class EditScopeTests(unittest.TestCase):
    def scope(self, goal):
        paths = ['panel.py', 'format.py', 'theme.py']
        links = {'test_' + path: [path] for path in paths}
        rows = [dict(path=p, score=10, uses=[]) for p in paths]
        rows.extend(dict(path=p, score=5, uses=deps) for p, deps in links.items())
        targets, checks = select(rows, links, goal, max_writers=3)
        self.assertEqual(set(targets), {path for t in checks for path in links[t]})
        return targets

    def test_direct_instruction_takes_priority_over_opening_topic(self):
        self.assertEqual(self.scope('改善 panel 的提示。只改 format 的顯示。'), ['format.py'])
        self.assertEqual(self.scope('改善 panel 的配色。只改 theme，只規劃一個實作步驟。'),
                         ['theme.py'])

    def test_multiple_targets_are_not_lost(self):
        self.assertEqual(self.scope('改善 panel 的提示，只改 format 和 theme 的顯示。'),
                         ['format.py', 'theme.py'])

    def test_duplicate_instructions_are_compared_after_resolution(self):
        self.assertEqual(self.scope('只改 theme。Only edit THEME.py.'), ['theme.py'])

    def test_conflicts_cannot_be_resolved_by_first_match(self):
        for goal in ('只改 theme。只改 format。', 'Only edit theme. Only edit panel.'):
            with self.subTest(goal=goal), self.assertRaisesRegex(ValueError, '^PROJECT_AMBIGUOUS$'):
                self.scope(goal)

    def test_unresolved_later_target_does_not_reuse_the_first(self):
        with self.assertRaisesRegex(ValueError, '^PROJECT_TEST_REQUIRED$'):
            self.scope('只改 format。只修改 absent。')

    def test_shared_check_with_required_import_stays_read_only(self):
        rows = [
            dict(path='panel.py', score=12, uses=['codec.py']),
            dict(path='codec.py', score=5, uses=[]),
            dict(path='other.py', score=3, uses=[]),
        ]
        links = {'test_panel.py': ['panel.py'], 'test_both.py': ['panel.py', 'codec.py'],
                 'test_other.py': ['panel.py', 'other.py']}
        rows.extend(dict(path=p, score=5, uses=deps) for p, deps in links.items())
        targets, tests = select(rows, links, '只改 panel', max_writers=1)
        self.assertEqual(targets, ['panel.py'])
        self.assertEqual(tests, ['test_panel.py', 'test_both.py'])

    def test_unspecified_presentation_still_uses_the_topic(self):
        self.assertEqual(self.scope('改善 panel 的顯示，參考 theme，只改提示呈現。'), ['panel.py'])


if __name__ == '__main__':
    unittest.main()
