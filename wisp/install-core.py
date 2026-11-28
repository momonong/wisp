#!/usr/bin/env python3
"""Install the optional Wisp workflow plugin into one explicit Hermes home.

No model calls, config/auth edits, enable switches, global packages or network
fallback. Runtime preparation reuses the local npm cache with a committed lock.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid

SOURCE = Path(__file__).resolve().parent
PLUGIN_NAME = 'wisp-core'
INSTALL_RECEIPT = '.wisp-install.json'
DESKTOP_MARKER = '.hermes-package.json'
DESKTOP_REFUSED = 'UNMANAGED_OR_MODIFIED_DESKTOP_PLUGIN_REFUSED'
sys.dont_write_bytecode = True
_spec = importlib.util.spec_from_file_location('wisp_platform_support', SOURCE/'extensions/core/platform_support.py')
support = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(support)


def safe_directory(path):
    path = Path(path).absolute()
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('SYMLINK_DESTINATION_REFUSED')
    return path


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def files(root):
    result = {}
    for path in sorted(Path(root).rglob('*')):
        if path.is_symlink():
            raise ValueError('SYMLINK_PACKAGE_REFUSED')
        if '__pycache__' in path.parts or path.name == INSTALL_RECEIPT:
            continue
        if path.is_file(): result[str(path.relative_to(root))] = digest(path)
    return result


def managed_files(entry):
    if not entry.is_dir():
        raise ValueError('UNMANAGED_OR_MODIFIED_PLUGIN_REFUSED')
    observed = files(entry)
    receipt = entry / INSTALL_RECEIPT
    try:
        recorded = json.loads(receipt.read_text(encoding='utf-8')) if receipt.is_file() else None
    except ValueError:
        recorded = None
    if not isinstance(recorded, dict) or recorded.get('schema') != 1 or recorded.get('files') != observed:
        raise ValueError('UNMANAGED_OR_MODIFIED_PLUGIN_REFUSED')
    return observed


def desktop_files(manifest):
    return {path.removeprefix('desktop/'): sha for path, sha in manifest.items() if path.startswith('desktop/')}


def verify_desktop_mirror(mirror, source, valid_manifests, backups):
    if not mirror.exists():
        return
    if not mirror.is_dir():
        raise ValueError(DESKTOP_REFUSED)
    marker_path = mirror / DESKTOP_MARKER
    observed = {}
    for path in mirror.rglob('*'):
        if path.is_symlink():
            raise ValueError('SYMLINK_PACKAGE_REFUSED')
        if path.is_dir() and any(path.iterdir()):
            continue
        if not path.is_file():
            raise ValueError(DESKTOP_REFUSED)
        if path != marker_path:
            observed[str(path.relative_to(mirror))] = digest(path)
    if marker_path.is_file():
        try:
            marker = json.loads(marker_path.read_text(encoding='utf-8-sig'))
        except ValueError:
            raise ValueError(DESKTOP_REFUSED) from None
        if (not isinstance(marker, dict) or marker.get('package') != PLUGIN_NAME
                or marker.get('source') != str(source) or marker.get('linked')):
            raise ValueError(DESKTOP_REFUSED)
    if 'plugin.js' not in observed:
        raise ValueError(DESKTOP_REFUSED)
    if any(observed == desktop_files(manifest) for manifest in valid_manifests):
        return
    # Older Hermes copies lack checksums. Only adopt stale bytes that also
    # appear in an intact prior Wisp installation.
    if backups.is_dir():
        for backup in backups.iterdir():
            if backup.is_symlink() or not backup.is_dir():
                continue
            try:
                if observed == desktop_files(managed_files(backup)):
                    return
            except (ValueError, OSError):
                continue
    raise ValueError(DESKTOP_REFUSED)


def publish_pair(replacements):
    undo = []
    try:
        for target, stage, backup in replacements:
            if target.exists():
                os.rename(target, backup)
                undo.append((backup, target))
            os.rename(stage, target)
            undo.append((target, stage))
    except BaseException as failure:
        rollback_errors = []
        for source, target in reversed(undo):
            try:
                os.rename(source, target)
            except OSError as error:
                rollback_errors.append(error)
        if rollback_errors:
            details = ', '.join(str(error) for error in rollback_errors)
            raise OSError(f'PLUGIN_PAIR_ROLLBACK_INCOMPLETE: {details}') from failure
        raise


def validate_runtime(runtime):
    runtime = safe_directory(runtime)
    modules = runtime/'node_modules'
    bun = modules/'bun/bin/bun.exe'
    sdk = modules/'@opencode/sdk/dist/index.js'
    config = {'bun':str(bun), 'sdk':str(sdk), 'bun_version':support.BUN_VERSION, 'opencode_version':support.SDK_VERSION}
    support.require_support(config, require_worker=False)
    if subprocess.check_output([str(bun),'--version'],text=True,timeout=10).strip() != '1.4.4':
        raise ValueError('PINNED_BUN_REQUIRED')
    return config


def prepare_runtime(home, *, cache=None):
    support.require_support(require_runtime=False)
    home = safe_directory(home)
    if not home.is_dir():
        raise ValueError('EXISTING_WISP_HOME_REQUIRED')
    parent = home / 'tools/wisp-opencode'
    key=digest(SOURCE/'runtime/package-lock.json')[:20]
    target=parent/key
    if target.exists():
        if digest(target/'package-lock.json') != digest(SOURCE/'runtime/package-lock.json'):
            raise ValueError('RUNTIME_LOCK_CHANGED')
        validate_runtime(target)
        return target
    npm=shutil.which('npm'); node=shutil.which('node')
    if not npm or not node: raise ValueError('NODE_NPM_REQUIRED')
    parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    stage=Path(tempfile.mkdtemp(prefix='.prepare-',dir=parent))
    try:
        for name in ('package.json','package-lock.json'):
            shutil.copy2(SOURCE/'runtime'/name,stage/name)
        argv=[npm,'ci','--offline','--ignore-scripts','--no-audit','--no-fund']
        if cache: argv += ['--cache',str(Path(cache).absolute())]
        subprocess.run(argv,cwd=stage,check=True,timeout=180)
        # npm scripts are disabled. Copy only the existing platform executable;
        # never invoke Bun's download fallback or an unpinned system runtime.
        platform=stage/'node_modules/@oven/bun-linux-x64/bin/bun'
        if sys.platform!='linux' or not platform.is_file():
            raise ValueError('LINUX_X64_RUNTIME_ONLY')
        target_bin=stage/'node_modules/bun/bin/bun.exe'
        shutil.copy2(platform,target_bin)
        validate_runtime(stage)
        os.rename(stage,target)
        return target
    finally:
        if stage.exists(): shutil.rmtree(stage)


def install(home, runtime):
    support.require_support(require_runtime=False)
    home=safe_directory(home)
    if not home.is_dir(): raise ValueError('EXISTING_WISP_HOME_REQUIRED')
    config=validate_runtime(runtime)
    import fcntl
    plugins=safe_directory(home/'plugins'); plugins.mkdir(exist_ok=True,mode=0o700)
    data=safe_directory(home/'plugin-data/wisp-core'); data.mkdir(parents=True,exist_ok=True,mode=0o700)
    lock=data/'install.lock'
    if lock.is_symlink(): raise ValueError('INSTALL_LOCK_SYMLINK')
    with lock.open('a') as handle:
        fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        database=data/'tasks.sqlite3'
        if database.exists():
            with sqlite3.connect(f'file:{database}?mode=ro',uri=True) as conn:
                tasks=[json.loads(row[0]) for row in conn.execute('SELECT body FROM tasks')]
            if any(t['status'] in ('RUNNING','WAITING_APPROVAL','VERIFYING','CANCEL_REQUESTED') for t in tasks):
                raise ValueError('ACTIVE_TASK_INSTALL_REFUSED')
            if any((t.get('integration') or {}).get('status') in ('APPLYING','ROLLING_BACK') for t in tasks):
                raise ValueError('ACTIVE_INTEGRATION_INSTALL_REFUSED')
        entry = safe_directory(plugins / PLUGIN_NAME)
        desktop_plugins = safe_directory(home / 'desktop-plugins')
        mirror = safe_directory(desktop_plugins / PLUGIN_NAME)
        backups = safe_directory(data / 'install-backups')
        previous_manifest = managed_files(entry) if entry.exists() else {}
        config['worker'] = str(entry / 'executor/opencode-worker.mjs')
        desktop_plugins.mkdir(exist_ok=True, mode=0o700)
        with (tempfile.TemporaryDirectory(prefix='.wisp-core-', dir=plugins) as staged_backend,
              tempfile.TemporaryDirectory(prefix='.wisp-core-', dir=desktop_plugins) as staged_frontend):
            stage = Path(staged_backend) / PLUGIN_NAME
            frontend = Path(staged_frontend) / PLUGIN_NAME
            shutil.copytree(SOURCE / 'extensions/core', stage, symlinks=True,
                            ignore=shutil.ignore_patterns('__pycache__', 'runtime.json'))
            (stage / 'executor').mkdir()
            shutil.copy2(SOURCE / 'executors/opencode-worker.mjs', stage / 'executor/opencode-worker.mjs')
            (stage / 'runtime.json').write_text(json.dumps(config, indent=2) + '\n', encoding='utf-8')
            manifest = files(stage)
            receipt = {'schema': 1, 'installed_at': time.time(), 'files': manifest,
                       'runtime': str(Path(runtime).absolute())}
            (stage / INSTALL_RECEIPT).write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
            source = entry / 'desktop'
            verify_desktop_mirror(mirror, source, (previous_manifest, manifest), backups)
            shutil.copytree(stage / 'desktop', frontend)
            seconds, nanoseconds = divmod((stage / 'desktop/plugin.js').stat().st_mtime_ns, 1_000_000_000)
            marker = {'package': PLUGIN_NAME, 'source': str(source),
                      'sourceMtimeMs': seconds * 1e3 + nanoseconds / 1e6}
            (frontend / DESKTOP_MARKER).write_text(json.dumps(marker, indent=2) + '\n', encoding='utf-8')

            backup_id = uuid.uuid4().hex
            backup = backups / backup_id
            desktop_backup = backups / (backup_id + '-desktop')
            if entry.exists() or mirror.exists():
                backups.mkdir(exist_ok=True, mode=0o700)
            publish_pair(((entry, stage, backup), (mirror, frontend, desktop_backup)))
        return {'plugin': str(entry), 'desktop_plugin': str(mirror), 'runtime': config,
                'backup': str(backup) if backup.is_dir() else None,
                'activation_changed': False, 'config_modified': False, 'model_requests': 0}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--hermes-home',required=True,type=Path)
    parser.add_argument('--runtime',type=Path,help='Already prepared, pinned runtime directory')
    parser.add_argument('--npm-cache',type=Path,help='Existing cache, used offline only')
    args=parser.parse_args()
    try:
        support.require_support(require_runtime=False)
        import fcntl
        from profile_migration import directory_lock
        home = safe_directory(args.hermes_home)
        if not home.is_dir():
            raise ValueError('EXISTING_WISP_HOME_REQUIRED')
        with directory_lock(home, fcntl.LOCK_SH | fcntl.LOCK_NB):
            runtime = args.runtime or prepare_runtime(home, cache=args.npm_cache)
            print(json.dumps(install(home, runtime), indent=2))
    except BlockingIOError:
        parser.exit(2, 'Wisp core: PROFILE_BUSY\n')
    except ValueError as error:
        parser.exit(2, 'Wisp core: ' + str(error) + '\n')


if __name__=='__main__': main()
