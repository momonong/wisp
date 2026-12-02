"""Background tick or one-time operator adoption. Output contains counts and states only."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys


def installed_package():
    root = Path(__file__).resolve().parent
    if root.name != 'wisp-core' or root.parent.name != 'plugins':
        raise ValueError('CASE_INSTALLED_PROFILE_REQUIRED')
    name = '_wisp_case_runner'
    spec = importlib.util.spec_from_file_location(name, root / '__init__.py', submodule_search_locations=[str(root)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return name, root.parent.parent


def read_private(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, encoding='utf-8') as stream:
        meta = os.fstat(stream.fileno())
        if (not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_mode & 0o077
                or meta.st_size > 4_000_000):
            raise ValueError('CASE_PRIVATE_EXPORT_REQUIRED')
        return json.load(stream)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('poll')
    adoption = commands.add_parser('adopt')
    adoption.add_argument('task_id')
    adoption.add_argument('private_thread_export', type=Path)
    relay = commands.add_parser('relay', help='Read a freshly verified Gmail connector thread on standard input')
    relay.add_argument('task_id')
    args = parser.parse_args()
    try:
        name, home = installed_package()
        cases = importlib.import_module(name + '.case_lifecycle').CaseStore(home / 'plugin-data/wisp-core/tasks.sqlite3')
        if args.command == 'poll':
            service = importlib.import_module(name + '.case_mail').CaseMailService(home, cases)
            print(json.dumps(service.poll_due()))
        elif args.command == 'relay':
            if sys.stdin.isatty():
                raise ValueError('CASE_PIPE_REQUIRED')
            raw = sys.stdin.buffer.read(4_000_001)
            if len(raw)>4_000_000:
                raise ValueError('CASE_THREAD_EXPORT_TOO_LARGE')
            case = importlib.import_module(name + '.case_legacy').relay(cases, home, args.task_id, json.loads(raw))
            print(json.dumps({'lifecycle_state':case['lifecycle_state'], 'has_draft':bool(case['draft'])}))
        else:
            envelope = read_private(args.private_thread_export)
            case = importlib.import_module(name + '.case_legacy').adopt(cases, home, args.task_id, envelope)
            print(json.dumps({'lifecycle_state':case['lifecycle_state'], 'has_draft':bool(case['draft'])}))
    except (ImportError, OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        print('Wisp case operation failed. Check the installed profile and local receipts.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
