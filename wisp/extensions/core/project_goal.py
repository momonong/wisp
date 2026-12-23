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
MAX_WRITERS = 8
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
        if not linked and len(matches) == 1:
            linked += matches
        if linked:
            links[name] = linked
    return code, checks, links


def _regression(source, commands, checks, selected, contents):
    """Reserve one absent sibling. Discovery runs against the frozen candidate only."""
    path = PurePosixPath(selected[0])
    argv = commands[0]['argv']
    if ('unittest' not in argv or not path.stem.isidentifier()
            or argv[-5:] != ['discover', '-s', str(path.parent), '-p', path.name]):
        return None

    def runnable(p):
        return checks.get(str(p)) == [*argv[:-1], p.name]

    root = path
    match = re.fullmatch(r'(.+)_goal(?:_[23])?', path.stem)
    if match and match[1].isidentifier():
        original = path.with_name(match[1] + '.py')
        if runnable(original):
            root = original

    siblings = [str(root.with_name(root.stem + suffix + '.py'))
                for suffix in ('_goal', '_goal_2', '_goal_3')]
    family = {str(root), *siblings}
    covered = {name for name in selected
               if name in family and runnable(PurePosixPath(name))}

    # The sandbox contains only the frozen files. If the root isn't selected,
    # match only its generated siblings so nearby names cannot widen discovery.
    pattern = root.stem + ('*.py' if str(root) in covered else '_goal*.py')
    for name in contents:
        p = PurePosixPath(name)
        if p.parent == root.parent and p.match(pattern) and name not in covered:
            return None

    for name in siblings:
        if name in checks or name in contents:
            continue
        safe_entry(name)
        if source.current(name)[0] is None:
            commands[0]['argv'] = [*argv[:-1], pattern]
            commands[:] = [commands[0]] + [
                cmd for other, cmd in zip(selected[1:], commands[1:])
                if other not in covered]
            return name
    return None


def discover(source, goal):
    require(isinstance(goal, str) and 1 <= len(goal.strip()) <= 4000 and team_tools.safe(goal),
            'PROJECT_GOAL_REQUIRED')
    files, stats = inventory(source)
    rows = goal_index.rank(goal, files)
    items = {row['path']: row for row in rows}
    _, checks, links = _related(rows, files)
    targets, selected = goal_steps.select(rows, links, goal, max_writers=MAX_WRITERS)
    needed = list(targets) + selected
    for name in needed:
        for path in items[name]['uses']:
            if path not in needed:
                needed.append(path)
                require(len(needed) <= 32, 'PROJECT_NARROW_GOAL')
    reads = [name for name in needed if name not in targets]
    commands = [dict(id='check_' + str(i), argv=checks[name]) for i, name in enumerate(selected, 1)]
    contents = {name: files[name] for name in needed}
    regression = (_regression(source, commands, checks, selected, contents)
                  if len(targets) < MAX_WRITERS else None)
    if regression:
        contents[regression] = None
    team_tools.context({'baseline': contents, 'objective': goal}, contents)
    links = {p: [d for d in items[p]['uses'] if d in targets] for p in targets}
    if regression:
        targets = [regression, *targets]
    meta = dict(**stats, dependencies=links, checks=selected, regression=regression, max_repairs=MAX_REPAIRS,
                snapshot=ws.fingerprint(contents))
    return dict(objective=goal, allowed_paths=targets, read_paths=reads, allowed_commands=commands,
                limits={'max_requests': 1 + len(targets) + MAX_REPAIRS,
                        'max_seconds': 3600 if len(targets) > 4 else 1200}), meta


def prepare(brief, selection, identities):
    require(selection and selection.get('primary') and not selection.get('references'), 'PROJECT_PRIMARY_ONLY')
    require(set(brief) <= {'objective','auto_develop','provider','model','reasoning_effort','workspace_mode'}
            and brief.get('workspace_mode','repo') == 'repo', 'PROJECT_AUTOMATIC_SCOPE')
    scope = dict(repo=selection['primary'], workspace_selection=selection, _workspace_identities=identities)
    with workspace_context.primary_source(scope) as source:
        spec, meta = discover(source, brief.get('objective'))
    return {**brief, **spec}, meta
