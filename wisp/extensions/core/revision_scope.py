"""Bounded, read-only project lookup and additive revision scope assessment."""
from collections import deque
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
from typing import NamedTuple

from . import workspace as ws
from . import workspace_context
from .workspace_names import safe_entry

_MAX_ENTRIES = 2048
_MAX_SCAN_BYTES = 2 * 1024 * 1024
_MAX_RESULTS = 6
_MAX_TEST_PROBES = 96
_SKIP = {'node_modules', 'vendor', 'vendors', 'third_party', 'third-party', 'venv',
         '__pycache__', 'bower_components', 'coverage', 'dist', 'build'}
_SOURCE_EXTENSIONS = {'c', 'cc', 'cpp', 'cs', 'css', 'go', 'h', 'html', 'java', 'js', 'jsx',
    'mjs', 'cjs', 'md', 'php', 'py', 'rb', 'rs', 'sh', 'sql', 'svelte', 'swift', 'ts',
    'tsx', 'vue', 'yaml', 'yml', 'json', 'toml', 'txt'}
_SENSITIVE = re.compile(r'(?i)(?:^|[_.-])(?:passwords?|credentials?|secrets?|api[-_]keys?|private[-_]key)(?:[_.-]|$)|\.(?:pem|key|p12|pfx|kdbx)$')
_URL = re.compile(r'\bhttps?://[^\s`"\'<>]+', re.I)
_PATH = re.compile(r'(?<![A-Za-z0-9_./\\:@-])(?:[A-Za-z]:)?[A-Za-z0-9_./\\@-]+')
_QUOTED = re.compile(r'`([^`\n]+)`|"([^"\n]+)"')
_CLAUSE = re.compile(r'(?<=[?!。！？;；])|\.(?=\s|$)|\n|\bbut\b|但是|不過', re.I)
_COORDINATOR = re.compile(r'[,，、]|\b(?:and then|and|as well as|then|also|plus)\b|以及|而且|並且|並|并且|并|同時|另外|另行|還要|也要|再', re.I)
_TERMS = re.compile(r'[a-z][a-z0-9]{1,}|[\u3400-\u9fff]+')
_STOP = set('add again allow already also and another are before bring can change check code continue create '
            'current existing file files fix from get give had has have how instead into its just make more '
            'new next now old only original other our path paths please previous read rerun requests revise round run same should '
            'source spec specs task test tests testing that the their them then there these they this those three too two '
            'update use user users using was when which will with work would write you your '
            'an as at be by do go if in is it me my no of on or so to up us we'.split())
_ACTION = re.compile(r'(?P<skip>\b(?:do not|don\'t|never|avoid|no need to)\b|不要|不用|不必|別改|不改|不變更)|'
    r'(?P<create>\b(?:add|create|introduce|new)\b|新增|建立)|'
    r'(?P<write>\b(?:adjust|change|edit|fix|implement|modify|touch|update|write)\b|修改|改動|調整|修正|更新|編輯|改)|'
    r'(?P<read>\b(?:check|compare|inspect|keep|look at|open|read|reference|use|run|execute|rerun|test)\b|參考|讀取|查看|保留|執行|重跑|跑)', re.I)
_TEST_INTENT = re.compile(r'\b(?:run|rerun|execute|add|more|another|extra|new)\b[^.。!?;\n]{0,48}\b(?:tests?|specs?)\b|(?:跑|執行|新增|補|另一|額外).{0,16}測試', re.I)
_TEST_NAME = re.compile(r'\b(?:tests?|specs?)\b|測試', re.I)
_CURRENT_TESTS_ZH = re.compile(r'\s*(?:請|再)?\s*(?:重跑|重執行|執行|跑)\s*(?:一次|一遍)?\s*'
    r'(?:原本|原有|既有|目前|相同|先前|這些)?\s*的?\s*測試[。！？!?\s]*')
_NEW_TEST = re.compile(r'\b(?:add|more|another|extra|new)\b[^.。!?;\n]{0,48}\b(?:tests?|specs?)\b|(?:新增|補|另一|額外).{0,16}測試', re.I)
_SCOPE_INTENT = re.compile(r'\b(?:another|extra|new|other|additional) (?:source |test |project )?(?:file|module|directory|command)s?\b|'
    r'\b(?:outside|expand|broaden|extend) (?:the |current |approved |original )*scope\b|(?:另一|其他|額外|新(?:的|增)).{0,8}(?:檔|模組|指令)|擴(?:張|大)範圍', re.I)
_COMPONENT_NAME = re.compile(r'\b(?:modules?|layers?|components?|subsystems?|services?|endpoints?)\b|模組|服務層|資料層|介面層', re.I)
_REQUEST = re.compile(r'(?:\b(?:add|allow|grant|reserve|increase by)\s+(\d+)\s+(?:(?:more|additional|extra|model)\s+)*requests?\b|'
    r'\b(\d+)\s+(?:more|additional|extra)\s+(?:model\s+)?requests?\b|'
    r'(?:增加|追加|補充|再給|多給)\s*(\d+)\s*次\s*(?:模型\s*)?請求)', re.I)
_REQUEST_INTENT = re.compile(r'\b(?:request budget|more requests|additional requests)\b|'
    r'\b(?:add|allow|grant|reserve|increase|raise)\b.{0,32}\b(?:model requests?|request limit)\b|'
    r'(?:請求額度|請求上限|(?:增加|追加|補充).*請求)', re.I)
_COMMAND = re.compile(r'(?<![A-Za-z0-9_./\\-])(?:python3?|node|npm)\s+(?:"[^"]+"|\'[^\']+\'|[^`\s。！？；,;]+)'
    r'(?:\s+(?:"[^"]+"|\'[^\']+\'|[^`\s。！？；,;]+))*')
_RUN = re.compile(r'\b(?:run|rerun|execute)\b|執行|重跑|跑|請用', re.I)
_COMMAND_END = re.compile(r'\s+(?:and|then|as well|also|together|too)\b', re.I)
_NPM_SHELL = re.compile(r'[;&|<>$`\\\n\r#*?()\[\]{}!~]')
_CLARIFY = 'REVISION_SCOPE_CLARIFICATION_REQUIRED'
_KEYS = {'read_paths', 'allowed_paths', 'allowed_commands', 'additional_requests', 'reason'}


class _Hit(NamedTuple):
    path: str
    filename_hits: int
    terms: set
    argv: list | None


def _safe_name(name):
    ws.relative(name)
    if any(part.lower() in _SKIP or _SENSITIVE.search(part) for part in name.split('/')):
        raise ValueError('REVISION_SCOPE_PATH_EXCLUDED')
    return name


def _terms(text):
    text = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', text).lower()
    result = set()
    for term in _TERMS.findall(text):
        if term.isascii():
            if term not in _STOP:
                result.add(term)
        else:
            result.update(term[i:i+2] for i in range(len(term) - 1))
    return result


def _test_command(name, content):
    path = PurePosixPath(name)
    if path.suffix == '.py' and (path.stem.startswith('test_') or path.stem.endswith('_test') or path.stem == 'test'):
        if re.search(r'\bunittest\b', content):
            return ['python3', '-B', '-m', 'unittest', name]
        if re.search(r'(?m)^\s*(?:async )?def test_', content):
            return ['python3', '-B', '-m', 'pytest', name]
        return ['python3', '-B', name]
    if path.suffix in ('.js', '.mjs', '.cjs') and path.stem.endswith(('.test', '.spec')):
        return ['node', '--test', name]
    return None


def _command(argv):
    digest = hashlib.sha256('\0'.join(argv).encode()).hexdigest()[:16]
    return {'id': 'test_' + digest, 'argv': argv}


def _lookup(repo, queries, *, check_name=_safe_name):
    """Scan the project once and rank independently for each requested clause."""
    queries = [_terms(_REQUEST.sub(' ', query)) for query in queries]
    terms = set().union(*queries)
    scoped = isinstance(repo, workspace_context.PrimaryWorkspace)
    if not scoped:
        root = Path(repo).absolute()
        if not root.is_dir() or root.resolve() != root:
            raise ValueError('CANONICAL_REPO_REQUIRED')
    folders = deque([''])
    documents = []
    entries, size = 0, 0
    truncated = False
    while terms and folders:
        folder = folders.popleft()
        with ExitStack() as stack:
            if scoped:
                try:
                    scan = stack.enter_context(repo.scan_folder(folder))
                except (OSError, ValueError):
                    continue
            else:
                directory = root / folder
                if directory.resolve() != directory:
                    continue
                scan = stack.enter_context(os.scandir(directory))
            for entry in scan:
                entries += 1
                if entries > _MAX_ENTRIES:
                    truncated = True
                    break
                name = f'{folder}/{entry.name}' if folder else entry.name
                try:
                    check_name(name)
                    if entry.is_dir(follow_symlinks=False):
                        folders.append(name)
                        continue
                    if (not entry.is_file(follow_symlinks=False)
                            or Path(name).suffix.lower()[1:] not in _SOURCE_EXTENSIONS):
                        continue
                    length = entry.stat(follow_symlinks=False).st_size
                    if length > ws.MAX_FILE:
                        continue
                    if size + length > _MAX_SCAN_BYTES:
                        truncated = True
                        break
                    content = repo.current(name)[0] if scoped else ws.read(root, name)
                    if content is None:
                        continue
                    size += max(length, len(content.encode()))
                    if size > _MAX_SCAN_BYTES:
                        truncated = True
                        break
                except (ValueError, OSError):
                    # Unsupported/unreadable individual entries are outside the lookup.
                    continue
                file_hits = terms & _terms(PurePosixPath(name).stem)
                text_hits = terms & _terms(content)
                if file_hits or text_hits:
                    argv = _test_command(name, content)
                    documents.append((name, file_hits, file_hits | text_hits, argv))
        if truncated:
            break
    rankings = []
    for query in queries:
        sources, tests = [], []
        for name, file_terms, matched_terms, argv in documents:
            overlap = matched_terms & query
            if overlap:
                (tests if argv else sources).append(_Hit(name, len(file_terms & query), overlap, argv))
        rankings.append((sorted(sources, key=_rank), sorted(tests, key=_rank)))
    return rankings, truncated


def _rank(hit):
    return -(8 * hit.filename_hits + min(len(hit.terms), 6)), hit.path


def _test_neighbors(path):
    """Probe conventional locations nearest first, independent of directory order."""
    if path.suffix == '.py':
        names = (f'test_{path.stem}.py', f'{path.stem}_test.py')
        folders = ('tests', 'test', 'spec')
    elif path.suffix in ('.js', '.mjs', '.cjs'):
        names = (f'{path.stem}.test{path.suffix}', f'{path.stem}.spec{path.suffix}')
        folders = ('test', 'tests', '__tests__', 'spec')
    else:
        return
    for name in names:
        yield str(path.parent / name)
    for base in path.parents:
        subdir = path.parent.relative_to(base)
        for folder in folders:
            root = base / folder
            if subdir.parts:
                for name in names:
                    yield str(root / subdir / name)
            for name in names:
                yield str(root / name)


def _probe_size(repo, name):
    # Match the workspace's mount, reference and single-link checks even for
    # metadata. Never join an fd-based selection to a process-relative path.
    if isinstance(repo, workspace_context.PrimaryWorkspace):
        with repo._parent(name) as (parent, leaf), repo._file(parent, leaf) as fd:
            return os.fstat(fd).st_size if fd is not None else None
    return ws.file_path(repo, name).stat().st_size


def _focused_lookup(repo, name):
    """An exact path is an anchor, not a bag of directory and extension terms."""
    scoped = isinstance(repo, workspace_context.PrimaryWorkspace)
    if not scoped:
        repo = Path(repo).absolute()
        if not repo.is_dir() or repo.resolve() != repo:
            raise ValueError('CANONICAL_REPO_REQUIRED')
    remaining = _MAX_SCAN_BYTES
    truncated = False

    def read(candidate):
        nonlocal remaining, truncated
        try:
            safe_entry(candidate)
            length = _probe_size(repo, candidate)
            if length is None:
                return None
            if length > ws.MAX_FILE or length > remaining:
                truncated = True
                return None
            # Charge even files rejected during decoding.
            remaining -= length
            content = repo.current(candidate)[0] if scoped else ws.read(repo, candidate)
            if content is not None:
                remaining -= max(0, len(content.encode()) - length)
                if remaining < 0:
                    truncated = True
                    return None
            return content
        except (ValueError, OSError):
            return None

    content = read(name)
    if content is None:
        return [], [], truncated
    argv = _test_command(name, content)
    if argv:
        return [], [(name, argv, '指定的測試檔已確認可讀。')], truncated

    tests = []
    seen = set()
    for candidate in _test_neighbors(PurePosixPath(name)):
        if candidate in seen:
            continue
        if len(seen) >= min(_MAX_TEST_PROBES, _MAX_ENTRIES - 1) or len(tests) >= _MAX_RESULTS:
            truncated = True
            break
        seen.add(candidate)
        content = read(candidate)
        if content is not None and (argv := _test_command(candidate, content)):
            tests.append((candidate, argv, f'與 {name} 同名，位於相鄰目錄或對應測試目錄。'))
    return [name], tests, truncated


def discover(repo, query):
    """Read-only evidence for a proposal; never infer approval or test results."""
    if not isinstance(query, str) or len(query) > 8000 or not query.strip():
        raise ValueError('INVALID_PROJECT_QUERY')
    text = query.strip()
    quoted = _QUOTED.fullmatch(text)
    if quoted:
        text = quoted.group(1) or quoted.group(2)
    single_path = quoted or not re.search(r'\s', text) or re.match(r'\S+/', text)
    exact = bool(single_path) and PurePosixPath(text).suffix.lower()[1:] in _SOURCE_EXTENSIONS
    if exact:
        sources, tests, truncated = _focused_lookup(repo, text.removeprefix('./'))
    else:
        ((files, hits),), truncated = _lookup(repo, [query], check_name=safe_entry)
        sources = [hit.path for hit in files[:_MAX_RESULTS]]
        tests = [(hit.path, hit.argv, '測試檔名符合查詢關鍵字。' if hit.filename_hits else '測試內容符合查詢關鍵字。')
                 for hit in hits[:_MAX_RESULTS]]

    # A path passed to a runner must not be interpreted as an option or response file.
    checks = [{'test_path': path, 'argv': argv, 'reason': reason}
              for path, argv, reason in tests if not path.startswith(('-', '@'))]
    review = []
    if truncated:
        review.append('查詢已截斷，可能還有其他相關測試。')
    if not checks:
        if exact and not sources:
            review.append('無法確認指定檔案，請核對所選工作區及相對路徑。')
        review.append('未找到可確認的相關測試，請補上能重現問題並核對預期行為的回歸測試。')
    else:
        if exact and len(checks) > 1:
            review.append('有多個同名測試，請比對各自引用的模組。')
        review.append('請核對測試是否涵蓋本次變更，並確認執行環境與參數。')
    return {'source_paths': sources, 'test_paths': [check['test_path'] for check in checks],
            'allowed_commands': [_command(check['argv']) for check in checks], 'truncated': truncated,
            'check_plan': {'checks': checks, 'needs_review': review}}


def _path_mentions(clause):
    quoted = list(_QUOTED.finditer(clause))
    tokens = [(match.start(), match.group(1) or match.group(2), True) for match in quoted]
    tokens.extend((match.start(), match.group(), False) for match in _PATH.finditer(clause)
                  if not any(q.start() <= match.start() < q.end() for q in quoted))
    for start, token, explicit in sorted(tokens):
        if token.startswith(('node ', 'python ', 'python3 ', 'npm ')):
            continue
        name = token.rstrip('.,!?')
        suffix = PurePosixPath(name).suffix.lower()[1:]
        if (suffix in _SOURCE_EXTENSIONS or name == 'Makefile' or name.startswith(('/', '\\'))
                or name.startswith('.') and len(name) > 1 or '\\' in name or explicit and '/' in name):
            yield start, name.removeprefix('./')


def _prose_commands(clause):
    """Accept common literal test invocations. Fuller argv can be proposed as structured scope."""
    quoted = list(_QUOTED.finditer(clause))
    commands = []
    for match in quoted:
        text = match.group(1) or match.group(2)
        if _COMMAND.fullmatch(text):
            commands.append(text)
    for match in _COMMAND.finditer(clause):
        if not any(q.start() <= match.start() < q.end() for q in quoted) and _RUN.search(clause[:match.start()]):
            commands.append(_COMMAND_END.split(match.group(), maxsplit=1)[0])
    for text in commands:
        try:
            argv = shlex.split(text, posix=True)
        except ValueError:
            raise ValueError(_CLARIFY) from None
        yield argv


def _targets(argv):
    if any(arg in ('&&', '||', '|', '&', ';', '<', '>') for arg in argv):
        raise ValueError(_CLARIFY)
    if argv[0] == 'node':
        offset = 2 if argv[1:2] == ['--test'] else 1
        files = argv[offset:]
        if files and all(not arg.startswith('-') and PurePosixPath(arg).suffix in ('.js', '.cjs', '.mjs', '.ts')
                         for arg in files):
            return [name.removeprefix('./') for name in files]
    if argv[0] in ('python', 'python3'):
        offset = 2 if argv[1:2] == ['-B'] else 1
        if argv[offset:offset+2] in (['-m', 'unittest'], ['-m', 'pytest']):
            offset += 2
            files = [name for name in argv[offset:] if name not in ('-q', '-v', '--quiet', '--verbose')]
        else:
            files = argv[offset:] if len(argv[offset:]) == 1 else []
        if files and all(not name.startswith('-') and PurePosixPath(name).suffix == '.py' for name in files):
            return [name.removeprefix('./') for name in files]
    raise ValueError(_CLARIFY)


def _npm_targets(argv, manifest_text):
    separator = argv.index('--') if '--' in argv else len(argv)
    npm_args = argv[1:separator]
    if npm_args == ['test']:
        name = 'test'
    elif (len(npm_args) == 2 and npm_args[0] == 'run'
          and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9:_-]*', npm_args[1])):
        name = npm_args[1]
    else:
        raise ValueError(_CLARIFY)
    try:
        manifest = json.loads(manifest_text)
    except (TypeError, ValueError):
        raise ValueError(_CLARIFY) from None
    scripts = manifest.get('scripts') if isinstance(manifest, dict) else None
    if not isinstance(scripts, dict) or any(prefix + name in scripts for prefix in ('pre', 'post')):
        raise ValueError(_CLARIFY)
    script = scripts.get(name)
    if not isinstance(script, str) or _NPM_SHELL.search(script):
        raise ValueError(_CLARIFY)
    try:
        expanded = shlex.split(script, posix=True)
    except ValueError:
        raise ValueError(_CLARIFY) from None
    if not expanded:
        raise ValueError(_CLARIFY)
    # Broad Node/Python discovery would pass even if no test were copied.
    return ['package.json', *_targets(expanded + argv[separator + 1:])]


def _clear_hit(hits, truncated):
    if truncated or not hits or not hits[0].filename_hits:
        return None
    if len(hits) > 1 and _rank(hits[1])[0] - _rank(hits[0])[0] < 5:
        return None
    return hits[0]


def _default_reason(reads, writes, commands, requests):
    reasons = []
    for names, action in ((reads, '供本輪參考或測試的新增讀取檔案'), (writes, '本輪回饋所需的新增修改檔案')):
        if names:
            tail = f' 等 {len(names)} 項' if len(names) > 1 else ''
            reasons.append(f'{action}為 {names[0]}{tail}。')
    if commands:
        command = shlex.join(commands[0]['argv'])
        reasons.append(f'本輪新增驗證使用 {command[:360]}{"…" if len(command) > 360 else ""}。')
    if requests:
        reasons.append(f'依本輪回饋補充 {requests} 次模型請求。')
    return ''.join(reasons)


def _clauses(feedback):
    text = _URL.sub(' ', feedback)
    masked = _QUOTED.sub(lambda match: ' ' * len(match.group()), text)
    spans = []
    start = 0
    for boundary in _CLAUSE.finditer(masked):
        spans.append((start, boundary.start()))
        start = boundary.end()
    spans.append((start, len(text)))
    for start, end in spans:
        inherited = ''
        for join in _COORDINATOR.finditer(masked, start, end):
            head = masked[start:join.start()]
            tail = masked[join.end():end].lstrip()
            prefix = re.sub(r'^(?:(?:then|also|please|do)\b|[,，、]|另外|也要|也請|並且|並|還要|再|請)\s*', '', tail, flags=re.I)
            action = _ACTION.search(head)
            if not (action or inherited or _REQUEST.search(head) or _REQUEST_INTENT.search(head)) or not prefix:
                continue
            request = _REQUEST.match(prefix) or _REQUEST_INTENT.search(prefix) and not _ACTION.match(prefix)
            independent = _ACTION.match(prefix) or request
            object_text = _COORDINATOR.split(prefix, maxsplit=1)[0]
            noun = _COMPONENT_NAME.search(object_text) or _TEST_NAME.search(object_text)
            if not independent and not (noun or _SCOPE_INTENT.search(object_text)):
                continue
            part = inherited + text[start:join.start()]
            if noun and not independent and not (_COMPONENT_NAME.search(part) or _TEST_NAME.search(part)):
                part += ' ' + noun.group()
            yield part
            inherited = '' if independent else (action.group() + ' ' if action else inherited)
            start = join.end()
        yield inherited + text[start:end]


def _specific_terms(text):
    return _terms(_COMPONENT_NAME.sub(' ', text))


def _matches_proposed(names, clause):
    terms = _specific_terms(clause)
    return sum(bool(terms & _specific_terms(PurePosixPath(name).stem)) for name in names) == 1


def assess(task, feedback, scope=None):
    """Return validated additions only. An unresolved scope signal requires clarification."""
    if not isinstance(feedback, str) or not 0 < len(feedback.strip()) <= 8000:
        raise ValueError('FEEDBACK_REQUIRED')
    if scope is None:
        scope = {}
    if not isinstance(scope, dict) or set(scope) - _KEYS:
        raise ValueError('INVALID_REVISION_SCOPE')
    reason = scope.get('reason', '')
    if not isinstance(reason, str) or len(reason) > 2000:
        raise ValueError('INVALID_REVISION_SCOPE')
    reads = scope.get('read_paths', [])
    writes = scope.get('allowed_paths', [])
    if any(not isinstance(names, list) or len(names) > 64 for names in (reads, writes)):
        raise ValueError('PATH_COUNT_LIMIT')
    workspace_context.check_targets(task, reads + writes)
    reads = [_safe_name(name) for name in reads]
    writes = [_safe_name(name) for name in writes]
    can_create = set(writes)
    proposed = ws.commands(scope.get('allowed_commands', []))
    workspace_context.check_targets(task, [value for cmd in proposed for value in cmd['argv']])
    approved_reads = set(task['read_paths'])
    approved_writes = set(task['allowed_paths'])
    approved = approved_reads | approved_writes
    locked = task.get('locked_spec') or {}
    images = {row['path'] for row in locked.get('artifacts', []) if row['path'].lower().endswith('.png')}
    clauses = []
    for clause in _clauses(feedback):
        unquoted = _QUOTED.sub(lambda match: ' ' * len(match.group()), clause)
        negation = next((match for match in _ACTION.finditer(unquoted) if match.lastgroup == 'skip'), None)
        if negation:
            clause = clause[:negation.start()]
        if clause.strip():
            clauses.append(clause)
    planned_writes = set(writes)
    planned_reads = set(reads)
    old_commands = task['allowed_commands']
    manifest_text = None

    def targets(argv):
        nonlocal manifest_text
        workspace_context.check_targets(task, argv)
        if argv[0] != 'npm':
            return _targets(argv)
        if 'package.json' in approved_writes or 'package.json' in writes:
            raise ValueError(_CLARIFY)
        if manifest_text is None:
            baseline = task.get('baseline', {})
            try:
                if 'package.json' in baseline:
                    manifest_text = baseline['package.json']
                else:
                    contents, _ = workspace_context.read_source(task, ['package.json'])
                    manifest_text = contents['package.json']
            except (OSError, ValueError):
                raise ValueError(_CLARIFY) from None
        return _npm_targets(argv, manifest_text)

    proposed_targets = {name for command in proposed if not any(old['argv'] == command['argv'] for old in old_commands)
                        for name in targets(command['argv']) if name != 'package.json' or command['argv'][0] != 'npm'}
    with workspace_context.primary_source(task) as source:
        rankings, truncated = _lookup(source, clauses)
    inferred_commands = []
    parsed_requests = []
    unparsed_requests = 0
    for clause, (sources, tests) in zip(clauses, rankings):
        commands_in_clause = list(_prose_commands(clause))
        read_in_clause, write_in_clause = [], []
        mentions_image = False
        for start, name in _path_mentions(clause):
            workspace_context.check_targets(task, [name])
            actions = list(_ACTION.finditer(clause[:start]))
            name = _safe_name(name)
            if name in images:
                # This is a detached Goal output. It never becomes a source file.
                if task.get('stage_index') is not None and task['stage_index'] + 1 < len(locked['stages']):
                    raise ValueError('CHECKPOINT_SCOPE_LOCKED')
                mentions_image = True
                continue
            action = actions[-1].lastgroup if actions else 'read'
            if action in ('write', 'create'):
                write_in_clause.append(name)
                if action == 'create':
                    can_create.add(name)
            else:
                read_in_clause.append(name)
        action = _ACTION.search(clause)
        edit = action and action.lastgroup in ('create', 'write')
        needs_test = _TEST_INTENT.search(clause)
        request_matches = list(_REQUEST.finditer(clause))
        if request_matches:
            parsed_requests.extend(int(next(group for group in match.groups() if group is not None))
                                   for match in request_matches)
        elif _REQUEST_INTENT.search(clause):
            unparsed_requests += 1
        if action and not (read_in_clause or write_in_clause or mentions_image or needs_test or commands_in_clause):
            scoped_names = planned_writes if edit else planned_reads | planned_writes
            planned = _matches_proposed(scoped_names, clause)
            eligible = [hit for hit in sources if PurePosixPath(hit.path).suffix not in ('.md', '.txt')]
            match = _clear_hit(eligible, truncated)
            same_scope = [hit for hit in eligible if hit.path in approved_writes]
            if match and match.path not in approved_writes and match.filename_hits == 1:
                if any(len(hit.terms) >= len(match.terms) for hit in same_scope):
                    match = None
            if match and not planned:
                (write_in_clause if edit else read_in_clause).append(match.path)
            elif not match and not planned and _COMPONENT_NAME.search(clause):
                raise ValueError(_CLARIFY)
        if needs_test and not (commands_in_clause or _matches_proposed(proposed_targets, clause)):
            test = _clear_hit(tests, truncated)
            if test and not (_NEW_TEST.search(clause) and any(old['argv'] == test.argv for old in old_commands)):
                commands_in_clause.append(test.argv)
            elif (_NEW_TEST.search(clause) or not old_commands
                  or _specific_terms(clause) and not _CURRENT_TESTS_ZH.fullmatch(clause)):
                raise ValueError(_CLARIFY)
        additions = (set(write_in_clause) - approved_writes) | (set(read_in_clause) - approved)
        if _SCOPE_INTENT.search(clause) and not (additions or commands_in_clause):
            if not _matches_proposed(planned_writes if edit else planned_reads, clause):
                raise ValueError(_CLARIFY)
        reads.extend(read_in_clause)
        writes.extend(write_in_clause)
        inferred_commands.extend(commands_in_clause)
    requests = scope.get('additional_requests', 0)
    if type(requests) is not int or requests < 0 or requests + task['limits']['max_requests'] > 32:
        raise ValueError('INVALID_LIMITS')
    if len(parsed_requests) > 1 or parsed_requests and requests and parsed_requests[0] != requests:
        raise ValueError(_CLARIFY)
    if unparsed_requests and (unparsed_requests > 1 or parsed_requests or not requests):
        raise ValueError(_CLARIFY)
    if parsed_requests:
        requests = parsed_requests[0]
    if requests + task['limits']['max_requests'] > 32:
        raise ValueError('INVALID_LIMITS')

    for command in proposed:
        if any(old['id'] == command['id'] and old['argv'] != command['argv'] for old in old_commands):
            raise ValueError('DUPLICATE_COMMAND')
    commands = []
    for command in proposed + [_command(argv) for argv in inferred_commands]:
        if any(old['argv'] == command['argv'] for old in old_commands + commands):
            continue
        reads.extend(targets(command['argv']))
        commands.append(command)
    ws.commands(old_commands + commands)
    if images.intersection(reads + writes):
        raise ValueError('ARTIFACT_IMAGE_MUST_BE_DETACHED')
    writes = list(dict.fromkeys(name for name in writes if name not in approved_writes))
    reads = list(dict.fromkeys(name for name in reads if name not in approved and name not in writes))
    paths = approved | set(reads) | set(writes)
    if len(paths) > 64:
        raise ValueError('PATH_COUNT_LIMIT')
    added = [_safe_name(name) for name in reads + writes if name not in approved]
    if added:
        with workspace_context.primary_source(task) as source:
            baseline = task.get('baseline')
            if baseline is None:
                baseline, _ = workspace_context.source_snapshot(source, list(approved))
            snapshot, _ = workspace_context.source_snapshot(source, added)
        if manifest_text is not None and 'package.json' in snapshot and snapshot['package.json'] != manifest_text:
            raise ValueError(_CLARIFY)
        if any(content is None and name not in can_create for name, content in snapshot.items()):
            raise ValueError(_CLARIFY)
        if sum(len((content or '').encode()) for content in (baseline | snapshot).values()) > ws.MAX_TOTAL:
            raise ValueError('TOTAL_SIZE_LIMIT')
    default_reason = _default_reason(reads, writes, commands, requests)
    return {'read_paths': reads, 'allowed_paths': writes, 'allowed_commands': commands,
            'additional_requests': requests,
            'reason': (reason.strip() or default_reason) if default_reason else ''}
