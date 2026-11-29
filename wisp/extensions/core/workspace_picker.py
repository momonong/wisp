"""Profile-local folder choices, restricted to the desktop workspace roots."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
import time

from .workspace_names import safe_entry, sensitive_component

MAX_PATH = 4096
MAX_REFERENCES = 16
_MAX_RECENT = 16
_MAX_BOOKMARKS = 32
_MAX_LISTED = 200
_MAX_SCANNED = 4096
_DIRECTORY_FLAGS = os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0)
_MOUNT_REJECTED = 'WORKSPACE_MOUNT_REJECTED'
_ISOLATION_UNAVAILABLE = 'WORKSPACE_ISOLATION_UNAVAILABLE'


def _visible(name):
    try:
        safe_entry(name)
    except ValueError:
        return False
    return True


def _mount_id(fd):
    # st_dev alone cannot detect a same-filesystem bind mount.
    try:
        with open(f'/proc/self/fdinfo/{fd}', encoding='ascii') as stream:
            for line in stream:
                if line.startswith('mnt_id:'):
                    value = line.split(':', 1)[1].strip()
                    if value.isdecimal():
                        return int(value)
                    break
    except (OSError, UnicodeError):
        raise ValueError(_ISOLATION_UNAVAILABLE) from None
    raise ValueError(_ISOLATION_UNAVAILABLE)


def _open_child(parent, name, mount):
    child = os.open(name, _DIRECTORY_FLAGS, dir_fd=parent)
    try:
        if _mount_id(child) != mount:
            raise ValueError(_MOUNT_REJECTED)
    except BaseException:
        os.close(child)
        raise
    return child


@contextmanager
def _open_directory(root, path):
    # The allowed root's parent is the mount anchor. This permits a separate
    # home filesystem while rejecting a mount on the allowed root itself.
    if (sys.platform != 'linux' or not getattr(os, 'O_NOFOLLOW', 0) or not getattr(os, 'O_DIRECTORY', 0) or
            os.open not in os.supports_dir_fd or os.scandir not in os.supports_fd):
        raise ValueError(_ISOLATION_UNAVAILABLE)
    try:
        fd = os.open(root.anchor, _DIRECTORY_FLAGS)
    except OSError:
        raise ValueError('WORKSPACE_PATH_UNAVAILABLE') from None
    try:
        try:
            for part in root.parent.parts[1:]:
                child = os.open(part, _DIRECTORY_FLAGS, dir_fd=fd)
                os.close(fd)
                fd = child
            mount = _mount_id(fd)
            for part in path.relative_to(root.parent).parts:
                child = _open_child(fd, part, mount)
                os.close(fd)
                fd = child
        except OSError:
            raise ValueError('WORKSPACE_PATH_UNAVAILABLE') from None
        yield fd, mount
    finally:
        os.close(fd)


class WorkspacePicker:
    def __init__(self, store, *, roots=None):
        self.store = store
        self.private_root = store.root
        if store.root.name == 'wisp-core' and store.root.parent.name == 'plugin-data':
            self.private_root = store.root.parent.parent
        home = Path.home()
        self.documents = home / 'Documents'
        candidates = (home / 'projects', self.documents) if roots is None else roots
        self.roots = tuple(dict.fromkeys(Path(root) for root in candidates))
        if any(not root.is_absolute() or root == home or root == Path(root.anchor) or
               '..' in root.parts or not _visible(root.name) for root in self.roots):
            raise ValueError('WORKSPACE_ROOT_INVALID')
        with store.connection() as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS workspace_selection (session TEXT PRIMARY KEY, body TEXT NOT NULL)')
            conn.execute('CREATE TABLE IF NOT EXISTS workspace_recent (path TEXT PRIMARY KEY, touched INTEGER NOT NULL)')
            conn.execute('CREATE TABLE IF NOT EXISTS workspace_bookmarks (path TEXT PRIMARY KEY)')

    @staticmethod
    def validate_session(session):
        if not isinstance(session, str) or not 1 <= len(session) <= 256 or any(ord(c) < 32 for c in session):
            raise ValueError('WORKSPACE_SESSION_INVALID')
        return session

    def _path(self, value, *, selecting=False):
        if not isinstance(value, str) or not 1 <= len(value) <= MAX_PATH or '\x00' in value:
            raise ValueError('WORKSPACE_PATH_DENIED')
        path = Path(value)
        if not path.is_absolute() or str(path) != value or '..' in path.parts:
            raise ValueError('WORKSPACE_PATH_DENIED')
        root = next((root for root in self.roots if path.is_relative_to(root)), None)
        if (root is None or path.is_relative_to(self.private_root) or
                any(sensitive_component(part) for part in root.parts[1:]) or
                any(not _visible(part) for part in path.relative_to(root).parts)):
            raise ValueError('WORKSPACE_PATH_DENIED')
        if selecting and not self._selectable(path, root):
            raise ValueError('WORKSPACE_PATH_DENIED')
        return path, root

    def _selectable(self, path, root):
        # The Projects collection is for navigation. Documents may itself hold
        # the files the user wants to use directly.
        return (path != root or root == self.documents) and not self.private_root.is_relative_to(path)

    @contextmanager
    def open_selected_directory(self, value):
        """Pin a permitted selectable directory for a bounded filesystem operation."""
        path, root = self._path(value, selecting=True)
        with _open_directory(root, path) as (fd, _):
            yield fd

    def _checked(self, value, *, selecting=False):
        path, root = self._path(value, selecting=selecting)
        with _open_directory(root, path):
            return path

    def _available(self, value, *, selecting=False, require_isolation=False):
        try:
            self._checked(value, selecting=selecting)
        except ValueError as error:
            if require_isolation and str(error) == _ISOLATION_UNAVAILABLE:
                raise
            return False
        return True

    def validate_selection(self, primary, references):
        if not isinstance(references, list) or len(references) > MAX_REFERENCES:
            raise ValueError('WORKSPACE_REFERENCES_INVALID')
        main = self._checked(primary, selecting=True) if primary is not None else None
        refs = [self._checked(path, selecting=True) for path in references]
        if len(set(refs)) != len(refs):
            raise ValueError('WORKSPACE_REFERENCE_DUPLICATE')
        if main is not None and any(ref.is_relative_to(main) or main.is_relative_to(ref) for ref in refs):
            raise ValueError('WORKSPACE_ROLES_OVERLAP')
        return {'primary': str(main) if main is not None else None, 'references': [str(ref) for ref in refs]}

    def _stored_selection(self, conn, session_id):
        row = conn.execute('SELECT body FROM workspace_selection WHERE session=?', (self.validate_session(session_id),)).fetchone()
        return json.loads(row[0]) if row else {'primary': None, 'references': []}

    def selection(self, session_id):
        with self.store.connection(immediate=False) as conn:
            current = self._stored_selection(conn, session_id)
        try:
            return self.validate_selection(**current)
        except ValueError:
            # An unavailable primary must never silently switch a new task into
            # daily mode. The picker displays the remaining paths for recovery.
            raise ValueError('WORKSPACE_SELECTION_UNAVAILABLE') from None

    def set_selection(self, session_id, primary, references):
        session_id = self.validate_session(session_id)
        selection = self.validate_selection(primary, references)
        paths = ([selection['primary']] if selection['primary'] is not None else []) + selection['references']
        with self.store.connection() as conn:
            conn.execute('INSERT INTO workspace_selection VALUES (?,?) ON CONFLICT(session) DO UPDATE SET body=excluded.body',
                         (session_id, json.dumps(selection)))
            now = time.time_ns()
            conn.executemany('INSERT INTO workspace_recent VALUES (?,?) ON CONFLICT(path) DO UPDATE SET touched=excluded.touched',
                             [(path, now - index) for index, path in enumerate(paths)])
            conn.execute('DELETE FROM workspace_recent WHERE path IN (SELECT path FROM workspace_recent '
                         'ORDER BY touched DESC, path LIMIT -1 OFFSET ?)', (_MAX_RECENT,))
        return selection

    def set_bookmark(self, path, enabled):
        if not isinstance(enabled, bool):
            raise ValueError('WORKSPACE_BOOKMARK_INVALID')
        with self.store.connection() as conn:
            if not enabled:
                target, _ = self._path(path, selecting=True)
                conn.execute('DELETE FROM workspace_bookmarks WHERE path=?', (str(target),))
                return
            target = str(self._checked(path, selecting=True))
            paths = [row[0] for row in conn.execute('SELECT path FROM workspace_bookmarks')]
            if target in paths:
                return
            if len(paths) >= _MAX_BOOKMARKS:
                stale = [(item,) for item in paths if not self._available(item, selecting=True)]
                conn.executemany('DELETE FROM workspace_bookmarks WHERE path=?', stale)
                if len(paths) - len(stale) >= _MAX_BOOKMARKS:
                    raise ValueError('WORKSPACE_BOOKMARK_LIMIT')
            conn.execute('INSERT INTO workspace_bookmarks VALUES (?)', (target,))

    def state(self, session_id):
        with self.store.connection(immediate=False) as conn:
            stored = self._stored_selection(conn, session_id)
            recent = [row[0] for row in conn.execute('SELECT path FROM workspace_recent ORDER BY touched DESC, path')]
            bookmarks = [row[0] for row in conn.execute('SELECT path FROM workspace_bookmarks ORDER BY path')]
        selection = {
            'primary': stored['primary'] if self._available(stored['primary'], selecting=True) else None,
            'references': [path for path in stored['references'] if self._available(path, selecting=True)],
        }
        return {'selection': selection, 'selection_unavailable': stored != selection,
                'recent': [path for path in recent if self._available(path, selecting=True)],
                'bookmarks': [path for path in bookmarks if self._available(path, selecting=True)]}

    def browse(self, value=None):
        if value is None:
            roots = [root for root in self.roots if self._available(str(root), require_isolation=True)]
            return {'path': None, 'parent': None, 'selectable': False, 'truncated': False,
                    'directories': [self._row(root, root) for root in roots]}
        path, root = self._path(value)
        directories = []
        truncated = False
        try:
            with _open_directory(root, path) as (opened, mount), os.scandir(opened) as entries:
                for count, entry in enumerate(entries):
                    if count == _MAX_SCANNED:
                        truncated = True
                        break
                    child = path / entry.name
                    if len(str(child)) > MAX_PATH or not _visible(entry.name) or child.is_relative_to(self.private_root):
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            fd = _open_child(opened, entry.name, mount)
                            os.close(fd)
                            directories.append(child)
                    except (FileNotFoundError, NotADirectoryError, PermissionError):
                        continue
                    except ValueError as error:
                        if str(error) != _MOUNT_REJECTED:
                            raise
        except (OSError, RuntimeError, UnicodeError):
            raise ValueError('WORKSPACE_PATH_UNAVAILABLE') from None
        directories.sort(key=lambda child: (child.name.casefold(), child.name))
        return {'path': str(path), 'parent': str(path.parent) if path != root else None,
                'selectable': self._selectable(path, root), 'truncated': truncated or len(directories) > _MAX_LISTED,
                'directories': [self._row(child, root) for child in directories[:_MAX_LISTED]]}

    def _row(self, path, root):
        return {'name': path.name, 'path': str(path), 'selectable': self._selectable(path, root)}
