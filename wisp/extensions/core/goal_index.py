"""Rank an in-memory project snapshot and identify direct local imports."""

import ast
from collections import Counter, defaultdict
import posixpath
import re
import sys


_STOP = set('a the of for to it is on with as in and an that i do my or want add fix improve make show'.split())
_WORD = re.compile(r'[a-z0-9]+|[\u3400-\u9fff]+')
_JS_IMPORT = re.compile(
    r'''//[^\n]*|/\*[\s\S]*?\*/|'''
    r'''(?:\bimport\s*|\b(?:import|export)\s+[^;'"`]*?\bfrom\s*|'''
    r'''\b(?:require|import)\s*\(\s*)'''
    r'''(['"])(?P<module>[^'"\n]+)\1|'''
    r'''(['"`])(?:\\.|(?!\3)[^\\])*\3'''
)


def _terms(text):
    # Overlapping pairs match phrases within unsegmented Chinese text.
    terms = set()
    text = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', text)
    for word in _WORD.findall(text.casefold()):
        if word in _STOP:
            continue
        if word.isascii() or len(word) == 1:
            terms.add(word)
        else:
            terms.update(word[i:i + 2] for i in range(len(word) - 1))
    return terms


def _python_imports(path, source, files, stems):
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return  # An unfinished file can still be ranked by its text.

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module] if node.module else [a.name for a in node.names]
        else:
            continue

        for name in names:
            module = name.replace('.', '/')
            relative = isinstance(node, ast.ImportFrom) and node.level
            if relative:
                base = path.split('/')[:-node.level]
                module = '/'.join(base + [module])
            for candidate in (module + '.py', module + '/__init__.py'):
                if candidate in files:
                    yield candidate
                    break
            else:
                # Only unresolved absolute project imports may use a stem guess.
                if relative or name.partition('.')[0] in sys.stdlib_module_names:
                    continue
                # The snapshot may omit the package prefix or use a src root.
                matches = stems.get(module.rsplit('/', 1)[-1], ())
                if len(matches) == 1:
                    yield matches[0]


def _js_imports(path, source, files):
    for match in _JS_IMPORT.finditer(source):
        name = match['module']
        if not name or not name.startswith(('./', '../')):
            continue
        base = posixpath.normpath(posixpath.join(posixpath.dirname(path), name))
        for candidate in (base, base + '.js', base + '.mjs', base + '.cjs', base + '/index.js'):
            if candidate in files:
                yield candidate
                break


def rank(goal, files):
    """Return one row per path, breaking equal relevance scores by path."""
    wanted = _terms(goal)
    stems = defaultdict(list)
    for path in files:
        if path.endswith('.py'):
            stems[posixpath.basename(path)[:-3]].append(path)

    common = Counter()
    matches = {}
    for path, source in files.items():
        matches[path] = wanted & _terms(source)
        common.update(matches[path])
    rows = []
    for path, source in files.items():
        uses = set()
        if path.endswith('.py'):
            uses.update(_python_imports(path, source, files, stems))
        elif path.endswith(('.js', '.mjs', '.cjs')):
            uses.update(_js_imports(path, source, files))
        uses.discard(path)
        score = 6 * len(wanted & _terms(posixpath.basename(path).rsplit('.', 1)[0]))
        # Short modules with several rare phrases are more specific than a
        # whole application bundle containing the same terms by chance.
        evidence = sum(1 + min(5, len(files) // (8 * common[term])) for term in matches[path])
        scale = 8 + len(source) // 12000
        score += (evidence * 8 + scale - 1) // scale
        rows.append({'path': path, 'score': score, 'uses': sorted(uses)})
    return sorted(rows, key=lambda row: (-row['score'], row['path']))
