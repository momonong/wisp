"""Regression tests for Python import resolution precision in goal_index."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'extensions' / 'core'))
from goal_index import rank


class GoalImportsTest(unittest.TestCase):
    def _by_path(self, rows):
        for row in rows:
            self.assertEqual(set(row), {'path', 'score', 'uses'})
            self.assertIs(type(row['score']), int)
            self.assertIsInstance(row['uses'], list)
        return {row['path']: row for row in rows}

    def test_stdlib_imports_ignore_unrelated_nested_files(self):
        files = {
            'app/main.py': 'import json\nfrom pathlib import Path\n',
            'nested/json.py': "raise AssertionError('must not execute')\n",
            'nested/pathlib.py': 'class Path: pass\n',
        }
        rows = rank('load config', files)
        by_path = self._by_path(rows)
        self.assertEqual(by_path['app/main.py']['uses'], [])
        self.assertEqual(by_path['nested/json.py']['uses'], [])
        self.assertEqual(by_path['nested/pathlib.py']['uses'], [])
        self.assertEqual(rows, rank('load config', dict(reversed(list(files.items())))))

    def test_qualified_stdlib_import_ignores_nested_leaf_stem(self):
        files = {
            'app/urls.py': 'from urllib.parse import urlsplit\nimport urllib.parse\n',
            'nested/parse.py': 'def urlsplit(url): return url\n',
            'nested/urllib.py': 'VALUE = 1\n',
        }
        rows = rank('urlsplit', files)
        by_path = self._by_path(rows)
        self.assertEqual(by_path['app/urls.py']['uses'], [])

    def test_explicit_relative_import_matches_sibling_only(self):
        files = {
            'pkg/reader.py': 'from . import json\nfrom . import missing\n',
            'pkg/json.py': 'def decode(raw): return raw\n',
            'other/missing.py': 'def missing(): return None\n',
        }
        rows = rank('decode', files)
        by_path = self._by_path(rows)
        self.assertEqual(by_path['pkg/reader.py']['uses'], ['pkg/json.py'])

    def test_exact_root_and_qualified_local_imports_are_preserved(self):
        files = {
            'app/entry.py': (
                'import json\n'
                'from pathlib import Path\n'
                'from urllib.parse import urlsplit\n'
            ),
            'json.py': 'def custom_json(): return {}\n',
            'pathlib/__init__.py': 'class Path: pass\n',
            'urllib/parse.py': 'def urlsplit(value): return value\n',
        }
        rows = rank('custom json', files)
        by_path = self._by_path(rows)
        self.assertEqual(
            by_path['app/entry.py']['uses'],
            ['json.py', 'pathlib/__init__.py', 'urllib/parse.py'],
        )

    def test_unique_non_stdlib_fallback_and_ambiguous_stems(self):
        files = {
            'src/ticket.py': 'def receipt(): return 1\n',
            'tests/test_ticket.py': 'from package.ticket import receipt\n',
            'a/shared.py': 'VALUE = 1\n',
            'b/shared.py': 'VALUE = 2\n',
            'tests/test_shared.py': 'from package.shared import VALUE\nimport shared\n',
        }
        rows = rank('ticket receipt', files)
        by_path = self._by_path(rows)
        self.assertEqual(by_path['tests/test_ticket.py']['uses'], ['src/ticket.py'])
        self.assertEqual(by_path['tests/test_shared.py']['uses'], [])
        self.assertEqual(rows, rank('ticket receipt', dict(reversed(list(files.items())))))

    def test_javascript_imports_and_determinism_preserved(self):
        files = {
            'ui/view.js': "import {fmt} from './json.js';\nimport 'path';\n",
            'ui/json.js': 'export function fmt(x) { return x; }\n',
            'nested/path.js': 'export const sep = "/";\n',
        }
        rows = rank('format view', files)
        by_path = self._by_path(rows)
        self.assertEqual(by_path['ui/view.js']['uses'], ['ui/json.js'])
        self.assertEqual(by_path['ui/json.js']['uses'], [])
        self.assertEqual(by_path['nested/path.js']['uses'], [])
        self.assertEqual(rows, rank('format view', dict(reversed(list(files.items())))))


if __name__ == '__main__':
    unittest.main()
