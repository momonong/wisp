"""Standalone behavior tests for the read-only project query."""
from importlib import import_module
import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest


# Import the actual lookup without loading the conversation bridge and its services.
package = types.ModuleType('_check_plan_core')
package.__path__ = [str(Path(__file__).resolve().parents[1] / 'extensions' / 'core')]
sys.modules[package.__name__] = package
scope = import_module(package.__name__ + '.revision_scope')


class CheckPlanTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, self.fd)
        self.primary = scope.workspace_context.PrimaryWorkspace(self.fd, [])

    def put(self, path, text):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding='utf-8')
        return target

    def assert_check(self, result, argv):
        self.assertEqual(result['test_paths'], [argv[-1]])
        commands = scope.ws.commands(result['allowed_commands'])
        self.assertEqual([item['argv'] for item in commands], [argv])
        plan = result['check_plan']
        check, = plan['checks']
        self.assertEqual(check['test_path'], argv[-1])
        self.assertEqual(check['argv'], argv)
        self.assertRegex(check['reason'], '[一-鿿]')
        self.assertTrue(plan['needs_review'])

    def assert_gap(self, result):
        self.assertEqual(result['test_paths'], [])
        self.assertEqual(result['allowed_commands'], [])
        self.assertEqual(result['check_plan']['checks'], [])
        self.assertIn('回歸測試', ''.join(result['check_plan']['needs_review']))

    def test_exact_source_and_test_survive_root_scan_cutoff(self):
        for i in range(8):
            self.put(f'test_other_{i}.py', '# wisp extensions core conversation progress\n')
        for i in range(9):
            self.put(f'guide_{i}.md', ' ' * (256 * 1024))
        source = 'wisp/extensions/core/conversation_progress.py'
        test = 'wisp/tests/test_conversation_progress.py'
        self.put(source, 'def progress(): return 1\n')
        self.put(test, 'import unittest\nclass Progress(unittest.TestCase):\n    def test_progress(self): pass\n')
        argv = ['python3', '-B', '-m', 'unittest', test]
        for repo in (self.root, self.primary):
            with self.subTest(repo=repo):
                broad = scope.discover(repo, 'conversation progress')
                self.assertTrue(broad['truncated'])
                self.assertNotIn(test, broad['test_paths'])
                self.assertIn('截斷', ''.join(broad['check_plan']['needs_review']))
                result = scope.discover(repo, source)
                self.assertEqual(result['source_paths'], [source])
                self.assert_check(result, argv)
                self.assert_check(scope.discover(repo, test), argv)

    def test_javascript_and_esm_use_fixed_argv_only(self):
        for ext, kind in (('mjs', 'test'), ('js', 'spec')):
            source = f'src/cart.{ext}'
            test = f'test/cart.{kind}.{ext}'
            self.put(source, '// npm run publish\n')
            self.put(test, '// node --test unrelated.js\nimport test from "node:test";\n')
            for repo in (self.root, self.primary):
                with self.subTest(repo=repo, ext=ext):
                    result = scope.discover(repo, source)
                    self.assert_check(result, ['node', '--test', test])
                    self.assertNotIn('publish', json.dumps(result))
                    self.assertNotIn('unrelated', json.dumps(result))
                    self.assert_check(scope.discover(repo, test), ['node', '--test', test])

    def test_python_spec_alongside_tests(self):
        source = 'app/alpha/src/alpha.py'
        regular = 'app/alpha/tests/test_alpha.py'
        spec = 'app/alpha/spec/test_alpha.py'
        self.put(source, 'value = 1\n')
        self.put(regular, 'import unittest\n')
        self.put(spec, 'def test_alpha(): pass\n')
        for repo in (self.root, self.primary):
            with self.subTest(repo=repo):
                result = scope.discover(repo, source)
                self.assertEqual(result['test_paths'], [regular, spec])
                self.assertEqual([cmd['argv'] for cmd in result['allowed_commands']], [
                    ['python3', '-B', '-m', 'unittest', regular],
                    ['python3', '-B', '-m', 'pytest', spec],
                ])
                self.assertIn('多個同名', ''.join(result['check_plan']['needs_review']))

    def test_javascript_spec_nested_and_parallel(self):
        for ext in ('js', 'mjs', 'cjs'):
            source = f'app/src/cart.{ext}'
            paths = [f'app/test/cart.test.{ext}', f'app/tests/cart.test.{ext}',
                     f'app/__tests__/cart.test.{ext}', f'app/spec/src/cart.spec.{ext}',
                     f'app/spec/cart.test.{ext}']
            self.put(source, 'export const cart = [];\n')
            for path in paths:
                self.put(path, '// cart\n')
            for repo in (self.root, self.primary):
                with self.subTest(repo=repo, ext=ext):
                    result = scope.discover(repo, source)
                    self.assertEqual(result['test_paths'], paths)
                    self.assertEqual([cmd['argv'] for cmd in result['allowed_commands']],
                                     [['node', '--test', path] for path in paths])
                    self.assertIn('多個同名', ''.join(result['check_plan']['needs_review']))

    def test_spec_neighbor_is_not_repeated(self):
        self.put('spec/helper.py', 'value = 2\n')
        test = 'spec/helper_test.py'
        self.put(test, 'assert 1 + 1 == 2\n')
        for repo in (self.root, self.primary):
            result = scope.discover(repo, 'spec/helper.py')
            self.assert_check(result, ['python3', '-B', test])
            self.assertNotIn('多個同名', ''.join(result['check_plan']['needs_review']))

    def test_no_padding_or_invented_target(self):
        self.put('src/cart.py', '# python3 -B tests/test_other.py\n')
        self.put('tests/test_cart_total.py', '# cart\n')
        self.put('tests/test_other.py', '# src/cart.py\n')
        self.put('tests/test_missing.py', 'def test_missing(): pass\n')
        for repo in (self.root, self.primary):
            result = scope.discover(repo, 'src/cart.py')
            self.assertEqual(result['source_paths'], ['src/cart.py'])
            self.assert_gap(result)
            self.assert_gap(scope.discover(repo, 'src/missing.py'))

    def test_local_package_first_and_ambiguity_visible(self):
        self.put('packages/shop/src/cart.py', 'cart = 1\n')
        local = 'packages/shop/tests/test_cart.py'
        other = 'tests/test_cart.py'
        for name in (local, other, 'packages/admin/tests/test_cart.py'):
            self.put(name, 'def test_cart(): pass\n')
        result = scope.discover(self.primary, 'packages/shop/src/cart.py')
        self.assertEqual(result['test_paths'], [local, other])
        self.assertIn('多個同名', ''.join(result['check_plan']['needs_review']))
        self.assert_check(scope.discover(self.primary, local), ['python3', '-B', '-m', 'pytest', local])

    def test_one_test_can_be_both_neighbor_and_in_tests_folder(self):
        self.put('tests/helper.py', 'value = 2\n')
        test = 'tests/test_helper.py'
        self.put(test, 'assert 1 + 1 == 2\n')
        self.assert_check(scope.discover(self.root, 'tests/helper.py'), ['python3', '-B', test])

    def test_excluded_paths_links_and_special_files(self):
        real = self.put('real/test_cart.py', 'def test_cart(): pass\n')
        self.put('private/test_cart.py', 'pass\n')
        self.put('src/cart.py', 'pass\n')
        (self.root / 'tests').symlink_to(real.parent, target_is_directory=True)
        (self.root / 'test_cart.py').symlink_to(real)
        os.mkfifo(self.root / 'src/test_cart.py')
        os.link(self.put('linked.py', 'pass\n'), self.root / 'src/cart_test.py')
        for repo in (self.root, self.primary):
            for query in ('private/test_cart.py', 'src/../real/test_cart.py', str(real), 'tests/test_cart.py',
                          'test_cart.py', 'src/test_cart.py', 'src/cart_test.py', 'src/cart.py'):
                with self.subTest(repo=repo, query=query):
                    self.assert_gap(scope.discover(repo, query))
        info = real.parent.stat()
        limited = scope.workspace_context.PrimaryWorkspace(self.fd, [[info.st_dev, info.st_ino]])
        self.assert_gap(scope.discover(limited, 'real/test_cart.py'))

    def test_size_and_input_bounds(self):
        self.put('src/cart.py', 'pass\n')
        self.put('test/test_cart.py', 'x' * (scope.ws.MAX_FILE + 1))
        for repo in (self.root, self.primary):
            result = scope.discover(repo, 'src/cart.py')
            self.assert_gap(result)
            self.assertTrue(result['truncated'])
            with self.assertRaisesRegex(ValueError, 'INVALID_PROJECT_QUERY'):
                scope.discover(repo, ' ' * 8000 + 'src/cart.py')

    def test_text_search_still_finds_content_matches(self):
        self.put('src/price.py', '# shipping surcharge\n')
        test = 'checks/test_invoice.py'
        self.put(test, 'def test_shipping_surcharge(): pass\n')
        for repo in (self.root, self.primary):
            result = scope.discover(repo, 'check shipping surcharge')
            self.assertFalse(result['truncated'])
            self.assertEqual(result['source_paths'], ['src/price.py'])
            self.assert_check(result, ['python3', '-B', '-m', 'pytest', test])


if __name__ == '__main__':
    unittest.main()
