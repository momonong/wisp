"""Order selected project files by their direct dependencies."""

import heapq
from itertools import combinations
from pathlib import PurePosixPath
import re


def _named(paths, goal):
    """Recognize whole, unambiguous module stems, not shared filename terms."""
    text = goal.casefold()
    names = {}
    for path in paths:
        stem = PurePosixPath(path).stem.casefold()
        if stem not in text:
            continue
        pattern = r'(?<![\w.-])' + re.escape(stem) + r'(?:\.(?:py|[cm]?js))?(?![\w-]|\.\w)'
        if re.search(pattern, text, re.ASCII):
            names.setdefault(stem, []).append(path)
    return {group[0] for group in names.values() if len(group) == 1}


def _select_tests(matches, links, targets, named):
    """Reserve coverage before spending the three-check budget on extra tests."""
    best, _, first = matches[0]
    missing = frozenset(targets.difference(links[first]))
    choices = {}
    optional = []
    for score, _, test in matches[1:]:
        paths = set(links[test])
        if score * 2 < best:
            paths &= named
        elif paths <= targets:
            optional.append(test)
        covered = missing.intersection(paths)
        if covered:
            # Only the highest-ranked test for each coverage set is needed.
            choices.setdefault(covered, test)

    selected = {first}
    if missing in choices:
        selected.add(choices[missing])
    elif missing:
        for left, right in combinations(choices, 2):
            if left | right == missing:
                selected.update((choices[left], choices[right]))
                break
        else:
            raise ValueError('PROJECT_NARROW_GOAL')
    for test in optional:
        if len(selected) == 3:
            break
        selected.add(test)
    return [test for _, _, test in matches if test in selected]


def select(rows, links, goal, *, max_writers):
    """Select tested implementations and checks without changing the index."""
    items = {row['path']: row for row in rows}
    matches = []
    for test, paths in links.items():
        peak = max((items[p]['score'] for p in paths), default=0)
        if peak > 0:
            matches.append((peak + items[test]['score'], peak, test))
    if not matches:
        raise ValueError('PROJECT_TEST_REQUIRED')
    matches.sort(key=lambda row: (-row[0], -row[1], row[2]))
    best, peak, first = matches[0]
    positive = {p for paths in links.values() for p in paths if items[p]['score'] > 0}
    named = _named(positive, goal)

    # Preserve the original small first-test scope. Subsequent tests may only
    # promote positive-scoring implementations, never arbitrary imports.
    targets = set(links[first])
    if len(targets) > 2:
        targets &= positive
    candidates = {test: positive.intersection(links[test])
                  for score, _, test in matches if score * 2 >= best}
    while True:
        if type(max_writers) is not int or len(targets) > max_writers:
            raise ValueError('PROJECT_NARROW_GOAL')
        previous = len(targets)
        if targets & named:
            targets.update(named)
        imports = {p for target in targets for p in items[target]['uses']}
        for test, paths in candidates.items():
            if (not targets.isdisjoint(links[test]) or not imports.isdisjoint(paths)
                    or any(not targets.isdisjoint(items[p]['uses']) for p in paths)):
                targets.update(paths)
        if len(targets) == previous:
            break

    # A tied test can be connected through a later-ranked bridge, so resolve
    # ambiguity only after the related scope has reached a fixed point.
    for score, evidence, test in matches[1:]:
        if (score, evidence) != (best, peak):
            break
        if targets.isdisjoint(links[test]):
            raise ValueError('PROJECT_AMBIGUOUS')

    selected = _select_tests(matches, links, targets, named)
    ranked = sorted(targets, key=lambda p: (-items[p]['score'], p))
    try:
        return order(rows, ranked), selected
    except ValueError:
        raise ValueError('PROJECT_DEPENDENCY_CYCLE') from None


def order(rows, targets):
    """Prefer the earliest requested path among currently ready targets."""
    if not isinstance(targets, (list, tuple)) or not targets:
        raise ValueError('expected a nonempty sequence of target paths')
    if not all(isinstance(path, str) and path for path in targets):
        raise ValueError('target paths must be nonempty strings')

    selected = set(targets)
    if len(selected) != len(targets):
        raise ValueError('duplicate target path')
    by_path = {row['path']: row for row in rows}
    if not selected.issubset(by_path):
        raise ValueError('unknown target path')

    # Store request positions so the heap preserves the caller's priority.
    dependents = {path: [] for path in targets}
    pending = []
    ready = []
    for i, path in enumerate(targets):
        dependencies = selected.intersection(by_path[path]['uses'])
        pending.append(len(dependencies))
        for dependency in dependencies:
            dependents[dependency].append(i)
        if not dependencies:
            heapq.heappush(ready, i)

    result = []
    while ready:
        path = targets[heapq.heappop(ready)]
        result.append(path)
        for i in dependents[path]:
            pending[i] -= 1
            if pending[i] == 0:
                heapq.heappush(ready, i)

    if len(result) != len(targets):
        raise ValueError('dependency cycle among selected targets')
    return result
