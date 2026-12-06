"""Opt-in, pinned excerpts for Goal defaults. Never interpret a playbook as tool authority."""
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import re
import stat

_DOCUMENTS = {'AGENTS.md', 'guides/engineering.md', 'guides/collaboration.md'}
_LIMIT = 256 * 1024


def _read(home, relative):
    # Only internal, validated path components reach this function. Pin each
    # directory descriptor so a swapped link cannot redirect a subsequent read.
    with ExitStack() as stack:
        directory = None
        parts = (*home.parts, *relative.split('/'))
        for index, name in enumerate(parts):
            last = index == len(parts) - 1
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            fd = os.open(name, flags if last else flags | os.O_DIRECTORY, dir_fd=directory)
            stack.callback(os.close, fd)
            directory = fd
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
                or info.st_mode & stat.S_IWOTH or info.st_size > _LIMIT):
            raise ValueError('GOAL_PLAYBOOK_UNSAFE')
        with os.fdopen(fd, 'rb', closefd=False) as stream:
            raw = stream.read(_LIMIT + 1)
        if len(raw) != info.st_size:
            raise ValueError('GOAL_PLAYBOOK_CHANGED')
        return raw


def excerpt(spec):
    if not isinstance(spec, dict) or set(spec) != {'commit', 'document', 'line', 'sha256', 'date'}:
        raise ValueError('GOAL_PLAYBOOK_INVALID')
    commit, document, line = spec['commit'], spec['document'], spec['line']
    if (not isinstance(commit, str) or not re.fullmatch('[0-9a-f]{40}', commit)
            or not isinstance(document, str) or document not in _DOCUMENTS
            or type(line) is not int or line < 1):
        raise ValueError('GOAL_PLAYBOOK_INVALID')
    home = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex')
    if not home.is_absolute() or '..' in home.parts:
        raise ValueError('GOAL_PLAYBOOK_UNSAFE')
    base = f'agent-playbook/versions/{commit}/'
    try:
        core = _read(home, 'AGENTS.md')
        header = f'<!-- agent-playbook guides-commit: {commit} -->'.encode()
        if core.splitlines()[:1] != [header] or _read(home, base + 'SOURCE_COMMIT').strip() != commit.encode():
            raise ValueError('GOAL_PLAYBOOK_CHANGED')
        data = core if document == 'AGENTS.md' else _read(home, base + document)
        if hashlib.sha256(data).hexdigest() != spec['sha256']:
            raise ValueError('GOAL_PLAYBOOK_CHANGED')
        text = data.decode('utf-8').splitlines()[line - 1].removeprefix('- ').replace('**', '')
    except (OSError, UnicodeError, IndexError):
        raise ValueError('GOAL_PLAYBOOK_UNAVAILABLE') from None
    return {'text': text, 'source': {'title': 'Agent Playbook', 'date': spec['date'],
            'reference': f'{document}:{line} · {commit}'}}
