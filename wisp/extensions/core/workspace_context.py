"""Task-selected references, accessed only through bounded host-owned reads."""
from collections import deque
from contextlib import contextmanager
import os
from pathlib import Path
import re
import stat
import sys
import unicodedata
import uuid

from . import workspace as ws
from .workspace_names import safe_entry, sensitive_component


AUTHORITY_KEYS = frozenset({'workspace_selection', 'workspace_contexts', 'workspace_roots',
                            'primary', 'references', 'repo', 'cwd', '_workspace_identities'})
MAX_REFERENCES = 16
MAX_ENTRIES = 512
MAX_RESULTS = 80
MAX_SCAN_BYTES = 1024 * 1024
MAX_DEPTH = 6
_SYSTEM = {'boot', 'dev', 'etc', 'lib', 'lib32', 'lib64', 'proc', 'root', 'run', 'sys', 'usr', 'var'}
_PRIVATE_KEY = re.compile(r'-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----')


def reject_authority(payload):
    if isinstance(payload, dict) and payload.keys() & AUTHORITY_KEYS:
        raise ValueError('WORKSPACE_SELECTION_IMMUTABLE')


def _identity(info):
    return [info.st_dev, info.st_ino]


def _identity_chain(root, code):
    try:
        out = []
        for part in reversed((root, *root.parents)):
            info = part.lstat()
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError(code)
            out.append(_identity(info))
        return out
    except OSError:
        raise ValueError(code) from None


def _root(path, state, home):
    code = 'INVALID_WORKSPACE_ROOT'
    if (not isinstance(path, str) or len(path) > 4096 or
            any(unicodedata.category(char).startswith('C') for char in path)):
        raise ValueError(code)
    root = Path(path)
    if (not root.is_absolute() or str(root) != path or '..' in root.parts or len(root.parts) < 3
            or root.parts[1].lower() in _SYSTEM or root == home
            or root == state or state in root.parents or root in state.parents
            or any(sensitive_component(part) for part in root.parts[1:])):
        raise ValueError(code)
    return _identity_chain(root, code)


def freeze(selection, state):
    if (not isinstance(selection, dict) or set(selection) != {'primary', 'references'}
            or not isinstance(selection['references'], list) or len(selection['references']) > MAX_REFERENCES):
        raise ValueError('INVALID_WORKSPACE_SELECTION')
    primary = selection['primary']
    references = selection['references'][:]
    home = Path.home()
    primary_chain = _root(primary, state, home) if primary is not None else []
    ref_chains = [_root(path, state, home) for path in references]
    identities = [chain[-1] for chain in ref_chains]
    if (len({tuple(item) for item in identities}) != len(references) or
            primary_chain and any(chain[-1] in primary_chain or primary_chain[-1] in chain for chain in ref_chains)):
        raise ValueError('WORKSPACE_ROLE_OVERLAP')
    return {'primary': primary, 'references': references}, {
        'primary': primary_chain[-1] if primary_chain else None, 'references': identities}


def _reference_id(index):
    return f'reference-{index + 1}'


def worker_references(task):
    return [{'id': _reference_id(index), 'label': Path(path).name}
            for index, path in enumerate(task.get('workspace_selection', {}).get('references', []))]


def check_targets(task, arguments):
    """Reject explicitly named reference targets before interpreting scope or argv."""
    selection = task.get('workspace_selection')
    if selection is None:
        return
    for index, root in enumerate(selection['references']):
        alias = _reference_id(index)
        for value in arguments:
            if not isinstance(value, str):
                continue
            for name in (root, alias):
                if re.search(r'(?<![\w./-])' + re.escape(name) + r'(?=$|[/\s\x22\x27`),])', value):
                    raise ValueError('REFERENCE_READ_ONLY')


def guard_primary(task, names=()):
    """Check the live primary directory and any already existing scope paths."""
    with primary_source(task) as source:
        if isinstance(source, PrimaryWorkspace):
            source.guard(names)


def _mount_id(fd):
    # st_dev misses bind mounts of a directory on the same filesystem.
    with open(f'/proc/self/fdinfo/{fd}', encoding='ascii') as stream:
        for line in stream:
            if line.startswith('mnt_id:'):
                return line.split(':', 1)[1].strip()
    raise ValueError('REFERENCE_ISOLATION_UNAVAILABLE')


@contextmanager
def _directory(root, identity, code='REFERENCE_UNAVAILABLE'):
    if sys.platform != 'linux':
        raise ValueError(code)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open('/', flags)
    try:
        try:
            for part in Path(root).parts[1:]:
                child = os.open(part, flags, dir_fd=fd)
                os.close(fd)
                fd = child
            if _identity(os.fstat(fd)) != identity:
                raise ValueError(code)
        except OSError:
            raise ValueError(code) from None
        yield fd
    finally:
        os.close(fd)


@contextmanager
def primary_source(task):
    """Pin the selected primary root, or use the original path for legacy cards."""
    selected = task.get('workspace_selection')
    if not selected or selected['primary'] is None:
        yield task['repo']
        return
    primary = selected['primary']
    code = 'PRIMARY_WORKSPACE_UNAVAILABLE'
    if primary != task['repo']:
        raise ValueError(code)
    identities = task['_workspace_identities']
    with _directory(primary, identities['primary'], code) as fd:
        yield PrimaryWorkspace(fd, identities['references'])


class PrimaryWorkspace:
    def __init__(self, fd, references):
        self.fd = fd
        self.mount = _mount_id(fd)
        self.references = references

    def _check_mount(self, fd):
        if _mount_id(fd) != self.mount:
            raise ValueError('PRIMARY_MOUNT_REJECTED')

    @contextmanager
    def _descend(self, folders, *, create=False):
        fd = os.dup(self.fd)
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        try:
            for part in folders:
                try:
                    child = os.open(part, flags, dir_fd=fd)
                except FileNotFoundError:
                    if not create:
                        yield None
                        return
                    try:
                        os.mkdir(part, mode=0o755, dir_fd=fd)
                    except FileExistsError:
                        # Always reopen and validate the actual directory.
                        pass
                    else:
                        os.fsync(fd)
                    child = os.open(part, flags, dir_fd=fd)
                os.close(fd)
                fd = child
                self._check_mount(fd)
                if _identity(os.fstat(fd)) in self.references:
                    raise ValueError('REFERENCE_READ_ONLY')
            yield fd
        finally:
            os.close(fd)

    @contextmanager
    def _parent(self, name, *, create=False):
        *parents, leaf = ws.relative(name).split('/')
        with self._descend(parents, create=create) as fd:
            yield fd, leaf

    @contextmanager
    def _file(self, parent, name):
        fd = None
        try:
            if parent is not None:
                try:
                    fd = os.open(name, os.O_PATH | os.O_NOFOLLOW, dir_fd=parent)
                except FileNotFoundError:
                    pass
                if fd is not None:
                    self._check_mount(fd)
                    info = os.fstat(fd)
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                        raise ValueError('REGULAR_SINGLE_LINK_FILE_REQUIRED')
            yield fd
        finally:
            if fd is not None:
                os.close(fd)

    @contextmanager
    def scan_folder(self, folder):
        folders = ws.relative(folder).split('/') if folder else ()
        with self._descend(folders) as parent:
            if parent is None:
                yield ()
            else:
                with os.scandir(parent) as entries:
                    yield entries

    def guard(self, names):
        for name in names:
            with self._parent(name) as (parent, leaf), self._file(parent, leaf):
                pass

    def _current(self, parent, leaf):
        with self._file(parent, leaf) as fd:
            if fd is None:
                return None, None
            mode = stat.S_IMODE(os.fstat(fd).st_mode)
            read_fd = os.open(f'/proc/self/fd/{fd}', os.O_RDONLY | os.O_NONBLOCK)
            with os.fdopen(read_fd, 'rb') as stream:
                data = stream.read(ws.MAX_FILE + 1)
            if len(data) > ws.MAX_FILE:
                raise ValueError('FILE_SIZE_LIMIT')
            text = data.decode('utf-8')
            if '\x00' in text:
                raise ValueError('BINARY_REJECTED')
            return text, mode

    def current(self, name):
        with self._parent(name) as (parent, leaf):
            return self._current(parent, leaf)

    def update(self, name, before, after):
        text, mode = after
        with self._parent(name, create=before[0] is None and text is not None) as (parent, leaf):
            if self._current(parent, leaf) != before:
                raise ValueError('SOURCE_CHANGED')
            if text is None:
                os.unlink(leaf, dir_fd=parent)
                os.fsync(parent)
                return
            temporary = '.wisp-apply-' + uuid.uuid4().hex
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
            try:
                with os.fdopen(fd, 'w', encoding='utf-8', newline='') as stream:
                    stream.write(text)
                    stream.flush()
                    os.fchmod(stream.fileno(), mode & 0o777)
                    os.fsync(stream.fileno())
                if self._current(parent, leaf) != before:
                    raise ValueError('SOURCE_CHANGED')
                os.replace(temporary, leaf, src_dir_fd=parent, dst_dir_fd=parent)
                os.fsync(parent)
            finally:
                try:
                    os.unlink(temporary, dir_fd=parent)
                except FileNotFoundError:
                    pass


def read_source(task, names):
    with primary_source(task) as source:
        return source_snapshot(source, names)


def source_snapshot(source, names):
    if not names:
        return {}, {}
    if not isinstance(source, PrimaryWorkspace):
        current = ws.snapshot(source, list(names))
        return current, ws.file_modes(source, current)
    if len(names) > 64 or len(set(names)) != len(names):
        raise ValueError('PATH_COUNT_LIMIT')
    values, modes = {}, {}
    for name in sorted(names):
        values[name], modes[name] = source.current(name)
    if sum(len((text or '').encode()) for text in values.values()) > ws.MAX_TOTAL:
        raise ValueError('TOTAL_SIZE_LIMIT')
    return values, modes


@contextmanager
def _open(root_fd, mount, name, *, directory=False):
    fd = os.dup(root_fd)
    try:
        parts = safe_entry(name).split('/') if name else []
        for index, part in enumerate(parts):
            flags = os.O_NOFOLLOW | (os.O_RDONLY | os.O_DIRECTORY if directory or index < len(parts) - 1 else os.O_PATH)
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
            if _mount_id(fd) != mount:
                raise ValueError('REFERENCE_MOUNT_REJECTED')
        yield fd
    except OSError:
        raise ValueError('REFERENCE_PATH_UNAVAILABLE') from None
    finally:
        os.close(fd)


def _read_data(root_fd, mount, name, limit):
    if not name:
        raise ValueError('INVALID_PATH')
    with _open(root_fd, mount, name) as path_fd:
        info = os.fstat(path_fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError('REFERENCE_FILE_REJECTED')
        if info.st_size > limit:
            raise ValueError('REFERENCE_SCAN_LIMIT' if limit < ws.MAX_FILE else 'FILE_SIZE_LIMIT')
        # O_PATH never opens a device; this proc descriptor pins the regular
        # file across any concurrent replacement of its directory entry.
        fd = os.open(f'/proc/self/fd/{path_fd}', os.O_RDONLY | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as stream:
            return stream.read(limit + 1)


def _decode(data):
    if len(data) > ws.MAX_FILE:
        raise ValueError('FILE_SIZE_LIMIT')
    try:
        content = data.decode('utf-8')
    except UnicodeError:
        raise ValueError('BINARY_REJECTED') from None
    if any(ord(char) < 32 and char not in '\t\r\n\f' for char in content):
        raise ValueError('BINARY_REJECTED')
    if _PRIVATE_KEY.search(content):
        raise ValueError('REFERENCE_PATH_EXCLUDED')
    return content


def _scan(root_fd, mount, path, query):
    results, folders = [], deque([(path, 0)])
    visited = consumed = 0
    truncated = False
    while folders:
        folder, depth = folders.popleft()
        with _open(root_fd, mount, folder, directory=True) as fd, os.scandir(fd) as entries:
            for entry in entries:
                visited += 1
                if visited > MAX_ENTRIES or len(results) >= MAX_RESULTS or consumed >= MAX_SCAN_BYTES:
                    return sorted(results, key=lambda row: row['path']), True
                name = f'{folder}/{entry.name}' if folder else entry.name
                try:
                    safe_entry(name)
                    if entry.is_dir(follow_symlinks=False):
                        with _open(root_fd, mount, name, directory=True):
                            pass
                        if query is None:
                            results.append({'path': name, 'kind': 'directory'})
                        elif depth < MAX_DEPTH:
                            folders.append((name, depth + 1))
                        else:
                            truncated = True
                        continue
                    data = _read_data(root_fd, mount, name, min(ws.MAX_FILE, MAX_SCAN_BYTES - consumed))
                    consumed += len(data)
                    if consumed > MAX_SCAN_BYTES:
                        return sorted(results, key=lambda row: row['path']), True
                    content = _decode(data)
                except (OSError, ValueError) as error:
                    truncated |= str(error) == 'REFERENCE_SCAN_LIMIT'
                    continue
                if query is None:
                    results.append({'path': name, 'kind': 'file'})
                elif _matches(results, name, content, query):
                    return sorted(results, key=lambda row: row['path']), True
    return sorted(results, key=lambda row: row['path']), truncated


def _matches(rows, name, content, query):
    for index, line in enumerate(content.splitlines(), start=1):
        if query in line.casefold():
            if len(rows) >= MAX_RESULTS:
                return True
            rows.append({'path': name, 'line': index, 'text': line[:500]})
    return False


def inspect_directory(fd, args, *, invalid='INVALID_WORKSPACE_INSPECTION'):
    """Bounded reads on a directory descriptor opened by a trusted workspace selector."""
    if not isinstance(args, dict) or args.get('action') not in ('list', 'read', 'search'):
        raise ValueError(invalid)
    action = args['action']
    fields = {'action', 'path'} | ({'query'} if action == 'search' else set())
    if set(args) - fields:
        raise ValueError(invalid)
    name = args.get('path')
    if name is not None:
        safe_entry(name)
    query = args.get('query')
    if action == 'search' and (not isinstance(query, str) or not query.strip() or len(query) > 200):
        raise ValueError('INVALID_QUERY')
    mount = _mount_id(fd)
    if action == 'read':
        return {'path': name, 'content': _decode(_read_data(fd, mount, name, ws.MAX_FILE))}
    if name and action == 'search':
        rows = []
        truncated = _matches(rows, name, _decode(_read_data(fd, mount, name, ws.MAX_FILE)), query.casefold())
    else:
        rows, truncated = _scan(fd, mount, name or '', query.casefold() if query is not None else None)
    return {'matches' if action == 'search' else 'entries': rows, 'truncated': truncated}


def tool(task, args):
    ident = args['reference_id']
    selection = task.get('workspace_selection', {})
    references = selection.get('references', [])
    allowed = {_reference_id(index): index for index in range(len(references))}
    if not isinstance(ident, str) or ident not in allowed:
        raise ValueError('REFERENCE_NOT_ALLOWED')
    if args.get('action') not in ('list', 'read', 'search'):
        raise ValueError('REFERENCE_READ_ONLY')
    index = allowed[ident]
    identity = task['_workspace_identities']['references'][index]
    with _directory(references[index], identity) as fd:
        details = {key: value for key, value in args.items() if key != 'reference_id'}
        return {'reference_id': ident, **inspect_directory(fd, details, invalid='INVALID_REFERENCE_TOOL')}
