"""Order selected project files by their direct dependencies."""

import heapq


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
