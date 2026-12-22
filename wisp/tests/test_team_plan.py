"""Unit tests for pending work planning, without importing core's initializer."""
from copy import deepcopy
import importlib.util
from pathlib import Path
import sys
from types import ModuleType
import unittest


def _load_plan():
    core = Path(__file__).resolve().parents[1] / 'extensions' / 'core'
    package = ModuleType('_team_plan_test_core')
    package.__path__ = [str(core)]
    sys.modules[package.__name__] = package
    try:
        spec = importlib.util.spec_from_file_location(
            package.__name__ + '.team_plan', core / 'team_plan.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.modules.pop(package.__name__ + '.subscription_quota', None)
        del sys.modules[package.__name__]


plan = _load_plan()
NOW = 1700000000


def ready(*fractions):
    return {'state': 'ready', 'checked_at': NOW,
            'windows': [{'seconds': seconds, 'remaining': fraction, 'reset_at': NOW + 60}
                        for seconds, fraction in zip((18000, 604800), fractions)]}


class SplitTests(unittest.TestCase):
    def test_stable_work_order_and_filename_boundaries(self):
        paths = ['docs/guide.txt', 'test_login.py', 'contest.py', 'ui/card.spec.tsx',
                 'src/App.java', 'README.md', 'src/test/java/Helper.java', 'latest.js',
                 'ui/__tests__/card.js', 'Contest.java', 'src/ParserTest.java',
                 'ui/form.test.js', 'lib/parse_test.py', 'notes.MARKDOWN', 'lib/types.ts']
        original = paths.copy()
        self.assertEqual(plan.split(paths), [
            {'work': 'implementation', 'paths': ['contest.py', 'src/App.java', 'latest.js',
                                                  'Contest.java', 'lib/types.ts']},
            {'work': 'test', 'paths': ['test_login.py', 'ui/card.spec.tsx',
                                       'src/test/java/Helper.java', 'ui/__tests__/card.js',
                                       'src/ParserTest.java', 'ui/form.test.js', 'lib/parse_test.py']},
            {'work': 'documentation', 'paths': ['docs/guide.txt', 'README.md', 'notes.MARKDOWN']},
        ])
        self.assertEqual(paths, original)

    def test_whole_files_and_card_limits(self):
        self.assertEqual(plan.split(['one.py']), [{'work': 'implementation', 'paths': ['one.py']}])
        for paths in (['a.py', 'b.py'], ['test_a.py', 'test_b.py'], ['a.md', 'b.md', 'c.md'],
                      [f'lib/f{i}.ts' for i in range(40)]):
            with self.subTest(paths=paths):
                parts = plan.split(paths)
                self.assertTrue(2 <= len(parts) <= 4)
                self.assertTrue(all(p['paths'] for p in parts))
                self.assertEqual([f for p in parts for f in p['paths']], paths)

    def test_invalid_cards_and_paths(self):
        for paths in (None, 'a.py', [], ['a', 'a'], [str(i) for i in range(41)]):
            with self.subTest(paths=paths), self.assertRaises(ValueError):
                plan.split(paths)
        for path in (None, [], '', ' ', '/root', 'a b', 'a//b', 'a/', './a', 'a/../b',
                     'a/./b', 'a\\b', 'a\x00b', 'a\nb', 'a\x7fb', '.git', 'dir/.GIT/config',
                     'C:/tmp', '-option', '~/config', 'a;cmd', '*.py'):
            with self.subTest(path=path), self.assertRaises(ValueError):
                plan.split([path])


class AssignTests(unittest.TestCase):
    def setUp(self):
        self.parts = plan.split(['a.py', 'test_a.py', 'README.md'])
        self.both = {'codex': ready(.8), 'gemini': ready(.8)}

    def services(self, snapshots, *, parts=None, requested=None):
        result = plan.assign(self.parts if parts is None else parts, snapshots,
                             now=NOW, requested=requested)
        return [p['service'] for p in result]

    def test_preference_order_and_input_isolation(self):
        original = deepcopy((self.parts, self.both))
        result = plan.assign(self.parts, self.both, now=NOW)
        self.assertEqual(result, [
            {'work': 'implementation', 'paths': ['a.py'], 'service': 'codex'},
            {'work': 'test', 'paths': ['test_a.py'], 'service': 'gemini'},
            {'work': 'documentation', 'paths': ['README.md'], 'service': 'gemini'},
        ])
        result[0]['paths'].append('extra.py')
        result[1]['work'] = 'documentation'
        self.assertEqual((self.parts, self.both), original)

    def test_shared_work_and_pending_single_group(self):
        for paths, expected in ((['a.py', 'b.py'], ['codex', 'gemini']),
                                (['a.md', 'b.md'], ['gemini', 'codex'])):
            parts = plan.split(paths)
            self.assertEqual(self.services(self.both, parts=parts), expected)
            self.assertEqual(self.services(self.both, parts=parts[1:]), expected[:1])

    def test_extra_groups_follow_tightest_window(self):
        parts = [self.parts[0], {'work': 'implementation', 'paths': ['b.py']}, *self.parts[1:]]
        tight, ample = ready(.99, .2), ready(.8, .9)
        for codex, gemini, extra in ((tight, ample, 'gemini'), (ample, tight, 'codex')):
            snapshots = {'codex': codex, 'gemini': gemini}
            self.assertEqual(self.services(snapshots, parts=parts), ['codex', extra, 'gemini', extra])
            self.assertEqual(self.services(snapshots), ['codex', 'gemini', extra])

    def test_low_watermark_and_both_low(self):
        self.assertEqual(self.services({'codex': ready(.9, .10), 'gemini': ready(.11)}),
                         ['gemini'] * 3)
        self.assertEqual(self.services({'codex': ready(.8), 'gemini': ready(.01)}),
                         ['codex'] * 3)
        self.assertEqual(self.services({'codex': ready(.01), 'gemini': ready(.09)}),
                         ['codex', 'gemini', 'gemini'])

    def test_only_ready_service_or_none(self):
        expired = ready(.8)
        expired['windows'][0]['reset_at'] = NOW
        invalid = [None, {}, expired, ready(.8, 0), ready(True), ready(.8, 1.1),
                   dict(ready(.9), state='unknown'), dict(ready(.9), state='exhausted'),
                   dict(ready(.8), checked_at=NOW - 121), dict(ready(.8), checked_at=NOW + 1)]
        for bad in invalid:
            with self.subTest(snapshot=bad):
                self.assertEqual(self.services({'codex': bad, 'gemini': ready(.01)}), ['gemini'] * 3)
                with self.assertRaises(ValueError):
                    self.services({'codex': bad})
        self.assertEqual(self.services({'codex': ready(.4)}), ['codex'] * 3)
        with self.assertRaises(ValueError):
            self.services({})

    def test_manual_request_never_switches(self):
        for service in ('codex', 'gemini'):
            snapshots = dict(self.both)
            snapshots[service] = ready(.01)
            self.assertEqual(self.services(snapshots, requested=service), [service] * 3)
            snapshots[service] = ready(0)
            with self.assertRaises(ValueError):
                self.services(snapshots, requested=service)

    def test_invalid_routing_inputs(self):
        for requested in ('auto', 'other', '', []):
            with self.subTest(requested=requested), self.assertRaises(ValueError):
                self.services(self.both, requested=requested)
        for snapshots in (None, [], dict(self.both, other=ready(.8))):
            with self.subTest(snapshots=snapshots), self.assertRaises(ValueError):
                self.services(snapshots)
        for now in (0, True, 'now'):
            with self.subTest(now=now), self.assertRaises(ValueError):
                plan.assign(self.parts, self.both, now=now)

    def test_reject_invalid_or_already_sent_parts(self):
        first = self.parts[0]
        for parts in (None, [], [None], [{}], [first, first], [dict(first, work='review')],
                      [dict(first, service='codex')], [dict(first, paths=[])],
                      [dict(first, paths='a.py')], [dict(first, paths=['../x'])],
                      [dict(first, paths=['x', 'x'])], [dict(first, paths=[str(i)]) for i in range(5)],
                      [first, dict(first, paths=[str(i) for i in range(40)])]):
            with self.subTest(parts=parts), self.assertRaises(ValueError):
                plan.assign(parts, self.both, now=NOW)


if __name__ == '__main__':
    unittest.main()
