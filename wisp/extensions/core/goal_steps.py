"""Order selected project files by their direct dependencies."""

import heapq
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


# Parse only the name list governed by an exclusive edit instruction. Names
# elsewhere in the request may be fields, examples or read-only dependencies.
_CODE = r'(?:\./)?[\w-]+(?:[./][\w-]+)*'
_ITEM = rf"[`'\"「“]?{_CODE}[`'\"」”]?"
# A comma can also introduce prose, rather than another module.
_JOIN = (r'\s+and\s+|\s*(?:、|以及|和|與|与|及|&|\+)\s*|'
         rf'\s*[,，]\s*(?:and\s+)?(?={_ITEM}\s*(?:$|[,，。；;!?]|\.(?!\w)|的|(?:and|needs?|requires?)\b))')
_LIST = rf'{_ITEM}(?:(?:{_JOIN}){_ITEM})*'
_ZH_ONLY = r'(?:只|僅|仅)(?:需要|需|要|能|限)?\s*'
_ZH_EDIT = _ZH_ONLY + r'(?:修改|更改|改動|改动|調整|调整|更新|實作|实现|修正|編輯|编辑|改|動|动)'
_ZH_IMPROVE = r'(?:改善|改進|改进|優化|优化|調整|调整)'
_ZH_DISPLAY = r'(?:呈現|呈现|顯示|显示|展示)'
# Allow modifiers within the instruction, but not across clause boundaries.
_MODIFIERS = r'[^，,。；;！？!?\n]*?'
_SUBJECT_ONLY = re.compile(
    rf'{_ZH_EDIT}{_MODIFIERS}{_ZH_DISPLAY}'
    rf'|{_ZH_ONLY}(?:規劃|规划)\s*(?:一|1)\s*[個个]{_MODIFIERS}'
    rf'(?:實作|实作|實現|实现){_MODIFIERS}(?:步驟|步骤)'
)
_EN_EDIT = r'(?:modify|change|edit|update|implement|fix|touch|adjust|improve)'
_EXCLUSIVE = re.compile(
    rf'\bonly\s+({_LIST})\s+(?:needs?|requires?)\s+(?:implementation|changes?|modification)\b'
    rf'|(?:{_ZH_EDIT}|\b(?:only\s+{_EN_EDIT}|{_EN_EDIT}\s+only)\b)\s*[:：]?\s*({_LIST})',
    re.ASCII,
)


def _restricted(paths, goal):
    """Return the exact write scope, or None for ordinary relevance ranking."""
    text = goal.casefold()
    clauses = [m[1] or m[2] for m in _EXCLUSIVE.finditer(text)]
    if not clauses:
        # An introductory subject is a fallback for a presentation-only
        # request. It must never override an explicit list of edit targets.
        subject = re.match(rf'\s*(?:請|请)?\s*{_ZH_IMPROVE}\s*({_LIST})\s*的', text, re.ASCII)
        if not subject or not _SUBJECT_ONLY.search(text, subject.end()):
            return None
        clauses = [subject[1]]

    aliases = {}
    for path in paths:
        file = PurePosixPath(path.casefold())
        for alias in (file.stem, file.name, str(file.with_suffix('')), str(file)):
            aliases.setdefault(alias, set()).add(path)

    targets = None
    for clause in clauses:
        resolved = set()
        for token in re.split(_JOIN, clause, flags=re.ASCII):
            name = token.strip("`'\"「」“”").removeprefix('./')
            found = aliases.get(name)
            if not found:
                raise ValueError('PROJECT_TEST_REQUIRED')
            if len(found) != 1:
                raise ValueError('PROJECT_AMBIGUOUS')
            resolved.update(found)
        # Compare paths, not spellings. Never guess which restriction wins.
        if targets is not None and targets != resolved:
            raise ValueError('PROJECT_AMBIGUOUS')
        targets = resolved
    return targets


def _select_tests(matches, links, targets, *, dependencies=None):
    """Find a complete cover before spending any remaining check slots."""
    best = matches[0][0]
    allowed = set(targets)
    if dependencies is not None:
        # A joint check may rely on read-only imports already needed for the
        # implementation. Keep that coverage without promoting the imports.
        allowed.update(dependencies)
        # Rank focused checks first before collapsing equivalent coverage.
        # Keep the original score threshold for optional checks.
        matches = sorted(matches, key=lambda row: not targets.issuperset(links[row[2]]))
    choices = {}
    optional = []
    for rank, (score, _, test) in enumerate(matches):
        paths = set(links[test])
        covered = frozenset(targets.intersection(paths))
        if covered:
            choices.setdefault(covered, rank)
            if score * 2 >= best and paths <= allowed:
                optional.append(rank)

    # Keep the shortest, then highest-ranked plan for each union. With eight
    # targets there are at most 256 states, regardless of the number of tests.
    plans = {frozenset(): ()}
    for covered, rank in choices.items():
        for seen, plan in list(plans.items()):
            if len(plan) == 3 or covered <= seen:
                continue
            union = seen | covered
            candidate = plan + (rank,)
            current = plans.get(union)
            if current is None or (len(candidate), candidate) < (len(current), current):
                plans[union] = candidate

    cover = plans.get(frozenset(targets))
    if cover is None:
        raise ValueError('PROJECT_NARROW_GOAL')
    selected = set(cover)
    for rank in optional:
        if len(selected) == 3:
            break
        selected.add(rank)
    return [matches[rank][2] for rank in sorted(selected)]


def _expand(items, links, matches, positive, named, max_writers):
    """Expand ordinary goals through relevant tests and dependency edges."""
    best, peak, first = matches[0]

    # Preserve the original small first-test scope. Subsequent tests may only
    # promote positive-scoring implementations, never arbitrary imports.
    targets = set(links[first])
    if len(targets) > 2:
        targets &= positive
    targets.update(named)
    candidates = {test: positive.intersection(links[test])
                  for score, _, test in matches if score * 2 >= best}
    while True:
        if len(targets) > max_writers:
            raise ValueError('PROJECT_NARROW_GOAL')
        previous = len(targets)
        imports = {p for target in targets for p in items[target]['uses']}
        for test, paths in candidates.items():
            if (not targets.isdisjoint(links[test]) or not imports.isdisjoint(paths)
                    or any(not targets.isdisjoint(items[p]['uses']) for p in paths)):
                targets.update(paths)
        if len(targets) == previous:
            break

    # Without explicit names, resolve ties only after dependency expansion:
    # a later-ranked bridge may connect otherwise disjoint leaders.
    if not named:
        for score, evidence, test in matches[1:]:
            if (score, evidence) != (best, peak):
                break
            if targets.isdisjoint(links[test]):
                raise ValueError('PROJECT_AMBIGUOUS')

    return targets


def _primary_only(items, links, matches, ranked):
    """Identify a secondary import supported only by the leading joint test."""
    best, _, first = matches[0]
    if len(ranked) != 2 or set(links[first]) != set(ranked):
        return False
    primary, secondary = ranked
    if items[primary]['score'] <= 2 * items[secondary]['score']:
        return False

    independent = False
    for score, _, test in matches[1:]:
        if score * 2 < best:
            break  # Unnamed goals are sorted by descending score.
        paths = set(links[test])
        if secondary in paths:
            return False
        if paths == {primary}:
            independent = True
    return independent


def select(rows, links, goal, *, max_writers):
    """Select tested implementations and checks without changing the index."""
    items = {row['path']: row for row in rows}
    positive = {p for paths in links.values() for p in paths if items[p]['score'] > 0}
    if not positive:
        raise ValueError('PROJECT_TEST_REQUIRED')
    if type(max_writers) is not int or max_writers < 1:
        raise ValueError('PROJECT_NARROW_GOAL')
    limit = min(max_writers, 8)

    # Resolve explicit names against the full index, not just positive hits:
    # a missing, untested or duplicate name must not authorize a substitute.
    restricted = _restricted(items.keys() - links.keys(), goal)
    if restricted is not None:
        if not restricted <= positive:
            raise ValueError('PROJECT_TEST_REQUIRED')
        if len(restricted) > limit:
            raise ValueError('PROJECT_NARROW_GOAL')
        named = restricted
    else:
        named = _named(positive, goal)

    matches = []
    for test, paths in links.items():
        relevant = paths if restricted is None else restricted.intersection(paths)
        peak = max((items[p]['score'] for p in relevant), default=0)
        if peak > 0:
            matches.append((peak + items[test]['score'], peak, test))
    # Prefer named coverage while retaining score order within each group.
    matches.sort(key=lambda row: (named.isdisjoint(links[row[2]]), -row[0], -row[1], row[2]))

    targets = restricted
    if targets is None:
        targets = _expand(items, links, matches, positive, named, limit)
    dependencies = None
    if restricted is not None:
        dependencies = {p for target in targets for p in items[target]['uses']}
    selected = _select_tests(matches, links, targets, dependencies=dependencies)
    ranked = sorted(targets, key=lambda p: (-items[p]['score'], p))
    try:
        ordered = order(rows, ranked)
    except ValueError:
        raise ValueError('PROJECT_DEPENDENCY_CYCLE') from None

    # Validate the full graph before demoting a dependency. The original
    # cover retains both the joint check and the qualifying primary check.
    if not named and _primary_only(items, links, matches, ranked):
        ordered = ranked[:1]
    return ordered, selected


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
