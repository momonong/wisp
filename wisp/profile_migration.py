"""Offline Linux profile migration. The launcher config is the commit point."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
import ctypes
from datetime import datetime, timezone
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
from uuid import uuid4


STALE_GATEWAY_FILES = {Path('gateway.pid'), Path('gateway_state.json')}
CORE = Path('plugins/wisp-core')
DESKTOP_PACKAGE = Path('desktop-plugins/wisp-core/.hermes-package.json')
INTEGRATION_BACKUPS = Path('plugin-data/wisp-core/integrations')
BACKUP_BINDING = '.wisp-migrated-backup.json'
# Same bound as integration.read_manifest, for the original v5 manifest bytes.
MAX_INTEGRATION_MANIFEST = 24 * 1024 * 1024 + 65536
PM_INSTALL = r'installs/[0-9a-f]{16}'
PM_VENV = re.compile(PM_INSTALL + r'/(?:environments/[0-9a-f]{32}/venv|pm-runtime/generations/[0-9a-f]{32})')
PNPM_PROJECT = re.compile(r'cache/pnpm/store/v[0-9]+/projects/[0-9a-f]{32}')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def json_bytes(content):
    return (json.dumps(content, ensure_ascii=False, indent=2) + '\n').encode()


def safe_path(path):
    path = Path(os.path.abspath(path))
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise ValueError(f'路徑不得經過 symlink：{path}')
    return path


def exists(path):
    return path.exists() or path.is_symlink()


def read_small(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > 1024 * 1024:
            raise ValueError(f'設定或狀態檔無效：{path.name}')
        return handle.read(1024 * 1024 + 1)


def read_object(path):
    try:
        data = json.loads(read_small(path))
    except (ValueError, UnicodeError):
        raise ValueError(f'設定或狀態檔無效：{path.name}') from None
    if not isinstance(data, dict):
        raise ValueError(f'設定或狀態檔無效：{path.name}')
    return data


@contextmanager
def directory_lock(path, operation):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, operation)
        yield fd
    finally:
        os.close(fd)


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def private_write(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def atomic_metadata(path, data):
    fd, name = tempfile.mkstemp(prefix='.wisp-migrate-', dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, 'wb') as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        sync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def create_parents(path):
    missing = []
    while not exists(path):
        missing.append(path)
        path = path.parent
    for directory in reversed(missing):
        directory.mkdir(exist_ok=True, mode=0o700)
        sync_directory(directory.parent)


def rename_new(source, destination):
    # rename(2) can replace an empty directory created by a different process.
    renameat2 = ctypes.CDLL(None, use_errno=True).renameat2
    if renameat2(-100, os.fsencode(source), -100, os.fsencode(destination), 1):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), destination)
    sync_directory(destination.parent)
    if source.parent != destination.parent:
        sync_directory(source.parent)


def journal_path(config):
    return config.with_name(f'.{config.name}.profile-migration.json')


@contextmanager
def launch_guard(config, load_config, *, inherit_home_lock=False):
    with directory_lock(config.parent, fcntl.LOCK_SH), ExitStack() as locks:
        if exists(journal_path(config)):
            raise ValueError('Profile 遷移尚待恢復，請先執行 wisp migrate-profile。')
        selected = load_config(config)
        home = Path(selected['hermes_home']).resolve()
        try:
            home_fd = locks.enter_context(directory_lock(home, fcntl.LOCK_SH | fcntl.LOCK_NB))
        except BlockingIOError:
            raise ValueError('此 profile 正在遷移中，請結束後再試。') from None
        if inherit_home_lock:
            # A foreground systemd service replaces itself with Hermes. Keep the
            # profile busy across exec, but leave the configuration directory free.
            os.set_inheritable(home_fd, True)
        yield selected


def identity(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    return [info.st_dev, info.st_ino]


def fingerprint(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def source_changed():
    return ValueError('遷移期間來源 profile 有變動，請停止使用該 profile 後再試。')


def gateway_idle(source, config):
    pids = set()
    for name in sorted(STALE_GATEWAY_FILES):
        path = source / name
        if not exists(path):
            continue
        try:
            marker = json.loads(read_small(path))
        except (ValueError, UnicodeError):
            raise ValueError(f'無法確認 gateway 狀態：{name}') from None
        pid = marker.get('pid') if isinstance(marker, dict) else marker
        if type(pid) is int and pid > 0:
            pids.add(pid)
    engine = Path(config['hermes']).name
    desktop = Path((config.get('desktop') or {}).get('executable', 'electron')).name
    names = {engine, desktop, 'hermes', 'electron', 'node', 'bun', 'bun.exe', 'opencode-worker.mjs'}
    for process in Path('/proc').iterdir():
        if not process.name.isdigit() or int(process.name) == os.getpid():
            continue
        pid = int(process.name)
        try:
            if pid not in pids and process.stat().st_uid != os.geteuid():
                continue
            command = (process / 'cmdline').read_bytes()
            if not command:  # Exited/zombie or a kernel thread.
                continue
            looks_like_engine = any(
                os.fsdecode(arg.rsplit(b'/', 1)[-1]) in names
                or arg == b'gateway' or arg.startswith(b'gateway.')
                for arg in command.split(b'\0')
            )
            if not looks_like_engine and pid not in pids:
                continue
            variables = (process / 'environ').read_bytes().split(b'\0')
            home = next((os.fsdecode(item.partition(b'=')[2]) for item in variables
                         if item.startswith(b'HERMES_HOME=')), None)
            if home and Path(home).resolve() == source:
                raise ValueError('此 profile 的 gateway 或 Desktop 仍有活動程序，請關閉後再遷移。')
            if not home and looks_like_engine and pid in pids:
                raise ValueError('無法確認 gateway 程序是否已停止。')
        except (FileNotFoundError, ProcessLookupError):
            continue
        except (PermissionError, RuntimeError):
            if pid in pids:
                raise ValueError('無法確認 gateway 程序是否已停止。') from None


def open_source_file(name, parent_fd, expected, write=False):
    flags = (os.O_RDWR if write else os.O_RDONLY) | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(name, flags, dir_fd=parent_fd)
    if fingerprint(os.fstat(fd)) != fingerprint(expected):
        os.close(fd)
        raise source_changed()
    return fd


def lock_database(name, parent_fd, info, files):
    fd = open_source_file(name, parent_fd, info, write=True)
    files.callback(os.close, fd)
    try:
        # SQLite's Unix VFS uses byte-range locks here in rollback and WAL modes.
        # No database connection touches the source or its WAL/shm files.
        fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, 512, 0x40000000, os.SEEK_SET)
    except OSError as error:
        if error.errno not in (errno.EACCES, errno.EAGAIN):
            raise
        raise ValueError('SQLite 資料庫仍在使用中，請結束連線後再遷移。') from None
    return fd


def managed_python(source, venv, config):
    fields = dict(line.split(' = ', 1) for line in config.decode().splitlines() if ' = ' in line)
    home = Path(fields.get('home', ''))
    version = fields.get('version_info', '')
    if (fields.get('hermes-pm-built') != 'true' or fields.get('relocatable') != 'true'
            or fields.get('implementation') != 'CPython' or not re.fullmatch(r'3\.\d+\.\d+', version)
            or not re.fullmatch(r'python-' + re.escape(version) + r'\+\d{8}-linux-[a-z0-9_-]+', home.parent.name)):
        return None
    pin = Path('tools') / home.parent.name / 'bin'
    if home not in (source / pin, Path.home() / '.hermes' / pin):
        return None
    binary = pin / ('python' + version.rsplit('.', 1)[0])
    # Never open or copy the machine interpreter. Bind to this profile's own pinned tool.
    local = safe_path(source / binary)
    if not local.is_file() or not os.access(local, os.X_OK):
        raise ValueError(f'Profile 缺少對應的受管 Python：{venv}')
    return home, binary


def portable_python_link(source, relative, raw):
    venv = relative.parent.parent
    if (relative.parent.name != 'bin' or not re.fullmatch(r'python(?:3(?:\.\d+)?)?', relative.name)
            or not PM_VENV.fullmatch(venv.as_posix())):
        return None
    # uv's secondary names point to the primary link. Validate its lexical target too.
    if raw == 'python' and relative.name != 'python':
        primary = source / relative.parent / 'python'
        if not primary.is_symlink():
            return None
        raw = os.readlink(primary)
    if not Path(raw).is_absolute():
        return None
    cfg = source / venv / 'pyvenv.cfg'
    binding = managed_python(source, venv, read_small(safe_path(cfg))) if exists(cfg) else None
    if binding:
        home, binary = binding
        names = ('python', 'python3', binary.name)
        if relative.name in names and Path(raw).parent == home and Path(raw).name in names:
            return os.path.relpath(binary, relative.parent)
    return None


def validate_link(source, relative, raw):
    link = source / relative
    target = Path(raw) if os.path.isabs(raw) else link.parent / raw
    normalized = Path(os.path.abspath(target))
    if (PNPM_PROJECT.fullmatch(relative.as_posix()) and not normalized.is_relative_to(source)
            and relative.name == digest(os.fsencode(normalized))[:32]):
        # pnpm recreates this checkout index. Do not read or reproduce its external link.
        return None
    portable = portable_python_link(source, relative, raw)
    if portable is not None:
        return portable
    try:
        resolved = target.resolve()
    except (RuntimeError, OSError):
        raise ValueError(f'無法解析 profile symlink：{relative}') from None
    if (relative.name == '.env' or not normalized.is_relative_to(source)
            or not resolved.is_relative_to(source)):
        raise ValueError(f'不安全的 profile symlink：{relative}')
    if os.path.isabs(raw):
        return os.path.relpath(resolved, link.parent) if '..' in target.parts else os.path.relpath(target, link.parent)
    return raw


def install_idle(source, files):
    path = source / 'plugin-data/wisp-core/install.lock'
    if not exists(path):
        return
    safe_path(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    files.callback(os.close, fd)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        raise ValueError('Wisp core 的安裝鎖不是一般檔案。')
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise ValueError('Wisp core 正在安裝，請完成後再遷移。') from None


def copy_file(fd, target, info):
    mode = 0o600 if target.name == '.env' else stat.S_IMODE(info.st_mode) & 0o777
    with target.open('xb') as output:
        offset = 0
        while chunk := os.pread(fd, 1024 * 1024, offset):
            output.write(chunk)
            offset += len(chunk)
        output.flush()
        os.fchmod(output.fileno(), mode)
        os.utime(output.fileno(), ns=(info.st_atime_ns, info.st_mtime_ns))
        os.fsync(output.fileno())


def scan(source, source_fd, files, stage=None, *, verify_only=False):
    snapshot = {}
    directories = []

    def on_error(error):
        raise error

    for root, subdirs, names, parent_fd in os.fwalk('.', dir_fd=source_fd, onerror=on_error):
        path = Path(root)
        info = os.fstat(parent_fd)
        snapshot[path] = fingerprint(info)
        if stage and path != Path('.'):
            (stage / path).mkdir(mode=0o700)
            directories.append((stage / path, info))
        for name in sorted(subdirs + names):
            relative = path / name
            info = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
            snapshot[relative] = fingerprint(info)
            if stat.S_ISDIR(info.st_mode):
                continue
            if stat.S_ISLNK(info.st_mode):
                raw = os.readlink(name, dir_fd=parent_fd)
                target = validate_link(source, relative, raw)
                if stage and target is not None:
                    (stage / relative).symlink_to(target)
                continue
            if not stat.S_ISREG(info.st_mode):
                raise ValueError(f'Profile 含特殊檔案，請先關閉使用中的程序：{relative}')
            if verify_only or relative in STALE_GATEWAY_FILES:
                continue
            with os.fdopen(open_source_file(name, parent_fd, info), 'rb') as handle:
                is_db = handle.read(16) == b'SQLite format 3\0'
                if stage and not is_db:
                    copy_file(handle.fileno(), stage / relative, info)
            if is_db:
                fd = lock_database(name, parent_fd, info, files)
                if stage:
                    copy_file(fd, stage / relative, info)
    for path, info in reversed(directories):
        os.chmod(path, stat.S_IMODE(info.st_mode) & 0o777)
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
        sync_directory(path)
    return snapshot


def rebase_fields(obj, keys, source, destination):
    changed = False
    for key in keys:
        raw = obj.get(key)
        if not isinstance(raw, str) or not Path(raw).is_absolute():
            continue
        candidate = Path(os.path.abspath(raw))
        if not candidate.is_relative_to(source):
            try:
                candidate = candidate.resolve()
            except RuntimeError:
                raise ValueError(f'無法解析設定路徑：{key}') from None
        if candidate.is_relative_to(source):
            obj[key] = str(destination / candidate.relative_to(source))
            changed = True
    return changed


def migrated_config(config, source, destination):
    new = dict(config)
    rebase_fields(new, ('hermes', 'hermes_home', 'desktop_data', 'webapp_dist'), source, destination)
    new['hermes_home'] = str(destination)
    if new.get('desktop') is not None:
        new['desktop'] = dict(new['desktop'])
        rebase_fields(new['desktop'], ('executable', 'app', 'hermes_root', 'cwd'), source, destination)
    return json_bytes(new)


def relocate_hermes_environments(source, stage, destination):
    installs = source / 'installs'
    if not installs.is_dir():
        return
    for install in safe_path(installs).iterdir():
        if not re.fullmatch(r'[0-9a-f]{16}', install.name) or install.is_symlink() or not install.is_dir():
            continue
        facts_path = install / 'facts.json'
        if exists(facts_path):
            facts = read_object(facts_path)
            packages = facts.get('packages')
            venv = packages.get('venv') if isinstance(packages, dict) else None
            environment = venv.get('environment') if isinstance(venv, dict) else None
            if isinstance(environment, str) and Path(environment).is_relative_to(install / 'environments'):
                relative = Path(environment).relative_to(source)
                if PM_VENV.fullmatch(relative.as_posix()) and stage:
                    venv['environment'] = str(destination / relative)
                    atomic_metadata(stage / facts_path.relative_to(source), json_bytes(facts))
        for pattern in ('environments/*/venv/pyvenv.cfg', 'pm-runtime/generations/*/pyvenv.cfg'):
            for cfg in install.glob(pattern):
                relative = cfg.relative_to(source)
                if not PM_VENV.fullmatch(relative.parent.as_posix()):
                    continue
                data = read_small(safe_path(cfg))
                binding = managed_python(source, relative.parent, data)
                if binding and stage:
                    new_home = os.fsencode(destination / binding[1].parent)
                    updated = re.sub(rb'(?m)^home = [^\r\n]+', lambda _: b'home = ' + new_home, data)
                    atomic_metadata(stage / relative, updated)


def relocate_managed_files(original, stage, source, destination):
    relocate_hermes_environments(source, stage, destination)
    if exists(original / DESKTOP_PACKAGE):
        marker = read_object(original / DESKTOP_PACKAGE)
        if rebase_fields(marker, ('source',), source, destination) and stage:
            atomic_metadata(stage / DESKTOP_PACKAGE, json_bytes(marker))
    runtime_path = CORE / 'runtime.json'
    receipt_path = CORE / '.wisp-install.json'
    receipt = read_object(original / receipt_path) if exists(original / receipt_path) else None
    receipt_changed = receipt is not None and rebase_fields(receipt, ('runtime',), source, destination)
    if exists(original / runtime_path):
        runtime = read_object(original / runtime_path)
        if rebase_fields(runtime, ('bun', 'sdk', 'worker'), source, destination):
            new_runtime = json_bytes(runtime)
            if receipt is not None:
                hashes = receipt.get('files')
                if not isinstance(hashes, dict) or hashes.get('runtime.json') != digest(read_small(original / runtime_path)):
                    raise ValueError('受管插件 runtime.json 校驗與安裝收據不符。')
                hashes['runtime.json'] = digest(new_runtime)
                receipt_changed = True
            if stage:
                atomic_metadata(stage / runtime_path, new_runtime)
    if receipt_changed and stage:
        atomic_metadata(stage / receipt_path, json_bytes(receipt))


def relocate_integration_backups(source, stage, destination):
    # Only the staged copy gets new bindings. Neither SQLite nor the existing
    # manifest is opened for writing. Absolute legacy paths are hashed as text.
    integrations = (stage or source) / INTEGRATION_BACKUPS
    if not exists(integrations):
        return
    safe_path(integrations)
    for directory in integrations.iterdir():
        if not re.fullmatch(r'[0-9a-f]{32}', directory.name) or directory.is_symlink() or not directory.is_dir():
            continue
        path = directory / 'manifest.json'
        if path.is_symlink() or not path.is_file():
            continue
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as handle:
            raw = handle.read(MAX_INTEGRATION_MANIFEST + 1)
        if len(raw) > MAX_INTEGRATION_MANIFEST:
            raise ValueError('Integration 備份 manifest 超過大小限制。')
        manifest_sha = digest(raw)
        source_directory = source / INTEGRATION_BACKUPS / directory.name
        old_location = digest(os.fsencode(source_directory))
        binding = directory / BACKUP_BINDING
        prior = []
        if exists(binding):
            source_binding = safe_path(source_directory / BACKUP_BINDING)
            info = source_binding.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
                raise ValueError('Integration 備份遷移記錄權限或類型無效。')
            record = read_object(binding)
            prior = record.get('prior_paths_sha256')
            if (record.get('schema') != 1 or record.get('current_path_sha256') != old_location
                    or record.get('manifest_sha256') != manifest_sha or not isinstance(prior, list)
                    or not all(isinstance(item, str) and re.fullmatch(r'[0-9a-f]{64}', item) for item in prior)):
                raise ValueError('Integration 備份遷移記錄校驗不符。')
        if stage:
            updated = {'schema': 1, 'manifest_sha256': manifest_sha,
                       'current_path_sha256': digest(os.fsencode(destination / INTEGRATION_BACKUPS / directory.name)),
                       'prior_paths_sha256': sorted(set(prior) | {old_location})}
            atomic_metadata(binding, json_bytes(updated))


def remove_private_tree(path):
    # A staged profile preserves source modes. Restore write access only in
    # the disposable transaction tree, leaving the original profile intact.
    for root, directories, _ in os.walk(path):
        for name in directories:
            child = Path(root) / name
            mode = child.lstat().st_mode
            if stat.S_ISDIR(mode):
                child.chmod(stat.S_IMODE(mode) | 0o700, follow_symlinks=False)
    shutil.rmtree(path)


def recover(config, journal):
    """Reconcile either side of the config replacement, under its directory lock."""
    record = read_object(journal)
    try:
        source, destination, stage, backup, pending = (safe_path(record[key]) for key in
            ('source', 'destination', 'stage', 'backup', 'pending'))
        source_key, stage_key, backup_key = (record[key] for key in ('source_key', 'stage_key', 'backup_key'))
        if (record['schema'] != 1 or source.parent != backup.parent
                or not backup.name.startswith(source.name + '.backup-')
                or destination.parent != stage.parent or not stage.name.startswith('.wisp-profile-stage-')
                or pending.parent != config.parent or not pending.name.startswith('.wisp-migrate-config-')):
            raise ValueError('Profile 遷移交易路徑無效。')
        old_config = record['old_config']
        new_config = record['new_config']
    except (KeyError, TypeError):
        raise ValueError('Profile 遷移交易資料無效。') from None
    active = digest(read_small(config))
    original = backup / 'profile'
    if active == new_config:
        if identity(destination) != stage_key or identity(original) != source_key or identity(backup) != backup_key:
            raise ValueError('Profile 遷移目的地或備份已變動，請保留現場核對。')
    else:
        moves_started = identity(original) == source_key or identity(destination) == stage_key
        if active != old_config and moves_started:
            raise ValueError('遷移期間 Wisp 設定已被修改，請保留現場及備份核對。')
        if identity(original) == source_key and identity(backup) == backup_key:
            rename_new(original, source)
        if identity(source) != source_key:
            raise ValueError('Profile 遷移來源已變動，請保留現場及備份核對。')
        for path, key in ((destination, stage_key), (stage, stage_key), (backup, backup_key)):
            if identity(path) == key:
                remove_private_tree(path)
                sync_directory(path.parent)
    pending.unlink(missing_ok=True)
    journal.unlink()
    sync_directory(config.parent)


def migrate(config_path, load_config, *, destination=None, dry_run=False):
    config_path = safe_path(config_path)
    journal = journal_path(config_path)
    with directory_lock(config_path.parent, fcntl.LOCK_SH if dry_run else fcntl.LOCK_EX):
        if exists(journal):
            if dry_run:
                raise ValueError('Profile 遷移尚待恢復，請先執行 wisp migrate-profile。')
            recover(config_path, journal)
        original = read_small(config_path)
        config = load_config(config_path, raw=original)
        source = safe_path(config['hermes_home'])
        destination = safe_path(Path(destination or Path.home() / '.local/share/wisp/profile').expanduser())
        if source == destination:
            print(f'Wisp profile 已位於 {destination}')
            return 0
        if (not source.name or Path.home().is_relative_to(source) or config_path.is_relative_to(source)
                or config_path.is_relative_to(destination) or destination.is_relative_to(source)
                or source.is_relative_to(destination)):
            raise ValueError('Profile、目的地與 Wisp 設定所在位置重疊。')
        if exists(destination):
            raise ValueError(f'目的地已存在，已保留：{destination}')
        with ExitStack() as files:
            try:
                source_fd = files.enter_context(directory_lock(source, fcntl.LOCK_EX | fcntl.LOCK_NB))
            except BlockingIOError:
                raise ValueError('此 profile 正在使用或遷移中，請結束後再試。') from None
            source_key = identity(source)
            source_stat = os.fstat(source_fd)
            if source_stat.st_uid != os.geteuid():
                raise ValueError('來源 profile 需要由目前使用者持有。')
            if source_key != [source_stat.st_dev, source_stat.st_ino]:
                raise source_changed()
            gateway_idle(source, config)
            install_idle(source, files)
            updated = migrated_config(config, source, destination)
            if dry_run:
                scan(source, source_fd, files)
                relocate_managed_files(source, None, source, destination)
                relocate_integration_backups(source, None, destination)
                print(f'預覽：{source} → {destination}\n原 profile 將移入同層的時間戳備份。')
                return 0
            create_parents(destination.parent)
            safe_path(destination.parent)
            stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
            with ExitStack() as cleanup:
                stage = Path(tempfile.mkdtemp(prefix='.wisp-profile-stage-', dir=destination.parent))
                cleanup.callback(remove_private_tree, stage)
                files.enter_context(directory_lock(stage, fcntl.LOCK_EX))
                backup = Path(tempfile.mkdtemp(prefix=f'{source.name}.backup-{stamp}-', dir=source.parent))
                cleanup.callback(remove_private_tree, backup)
                pending = config_path.with_name('.wisp-migrate-config-' + uuid4().hex)
                cleanup.callback(pending.unlink, missing_ok=True)
                record = {'schema': 1, 'source': str(source), 'destination': str(destination),
                          'stage': str(stage), 'backup': str(backup), 'pending': str(pending),
                          'source_key': source_key, 'stage_key': identity(stage), 'backup_key': identity(backup),
                          'old_config': digest(original), 'new_config': digest(updated)}
                # The transaction owns everything from this point, including crash recovery.
                try:
                    atomic_metadata(journal, json_bytes(record))
                    snapshot = scan(source, source_fd, files, stage)
                    relocate_managed_files(source, stage, source, destination)
                    relocate_integration_backups(source, stage, destination)
                    private_write(backup / 'config.json', original)
                    sync_directory(backup)
                    sync_directory(stage)
                    private_write(pending, updated)
                    gateway_idle(source, config)
                    if (snapshot != scan(source, source_fd, files, verify_only=True)
                            or identity(source) != source_key):
                        raise source_changed()
                    if read_small(config_path) != original:
                        raise ValueError('遷移期間 Wisp 設定已被修改。')
                    rename_new(stage, destination)
                    rename_new(source, backup / 'profile')
                    os.replace(pending, config_path)
                    sync_directory(config_path.parent)
                finally:
                    if exists(journal):
                        cleanup.pop_all()
                        recover(config_path, journal)
            print(f'已遷移 Wisp profile：{destination}\n時間戳備份：{backup}')
            return 0
