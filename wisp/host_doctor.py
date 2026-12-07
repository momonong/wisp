"""Read-only diagnostics for a native Wisp profile. Report categories, never credentials."""
import filecmp
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
from contextlib import closing


def result(status, detail):
    return {'status': status, 'detail': detail}


def regular(path):
    return path.is_file() and not any(p.is_symlink() for p in (path, *path.parents))


def webapp_settings(home):
    path = home / 'config.yaml'
    if not regular(path):
        return None
    text = path.read_text(encoding='utf-8')
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        # Fresh Wisp configs are JSON-compatible. Adopted Hermes configs use YAML.
        import yaml
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError:
            raise ValueError('invalid Webapp settings') from None
    settings = data.get('webapp') if isinstance(data, dict) else None
    if not isinstance(settings, dict):
        return None
    return settings


def tcp_listeners():
    for filename, family in (('tcp', socket.AF_INET), ('tcp6', socket.AF_INET6)):
        table = Path('/proc/net') / filename
        if filename == 'tcp6' and not table.exists():
            continue
        for row in table.read_text(encoding='ascii').splitlines()[1:]:
            fields = row.split()
            if fields[3] != '0A':
                continue
            address, hexport = fields[1].split(':')
            packed = b''.join(int(address[i:i+8], 16).to_bytes(4, sys.byteorder)
                              for i in range(0, len(address), 8))
            yield socket.inet_ntop(family, packed), int(hexport, 16), fields[9]


def listener_status(home):
    cfg = webapp_settings(home)
    if cfg is None:
        return result('missing', 'webapp_config')
    if cfg.get('enabled') is not True:
        return result('missing', 'webapp_disabled')
    if cfg.get('host') != '127.0.0.1' or type(cfg.get('port')) is not int or not 0 < cfg['port'] <= 65535:
        return result('fail', 'unsafe_or_invalid_bind')
    listeners = list(tcp_listeners())
    by_port = [(host, inode) for host, port, inode in listeners if port == cfg['port']]
    if not by_port:
        return result('missing', 'not_listening')
    if any(host != '127.0.0.1' for host, inode in by_port):
        return result('fail', 'non_loopback_listener')
    pidfile = home / 'gateway.pid'
    if not regular(pidfile):
        return result('fail', 'owner_unverified')
    try:
        marker = json.loads(pidfile.read_bytes())
        pid = marker.get('pid') if isinstance(marker, dict) else marker
        if type(pid) is not int or pid <= 0:
            return result('fail', 'owner_unverified')
        owned = set()
        for fd in (Path('/proc') / str(pid) / 'fd').iterdir():
            try:
                target = os.readlink(fd)
            except FileNotFoundError:
                continue
            if target.startswith('socket:['):
                owned.add(target[8:-1])
    except (OSError, ValueError):
        return result('fail', 'owner_unverified')
    if any(inode not in owned for host, inode in by_port):
        return result('fail', 'owner_unverified')
    if any(host != '127.0.0.1' for host, port, inode in listeners if inode in owned):
        return result('fail', 'non_loopback_listener')
    return result('ok', 'gateway_loopback_only')


def frontend_status(home):
    backend = home / 'plugins/wisp-core/desktop/plugin.js'
    client = home / 'desktop-plugins/wisp-core/plugin.js'
    if not regular(backend) or not regular(client):
        return result('missing', 'frontend_pair_missing_or_linked')
    if backend.read_bytes() != client.read_bytes():
        return result('fail', 'frontend_mismatch')
    return result('ok', 'byte_identical')


def bundled_helper(name):
    root = Path(__file__).resolve().parent
    helper = root / (name + '.py')
    if not helper.exists():
        helper = root / 'extensions/core' / (name + '.py')
    spec = importlib.util.spec_from_file_location('wisp_native_' + name, helper)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def runtime_status(home):
    core = home / 'plugins/wisp-core'
    metadata = core / 'runtime.json'
    if not regular(metadata):
        return result('missing', 'runtime_metadata')
    support = bundled_helper('platform_support')
    runtime = json.loads(metadata.read_bytes())
    check = support.assess(runtime, require_runtime=True)
    if not check['ready']:
        return result('fail', check['issues'][0]['code'])
    # Cross-check both copies installed by install-core without executing a
    # potentially altered binary from a profile being diagnosed.
    bun = Path(runtime['bun'])
    sdk = Path(runtime['sdk'])
    modules = bun.parents[2] if len(bun.parents) > 2 else None
    if (modules is None or modules.name != 'node_modules'
            or bun != modules / 'bun/bin/bun.exe' or sdk != modules / '@opencode/sdk/dist/index.js'
            or not regular(bun) or not regular(sdk) or Path(runtime['worker']) != core / 'executor/opencode-worker.mjs'):
        return result('fail', 'unrecognized_runtime_layout')
    platform_package = modules / '@oven/bun-linux-x64'
    original = platform_package / 'bin/bun'
    if (not regular(original) or
            json.loads((platform_package / 'package.json').read_bytes()).get('version') != support.BUN_VERSION
            or not filecmp.cmp(bun, original, shallow=False)):
        return result('fail', 'bun_package_mismatch')
    return {**result('ok', 'pinned_versions'), 'bun': support.BUN_VERSION, 'opencode': support.SDK_VERSION}


def env_status(home):
    path = home / '.env'
    try:
        mode = path.lstat()
    except FileNotFoundError:
        return result('missing', 'env_absent')
    if not regular(path) or stat.S_IMODE(mode.st_mode) != 0o600 or mode.st_uid != os.geteuid():
        return result('fail', 'require_owner_regular_0600')
    return result('ok', 'owner_regular_0600')


def database_files(path):
    files = {}
    for suffix in ('', '-wal', '-journal'):
        candidate = path.with_name(path.name + suffix)
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode):
            raise ValueError('linked or invalid SQLite file')
        files[candidate] = (info.st_dev, info.st_ino, info.st_size,
                            info.st_mtime_ns, info.st_ctime_ns)
    return files


def sqlite_integrity(uri):
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as conn:
        conn.execute('PRAGMA query_only=ON')
        return conn.execute('PRAGMA integrity_check').fetchall() == [('ok',)]


def check_database(path):
    before = database_files(path)
    with path.open('rb') as handle:
        if handle.read(16) != b'SQLite format 3\0':
            return 'sqlite_integrity'
    try:
        if len(before) == 1:
            valid = sqlite_integrity(path.as_uri() + '?mode=ro&immutable=1')
        else:
            # Let SQLite replay a journal or reconstruct a WAL index only on
            # the private copy. Even mode=ro may create -shm beside a WAL.
            with tempfile.TemporaryDirectory(prefix='wisp-doctor-') as scratch:
                for source in before:
                    shutil.copyfile(source, Path(scratch) / source.name)
                copy = Path(scratch) / path.name
                valid = sqlite_integrity(copy.as_uri() + '?mode=rw')
    except sqlite3.DatabaseError:
        valid = False
    if database_files(path) != before:
        return 'database_changed_during_check'
    return None if valid else 'sqlite_integrity'


def databases_status(home):
    task_db = home / 'plugin-data/wisp-core/tasks.sqlite3'
    paths = {task_db}
    paths.update(home.glob('*.db'))
    paths.update(home.glob('*.sqlite'))
    paths.update(home.glob('*.sqlite3'))
    # Include plugin databases, excluding backups and task/project snapshots.
    paths.update((home / 'plugin-data').glob('*/*.sqlite3'))
    mail = task_db.parent / 'gmail/mail.sqlite3'
    if mail.exists() or mail.is_symlink():
        paths.add(mail)
    for path in sorted(paths):
        if not path.exists() and path == task_db:
            return result('missing', 'task_database_absent')
        if not regular(path):
            return result('fail', 'database_missing_or_linked')
        error = check_database(path)
        if error:
            return result('fail', error)
    return {**result('ok', 'sqlite_integrity'), 'count': len(paths)}


def diagnose(config, engine_environment):
    home = Path(config['hermes_home'])
    engine = subprocess.run([config['hermes'], '--version'], env=engine_environment,
                            capture_output=True, timeout=15)
    match = re.search(rb'(?im)\bHermes(?:[ -]Agent)?\s+v?(\d+\.\d+\.\d+)\b', engine.stdout)
    checks = {'engine': result('ok', match[1].decode('ascii')) if match and not engine.returncode
              else result('fail', 'engine_version_unavailable')}
    for name, fn in (('listener', listener_status), ('frontend', frontend_status),
                     ('runtime', runtime_status), ('env_permissions', env_status),
                     ('database', databases_status)):
        try:
            checks[name] = fn(home)
        except (OSError, ValueError, IndexError, KeyError, TypeError, ImportError, AttributeError,
                sqlite3.Error, subprocess.TimeoutExpired):
            checks[name] = result('fail', 'inspection_failed')
    # Read with the trusted CLI's implementation. Never execute a diagnosed profile's plugin.
    oauth = bundled_helper('gmail_oauth').GmailClient(home).status()
    if oauth['state'] in ('unsafe_client', 'unsafe_token'):
        checks['env_permissions'] = result('fail', oauth['state'])
    return {'schema': 1, 'ready': all(v['status'] == 'ok' for v in checks.values()), 'checks': checks,
            'capabilities':{'gmail_oauth':{'state':oauth['state'], 'ready':oauth['ready'], 'network_checked':False}}}
