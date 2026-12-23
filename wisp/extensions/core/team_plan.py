"""Split an authorized file list and route only the pending groups."""
import re

from . import subscription_quota as quota


_WORK = ('implementation', 'test', 'documentation')
_SERVICES = ('codex', 'gemini')
_TEST_DIRS = {'test', 'tests', '__tests__', 'spec', 'specs', '__specs__'}
_DOC_DIRS = {'doc', 'docs', 'documentation'}


def _check_paths(paths, seen):
    if type(paths) is not list or not 1 <= len(paths) <= 40 - len(seen):
        raise ValueError('invalid_path_count')
    for path in paths:
        # Check raw segments before any normalization can hide an unsafe spelling.
        if (type(path) is not str or not path or path in seen or path.startswith('-')
                or not all(c.isalnum() or c in '/._-+@' for c in path)):
            raise ValueError('invalid_path')
        for segment in path.split('/'):
            if not segment or segment.endswith('.') or segment.casefold() == '.git':
                raise ValueError('invalid_path')
        seen.add(path)


def _work(path):
    *dirs, name = path.split('/')
    dirs = {d.lower() for d in dirs}
    stem, _, suffix = name.rpartition('.')
    if not _:
        stem, suffix = name, ''
    suffix = suffix.lower()
    if (dirs & _DOC_DIRS or suffix in ('md', 'markdown', 'mdx', 'rst', 'adoc')
            or stem.lower() in ('readme', 'changelog', 'contributing')):
        return 'documentation'
    if (dirs & _TEST_DIRS or name.lower() == 'conftest.py'
            or re.search(r'(^|[._-])(tests?|specs?)($|[._-])', stem.lower())):
        return 'test'
    # Java uses case boundaries: Contest.java is not a test.
    if suffix == 'java' and (stem.endswith(('Test', 'Tests', 'TestCase', 'IT'))
                             or re.match(r'Test[A-Z]', stem)):
        return 'test'
    return 'implementation'


def split(paths):
    """Group paths stably by work, sharing a single kind across two workers."""
    _check_paths(paths, set())
    groups = {work: [] for work in _WORK}
    for path in paths:
        groups[_work(path)].append(path)
    parts = [{'work': work, 'paths': files} for work, files in groups.items() if files]
    if len(parts) == 1 and len(paths) > 1:
        middle = (len(paths) + 1) // 2
        work = parts[0]['work']
        return [{'work': work, 'paths': paths[:middle]},
                {'work': work, 'paths': paths[middle:]}]
    return parts


def _pending(parts):
    if type(parts) is not list or not 1 <= len(parts) <= 4:
        raise ValueError('invalid_parts')
    seen = set()
    result = []
    for part in parts:
        if (type(part) is not dict or part.keys() != {'work', 'paths'}
                or type(part['work']) is not str or part['work'] not in _WORK):
            raise ValueError('invalid_part')
        _check_paths(part['paths'], seen)
        result.append({'work': part['work'], 'paths': part['paths'].copy()})
    return result


def assign(parts, snapshots, *, now, requested=None, completed=()):
    """Route pending work using fresh quotas, without consuming either budget."""
    plan = _pending(parts)
    for part in plan:
        part['service'] = quota.choose(part['work'], snapshots, permitted=list(_SERVICES),
                                       now=now, requested=requested)
    if requested is not None or (not completed and len(plan) == 1):
        return plan

    remaining = {s: quota._available(snapshots.get(s), now) for s in _SERVICES}
    if min(remaining.values()) <= quota.LOW_WATERMARK:
        return plan

    # A quota refresh may change the preferred provider. Count what actually
    # ran, and never recompute placements for work that already left this host.
    counts = {s: completed.count(s) for s in _SERVICES}
    pending = plan.copy()
    if not completed:
        counts[pending.pop(0)['service']] += 1
    if not min(counts.values()):
        other = min(counts, key=counts.get)
        partner = next((p for p in pending if p['service'] == other), pending[0])
        partner['service'] = other
        counts[other] += 1
        pending.remove(partner)
    for part in pending:
        # Compare each service's own fraction per prospective group. On a tie,
        # keep the work preference; never pool the two subscriptions' balances.
        service = max(_SERVICES, key=lambda s: (remaining[s] / (counts[s] + 1),
                                                s == part['service']))
        part['service'] = service
        counts[service] += 1
    return plan


def batches(parts, dependencies):
    """Partition single-file parts into dependency-safe waves of at most four."""
    if type(parts) is not list or not 1 <= len(parts) <= 8:
        raise ValueError('invalid_parts')
    if type(dependencies) is not dict:
        raise ValueError('invalid_dependencies')

    seen = set()
    index = {}
    result = []
    for i, part in enumerate(parts):
        if (type(part) is not dict or part.keys() != {'work', 'paths'}
                or type(part['work']) is not str
                or type(part['paths']) is not list or len(part['paths']) != 1):
            raise ValueError('invalid_part')
        _check_paths(part['paths'], seen)
        work = part['work']
        if i == 0 and work == 'test':
            result.append([0])
        elif work == 'implementation':
            index[part['paths'][0]] = i
        else:
            raise ValueError('invalid_part')

    if dependencies.keys() != index.keys() or any(type(k) is not str for k in dependencies):
        raise ValueError('invalid_dependencies')

    requires = {}
    for path, uses in dependencies.items():
        if type(uses) is not list:
            raise ValueError('invalid_dependencies')
        deps = set()
        for dep in uses:
            if type(dep) is not str or dep not in index or dep == path:
                raise ValueError('invalid_dependencies')
            dep_index = index[dep]
            if dep_index in deps:
                raise ValueError('invalid_dependencies')
            deps.add(dep_index)
        requires[index[path]] = deps

    done = set()
    pending = sorted(requires)
    while pending:
        ready = [i for i in pending if requires[i] <= done]
        if not ready:
            raise ValueError('dependency_cycle')
        wave = ready[:4]
        result.append(wave)
        done.update(wave)
        pending = [i for i in pending if i not in done]
    return result
