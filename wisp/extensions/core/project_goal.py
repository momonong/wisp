"""Local discovery for one approved project. Never execute or upload an index."""
from collections import deque
from pathlib import PurePosixPath
import re
from itertools import islice

from . import goal_index, goal_steps, team_plan, team_tools, workspace as ws, workspace_context
from .workspace_names import safe_entry
from .service import require

MAX_ENTRIES = 18000
MAX_BYTES = 24 * 1024 * 1024
MAX_WRITERS = 4
MAX_REPAIRS = 2
_CODE = {'.py', '.js', '.mjs', '.cjs'}
_IGNORED = {'evidence', 'fixtures', 'generated', 'site-packages', 'target', 'out', 'backups', 'logs'}


def inventory(source):
    """Scan from the pinned directory descriptor; no links, mounts or private names."""
    pending = deque([''])
    files = {}
    count = size = skipped = 0
    while pending:
        parent = pending.popleft()
        with source.scan_folder(parent) as entries:
            batch = list(islice(entries, MAX_ENTRIES - count + 1))
            count += len(batch)
            require(count <= MAX_ENTRIES, 'PROJECT_SCAN_LIMIT')
            for entry in sorted(batch, key=lambda e: e.name):
                path = (parent + '/' if parent else '') + entry.name
                try:
                    safe_entry(path)
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name.casefold() not in _IGNORED:
                            pending.append(path)
                        continue
                    if not entry.is_file(follow_symlinks=False) or PurePosixPath(path).suffix not in _CODE:
                        continue
                    if entry.stat(follow_symlinks=False).st_size > ws.MAX_FILE:
                        skipped += 1
                        continue
                    text, _ = source.current(path)
                    team_plan.split([path])
                except (ValueError, OSError):
                    skipped += 1
                    continue
                if text is None:
                    continue
                size += len(text.encode())
                require(size <= MAX_BYTES, 'PROJECT_SCAN_LIMIT')
                files[path] = text
    return files, dict(entries=count, indexed=len(files), excluded=skipped)


def _command(name, text):
    """Only host-defined argv for discoverable test entry points."""
    path = PurePosixPath(name)
    if path.suffix == '.py' and (path.name.startswith('test_') or path.stem.endswith('_test')):
        if 'unittest' in text:
            return ['python3', '-B', '-m', 'unittest', 'discover', '-s', str(path.parent), '-p', path.name]
        if re.search(r'(?m)^def test_', text):
            return ['python3', '-B', '-m', 'pytest', '-q', name]
    if path.suffix in ('.js', '.cjs', '.mjs') and path.stem.endswith(('.test', '.spec')):
        return ['node', '--test', name]
    return None


def _related(rows, files):
    # Prefer explicit imports. Unambiguous filename pairs also cover dynamic loaders.
    checks = {}
    code = {}
    for row in rows:
        name = row['path']
        if argv := _command(name, files[name]):
            checks[name] = argv
        elif team_plan._work(name) == 'implementation' and PurePosixPath(name).name != '__init__.py':
            code[name] = row
    links = {}
    stems = {}
    for name in code:
        stems.setdefault(PurePosixPath(name).stem, []).append(name)
    for row in rows:
        name = row['path']
        if name not in checks:
            continue
        stem = re.sub(r'^test_|_test$|\.(?:test|spec)$', '', PurePosixPath(name).stem)
        linked = [p for p in row['uses'] if p in code]
        # Python and JavaScript often share entry names like "plugin".
        language = PurePosixPath(name).suffix == '.py'
        matches = [p for p in stems.get(stem, []) if (PurePosixPath(p).suffix == '.py') == language]
        if len(matches) == 1 and matches[0] not in linked:
            linked += matches
        if linked:
            links[name] = linked
    return code, checks, links


def _regression(source, first, commands):
    """Reserve one absent sibling. Discovery runs against the frozen candidate only."""
    path = PurePosixPath(first)
    if 'unittest' not in commands[0]['argv'] or not path.stem.isidentifier():
        return None
    for suffix in ('_goal', '_goal_2', '_goal_3'):
        name = str(path.with_name(path.stem + suffix + '.py'))
        safe_entry(name)
        if source.current(name)[0] is None:
            commands[0]['argv'][-1] = path.stem + '*.py'
            return name
    return None


def discover(source, goal):
    require(isinstance(goal, str) and 1 <= len(goal.strip()) <= 4000 and team_tools.safe(goal),
            'PROJECT_GOAL_REQUIRED')
    files, stats = inventory(source)
    rows = goal_index.rank(goal, files)
    items = {row['path']: row for row in rows}
    code, checks, links = _related(rows, files)
    # Priority is the evidence from the goal, not the number of imports.
    matches = []
    for test, dependencies in links.items():
        peak = max(code[p]['score'] for p in dependencies)
        if peak > 0:
            matches.append((peak + items[test]['score'], peak, test))
    require(matches, 'PROJECT_TEST_REQUIRED')
    matches.sort(key=lambda row: (-row[0], -row[1], row[2]))
    best, peak, first = matches[0]
    for score, evidence, alternate in matches[1:]:
        if (score, evidence) != (best, peak):
            break
        require(set(links[first]) & set(links[alternate]), 'PROJECT_AMBIGUOUS')
    targets = [p for p in code if p in links[first] and (code[p]['score'] > 0 or len(links[first]) <= 2)]
    require(0 < len(targets) <= MAX_WRITERS, 'PROJECT_NARROW_GOAL')
    selected = [first]
    for score, _, test in matches[1:]:
        if score * 2 < best or len(selected) == 3:
            break
        overlap = set(links[test]) & set(targets)
        if overlap and set(links[test]) <= set(targets):
            selected.append(test)
    try:
        targets = goal_steps.order(rows, targets)
    except ValueError:
        raise ValueError('PROJECT_DEPENDENCY_CYCLE') from None
    needed = list(targets) + selected
    for name in needed:
        for path in items[name]['uses']:
            if path not in needed:
                needed.append(path)
                require(len(needed) <= 32, 'PROJECT_NARROW_GOAL')
    reads = [name for name in needed if name not in targets]
    commands = [dict(id='check_' + str(i), argv=checks[name]) for i, name in enumerate(selected, 1)]
    contents = {name: files[name] for name in needed}
    regression = _regression(source, first, commands) if len(targets) < MAX_WRITERS else None
    if regression:
        contents[regression] = None
        # The fixed discovery pattern already runs sibling tests with that prefix.
        anchor = PurePosixPath(first)
        commands = [commands[0]] + [cmd for name, cmd in zip(selected[1:], commands[1:])
            if not (PurePosixPath(name).parent == anchor.parent
                    and PurePosixPath(name).match(anchor.stem + '*.py'))]
    team_tools.context({'baseline': contents, 'objective': goal}, contents)
    links = {p: [d for d in items[p]['uses'] if d in targets] for p in targets}
    if regression:
        targets = [regression, *targets]
    meta = dict(**stats, dependencies=links, checks=selected, regression=regression, max_repairs=MAX_REPAIRS,
                snapshot=ws.fingerprint(contents))
    return dict(objective=goal, allowed_paths=targets, read_paths=reads, allowed_commands=commands,
                limits={'max_requests': 1 + len(targets) + MAX_REPAIRS, 'max_seconds': 1200}), meta


def prepare(brief, selection, identities):
    require(selection and selection.get('primary') and not selection.get('references'), 'PROJECT_PRIMARY_ONLY')
    require(set(brief) <= {'objective','auto_develop','provider','model','reasoning_effort','workspace_mode'}
            and brief.get('workspace_mode','repo') == 'repo', 'PROJECT_AUTOMATIC_SCOPE')
    scope = dict(repo=selection['primary'], workspace_selection=selection, _workspace_identities=identities)
    with workspace_context.primary_source(scope) as source:
        spec, meta = discover(source, brief.get('objective'))
    return {**brief, **spec}, meta
