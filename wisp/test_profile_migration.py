"""Exercise the profile transaction with real subprocesses and disposable data."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parent
FIXTURE_SECRET = 'migration-fixture-only'


@unittest.skipUnless(sys.platform == 'linux', 'Profile migration uses Linux process and file locks')
class ProfileMigrationTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix='wisp migration 中文 ')
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.home = self.root / 'home'
        self.home.mkdir()
        self.source = self.root / 'old-profile'
        self.source.mkdir()
        self.destination = self.home / '.local/share/wisp/profile'
        self.config = self.root / 'config.json'
        self.env = {'HOME': str(self.home), 'PATH': os.defpath, 'WISP_CONFIG': str(self.config)}
        self.engine = self.root / 'hermes'
        self.engine.write_text(
            '#!/bin/sh\n[ -f "$HERMES_HOME/.env" ] || exit 73\n'
            'printf "Hermes v0.23.2\\n"\n'
        )
        self.engine.chmod(0o700)
        self.saved_config = {'schema_version': 1, 'hermes': str(self.engine),
                             'hermes_home': str(self.source), 'desktop_data': str(self.source / 'desktop'),
                             'webapp_dist': None}
        self.config.write_text(json.dumps(self.saved_config, sort_keys=True) + '\n')
        self.original_config = self.config.read_bytes()
        (self.source / '.env').write_text('FIXTURE=' + FIXTURE_SECRET)
        (self.source / '.env').chmod(0o644)
        (self.source / 'config.yaml').write_text('# existing Hermes config\n')
        (self.source / 'sessions').mkdir()
        (self.source / 'sessions/one.json').write_text('{"session":"preserved"}\n')

    def cli(self, *args, env=None, invocation=None):
        argv = invocation or [sys.executable, '-B', str(ROOT / 'launcher.py')]
        return subprocess.run([*argv, *map(str, args)], capture_output=True, text=True, timeout=30,
                              env=self.env if env is None else env)

    def backup_home(self):
        backups = list(self.source.parent.glob(self.source.name + '.backup-*'))
        self.assertEqual(len(backups), 1)
        self.assertEqual(stat.S_IMODE(backups[0].stat().st_mode), 0o700)
        self.assertEqual((backups[0] / 'config.json').read_bytes(), self.original_config)
        return backups[0] / 'profile'

    def assert_unmodified_profile_reopens(self):
        # Rollback restores the fixture's original permissive mode. The new
        # process must reach that profile and report the precise failed check.
        run = self.cli('doctor', '--json')
        self.assertEqual(run.returncode, 1, run.stderr)
        checks = json.loads(run.stdout)['checks']
        self.assertEqual(checks['engine'], {'status': 'ok', 'detail': '0.23.2'})
        self.assertEqual(checks['env_permissions']['detail'], 'require_owner_regular_0600')

    def test_dry_run_leaves_source_config_destination_and_backups_unchanged(self):
        result = self.cli('migrate-profile', '--dry-run')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(self.source), result.stdout)
        self.assertIn(str(self.destination), result.stdout)
        self.assertEqual(self.config.read_bytes(), self.original_config)
        self.assertEqual(stat.S_IMODE((self.source / '.env').stat().st_mode), 0o644)
        self.assertFalse(self.destination.parent.exists())
        self.assertFalse(list(self.root.glob('*.backup-*')))
        self.assertNotIn(FIXTURE_SECRET, result.stdout + result.stderr)

    def test_cli_preserves_data_rebases_managed_paths_and_reads_back_in_new_process(self):
        plugin = self.source / 'plugins/wisp-core'
        (plugin / 'desktop').mkdir(parents=True)
        (plugin / 'desktop/plugin.js').write_bytes(b'globalThis.demo = 1;\n')
        runtime_root = self.source / 'tools/pinned'
        runtime_root.mkdir(parents=True)
        (runtime_root / 'bun').write_bytes(b'synthetic runtime')
        (runtime_root / 'bun-link').symlink_to(runtime_root / 'bun')
        (runtime_root / 'bun-relative').symlink_to('bun-link')
        desktop_marker = self.source / 'desktop-plugins/wisp-core/.hermes-package.json'
        desktop_marker.parent.mkdir(parents=True)
        desktop_marker.write_text(json.dumps({'source': str(plugin / 'desktop'), 'package': 'wisp-core',
                                              'sourceMtimeMs': 123}))
        runtime = plugin / 'runtime.json'
        runtime.write_text(json.dumps({'bun': str(runtime_root / 'bun-relative'),
                                       'sdk': str(runtime_root / 'sdk'), 'worker': str(plugin / 'worker.mjs'),
                                       'bun_version': '1.4.4'}))
        receipt = plugin / '.wisp-install.json'
        receipt.write_text(json.dumps({'schema': 1, 'installed_at': 123, 'runtime': str(runtime_root),
                                       'files': {'runtime.json': hashlib.sha256(runtime.read_bytes()).hexdigest(),
                                                 'desktop/plugin.js': hashlib.sha256(
                                                     (plugin / 'desktop/plugin.js').read_bytes()).hexdigest()}}))
        old_runtime, old_receipt, old_marker = (p.read_bytes() for p in (runtime, receipt, desktop_marker))
        # A dead process can leave a WAL with committed rows absent from the main file.
        db_rel = Path('plugin-data/wisp-core/tasks.sqlite3')
        db = self.source / db_rel
        db.parent.mkdir(parents=True)
        subprocess.run([sys.executable, '-c', '''
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1])
db.execute("pragma journal_mode=wal")
db.execute("pragma wal_autocheckpoint=0")
db.execute("create table tasks (body text)")
db.execute("insert into tasks values ('saved in WAL')")
db.commit()
os._exit(0)
''', str(db)], env=self.env, check=True, timeout=10)
        db_before = db.read_bytes()
        wal_before = db.with_name(db.name + '-wal').read_bytes()

        result = self.cli('migrate-profile')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(FIXTURE_SECRET, result.stdout + result.stderr)
        self.assertFalse(self.source.exists())
        backup = self.backup_home()
        for rel, before in zip((runtime.relative_to(self.source), receipt.relative_to(self.source),
                                desktop_marker.relative_to(self.source)), (old_runtime, old_receipt, old_marker)):
            self.assertEqual((backup / rel).read_bytes(), before)
        self.assertEqual((self.destination / 'sessions/one.json').read_bytes(),
                         (backup / 'sessions/one.json').read_bytes())
        self.assertEqual((self.destination / '.env').read_bytes(), (backup / '.env').read_bytes())
        self.assertEqual(stat.S_IMODE((self.destination / '.env').stat().st_mode), 0o600)
        config = json.loads(self.config.read_bytes())
        self.assertEqual(config['hermes_home'], str(self.destination))
        self.assertEqual(config['desktop_data'], str(self.destination / 'desktop'))
        marker = json.loads((self.destination / desktop_marker.relative_to(self.source)).read_bytes())
        self.assertEqual(marker['source'], str(self.destination / 'plugins/wisp-core/desktop'))
        self.assertEqual(marker['sourceMtimeMs'], 123)
        dst_runtime = self.destination / runtime.relative_to(self.source)
        runtime_config = json.loads(dst_runtime.read_bytes())
        self.assertEqual(runtime_config['worker'], str(self.destination / 'plugins/wisp-core/worker.mjs'))
        self.assertEqual(runtime_config['sdk'], str(self.destination / 'tools/pinned/sdk'))
        self.assertEqual(Path(runtime_config['bun']).read_bytes(), b'synthetic runtime')
        self.assertEqual(os.readlink(self.destination / 'tools/pinned/bun-link'), 'bun')
        new_receipt = json.loads((self.destination / receipt.relative_to(self.source)).read_bytes())
        self.assertEqual(new_receipt['runtime'], str(self.destination / 'tools/pinned'))
        self.assertEqual(new_receipt['files']['runtime.json'], hashlib.sha256(dst_runtime.read_bytes()).hexdigest())
        self.assertEqual((self.destination / db_rel).read_bytes(), db_before)
        self.assertEqual((self.destination / (str(db_rel) + '-wal')).read_bytes(), wal_before)
        readback = subprocess.run([sys.executable, '-c',
                                   'import sqlite3, sys; print(sqlite3.connect(sys.argv[1]).execute("select body from tasks").fetchone()[0])',
                                   str(self.destination / db_rel)], env=self.env, check=True,
                                  capture_output=True, text=True, timeout=10)
        self.assertEqual(readback.stdout.strip(), 'saved in WAL')
        doctor = self.cli('doctor')
        self.assertEqual(doctor.returncode, 1, doctor.stderr)
        self.assertIn(str(self.destination), doctor.stdout)
        # This fixture deliberately has no complete runtime or live listener.
        checks = json.loads(self.cli('doctor', '--json').stdout)['checks']
        self.assertEqual(checks['engine']['status'], 'ok')
        self.assertEqual(checks['database']['status'], 'ok')
        self.assertEqual(checks['env_permissions']['status'], 'ok')
        self.assertEqual(checks['runtime']['status'], 'fail')
        config_before = self.config.read_bytes()
        self.assertEqual(self.cli('migrate-profile').returncode, 0)
        self.assertEqual(self.config.read_bytes(), config_before)
        self.assertEqual(self.backup_home(), backup)

    def test_optional_null_desktop_and_aliased_runtime_path(self):
        bundled = self.source / 'desktop/hermes'
        bundled.parent.mkdir()
        bundled.write_bytes(self.engine.read_bytes())
        bundled.chmod(0o700)
        alias = self.root / 'alias'
        alias.symlink_to(bundled.parent, target_is_directory=True)
        self.saved_config.update({'desktop': None, 'hermes': str(alias / 'hermes')})
        self.config.write_text(json.dumps(self.saved_config))
        result = self.cli('migrate-profile')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.cli('doctor').returncode, 0)
        self.assertEqual(json.loads(self.config.read_bytes())['hermes'], str(self.destination / 'desktop/hermes'))

    def test_gateway_activity_blocks_migration_but_stale_pid_from_unrelated_process_does_not(self):
        gateway = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)', 'hermes', 'gateway'],
                                   env={**self.env, 'HERMES_HOME': str(self.source)})
        try:
            marker = self.source / 'gateway.pid'
            marker.write_text(json.dumps({'pid': gateway.pid}))
            result = self.cli('migrate-profile')
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('gateway', result.stderr.lower())
            self.assertEqual(self.config.read_bytes(), self.original_config)
            self.assertFalse(self.destination.exists())
        finally:
            gateway.terminate()
            gateway.wait(timeout=5)
        marker.write_text(json.dumps({'pid': os.getpid()}))
        result = self.cli('migrate-profile')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.destination / 'gateway.pid').exists())
        self.assertTrue((self.backup_home() / 'gateway.pid').is_file())

    def test_gateway_parent_and_unidentified_gateway_home_block_migration(self):
        marker = self.source / 'gateway.pid'
        parent = """
import json, os, subprocess, sys
from pathlib import Path
Path(sys.argv[1]).write_text(json.dumps({"pid": os.getpid()}))
raise SystemExit(subprocess.call([sys.executable, '-B', sys.argv[2], 'migrate-profile']))
"""
        for profile_env in (self.env, {**self.env, 'HERMES_HOME': str(self.source)}):
            with self.subTest(home_is_explicit='HERMES_HOME' in profile_env):
                result = subprocess.run([sys.executable, '-c', parent, str(marker), str(ROOT / 'launcher.py'), 'gateway'],
                                        env=profile_env, capture_output=True, text=True, timeout=15)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('gateway', result.stderr.lower())
                self.assertEqual(self.config.read_bytes(), self.original_config)
                self.assertFalse(self.destination.exists())

    def test_open_sqlite_writer_refuses_without_touching_source(self):
        db = self.source / 'open.sqlite3'
        with contextlib.closing(sqlite3.connect(db)) as conn:
            conn.execute('create table hold (key text)')
            conn.execute('begin immediate')
            conn.execute("insert into hold values ('pending')")
            result = self.cli('migrate-profile')
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('SQLite', result.stderr)
            self.assertFalse(self.destination.exists())
            self.assertEqual(self.config.read_bytes(), self.original_config)
        self.assertEqual(self.cli('migrate-profile').returncode, 0)

    def make_managed_python(self):
        package = Path('tools/python-3.14.9+20261021-linux-x64/bin')
        local_python = self.source / package / 'python3.14'
        local_python.parent.mkdir(parents=True)
        local_python.write_text('#!/bin/sh\necho profile-runtime\n')
        local_python.chmod(0o755)
        host_bin = self.home / '.hermes' / package
        install = self.source / 'installs' / ('a' * 16)
        venv = install / 'environments' / ('b' * 32) / 'venv'
        pm = install / 'pm-runtime/generations' / ('c' * 32)
        for path in (venv, pm):
            (path / 'bin').mkdir(parents=True)
            (path / 'pyvenv.cfg').write_text(
                f'home = {host_bin}\nimplementation = CPython\nversion_info = 3.14.9\n'
                'relocatable = true\nhermes-pm-built = true\n')
            (path / 'bin/python').symlink_to(host_bin / 'python3')
            (path / 'bin/python3').symlink_to('python')
        (install / 'facts.json').write_text(json.dumps({'packages': {'venv': {'environment': str(venv)}}}))
        return package, install, venv, pm

    def test_managed_python_is_rebound_inside_profile_and_external_pnpm_index_is_rebuilt(self):
        package, install, venv, pm = self.make_managed_python()
        project = self.root / 'checkout'
        key = hashlib.sha256(os.fsencode(project)).hexdigest()[:32]
        index = self.source / 'cache/pnpm/store/v11/projects' / key
        index.parent.mkdir(parents=True)
        index.symlink_to(os.path.relpath(project, index.parent))
        result = self.cli('migrate-profile', '--dry-run')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.destination.exists())
        self.assertTrue(index.is_symlink())
        result = self.cli('migrate-profile')
        self.assertEqual(result.returncode, 0, result.stderr)
        backup = self.backup_home()
        self.assertTrue((backup / index.relative_to(self.source)).is_symlink())
        self.assertFalse((self.destination / index.relative_to(self.source)).is_symlink())
        for original in (venv, pm):
            moved = self.destination / original.relative_to(self.source)
            self.assertIn(f'home = {self.destination / package}\n', (moved / 'pyvenv.cfg').read_text())
            for name in ('python', 'python3'):
                self.assertEqual((moved / 'bin' / name).resolve(strict=True), self.destination / package / 'python3.14')
            self.assertEqual(subprocess.check_output([moved / 'bin/python3'], text=True), 'profile-runtime\n')
        facts = json.loads((self.destination / install.relative_to(self.source) / 'facts.json').read_bytes())
        self.assertEqual(facts['packages']['venv']['environment'], str(self.destination / venv.relative_to(self.source)))

    def test_managed_paths_still_refuse_an_untrusted_interpreter_mirror_or_unrecognized_index(self):
        package, _, venv, _ = self.make_managed_python()
        interpreter = venv / 'bin/python'
        original = os.readlink(interpreter)
        interpreter.unlink()
        interpreter.symlink_to(self.root / 'other-python')
        self.assertNotEqual(self.cli('migrate-profile', '--dry-run').returncode, 0)
        interpreter.unlink()
        interpreter.symlink_to(original)
        mirror = self.source / package / 'python3.14'
        mirror.unlink()
        mirror.symlink_to(self.root / 'other-python')
        self.assertNotEqual(self.cli('migrate-profile', '--dry-run').returncode, 0)
        mirror.unlink()
        mirror.write_text('fixture')
        mirror.chmod(0o755)
        index = self.source / 'cache/pnpm/store/v11/projects' / ('d' * 32)
        index.parent.mkdir(parents=True)
        index.symlink_to(self.root / 'checkout')
        self.assertNotEqual(self.cli('migrate-profile', '--dry-run').returncode, 0)
        self.assertFalse(self.destination.exists())
        self.assertEqual(self.config.read_bytes(), self.original_config)

    def test_external_symlink_and_linked_destination_parent_are_refused(self):
        external = self.root / 'external'
        external.mkdir()
        outside = external / 'private'
        outside.write_text(FIXTURE_SECRET)
        profile_link = self.source / 'link'
        profile_link.symlink_to(outside)
        result = self.cli('migrate-profile')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('symlink', result.stderr.lower())
        self.assertNotIn(FIXTURE_SECRET, result.stdout + result.stderr)
        profile_link.unlink()
        linked_parent = self.root / 'link-parent'
        linked_parent.symlink_to(external, target_is_directory=True)
        result = self.cli('migrate-profile', '--destination', linked_parent / 'profile')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('symlink', result.stderr.lower())
        self.assertFalse((external / 'profile').exists())
        self.assertEqual(self.config.read_bytes(), self.original_config)

    def test_existing_destination_is_preserved(self):
        custom = self.root / 'other profile'
        custom.mkdir()
        (custom / 'keep').write_text('existing')
        result = self.cli('migrate-profile', '--destination', custom)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((custom / 'keep').read_text(), 'existing')
        self.assertEqual(self.config.read_bytes(), self.original_config)

    def failure_command(self, failure_action):
        # Inject at the actual replacement boundary in a different process.
        snippet = """
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv.pop(1))
import launcher, profile_migration
actual_replace = profile_migration.os.replace
def replace(src, dst, *args, **kwargs):
    if Path(dst) == Path(os.environ['WISP_CONFIG']):
        """ + failure_action + """
    return actual_replace(src, dst, *args, **kwargs)
profile_migration.os.replace = replace
raise SystemExit(launcher.main(sys.argv[1:]))
"""
        return [sys.executable, '-B', '-c', snippet, str(ROOT)]

    def test_external_config_edit_during_copy_preserves_new_config_and_clears_transaction(self):
        edited = dict(self.saved_config, webapp_dist=str(self.root / 'another-webapp'))
        changed = json.dumps(edited).encode()
        snippet = """
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv.pop(1))
import launcher, profile_migration
actual_scan = profile_migration.scan
changed = bytes.fromhex(sys.argv[2])
def scan(*args, **kwargs):
    result = actual_scan(*args, **kwargs)
    if not kwargs.get('verify_only'):
        Path(os.environ['WISP_CONFIG']).write_bytes(changed)
    return result
profile_migration.scan = scan
raise SystemExit(launcher.main([sys.argv[1]]))
"""
        result = self.cli('migrate-profile', changed.hex(),
                          invocation=[sys.executable, '-B', '-c', snippet, str(ROOT)])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('已被修改', result.stderr)
        self.assertEqual(self.config.read_bytes(), changed)
        self.assert_unmodified_profile_reopens()
        self.assertFalse(self.destination.exists())
        self.assertFalse(list(self.root.glob('*.backup-*')))

    def test_config_replace_failure_restores_original_profile_and_config(self):
        result = self.cli('migrate-profile',
                          invocation=self.failure_command("raise OSError('simulated config replace failure')"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('simulated config replace failure', result.stderr)
        self.assertEqual(self.config.read_bytes(), self.original_config)
        self.assertEqual((self.source / '.env').read_text(), 'FIXTURE=' + FIXTURE_SECRET)
        self.assertFalse(self.destination.exists())
        self.assertFalse(list(self.root.glob('*.backup-*')))
        self.assert_unmodified_profile_reopens()
        self.assertEqual(self.cli('migrate-profile').returncode, 0)

    def test_rollback_cleans_stage_with_read_only_plugin_directories(self):
        plugin = self.source / 'plugins'
        plugin.mkdir()
        (plugin / 'code.py').write_text('fixture plugin')
        plugin.chmod(0o555)
        self.addCleanup(lambda: plugin.chmod(0o700) if plugin.exists() else None)
        result = self.cli('migrate-profile',
                          invocation=self.failure_command("raise OSError('simulated config replace failure')"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('simulated config replace failure', result.stderr)
        self.assertEqual(stat.S_IMODE(plugin.stat().st_mode), 0o555)
        self.assertEqual((plugin / 'code.py').read_text(), 'fixture plugin')
        self.assertFalse(self.destination.exists())
        self.assert_unmodified_profile_reopens()

    def test_process_death_before_config_commit_is_recovered_on_rerun(self):
        failed = self.cli('migrate-profile', invocation=self.failure_command('os._exit(87)'))
        self.assertEqual(failed.returncode, 87)
        self.assertFalse(self.source.exists())
        self.assertTrue(self.destination.exists())
        self.assertEqual(self.config.read_bytes(), self.original_config)
        self.assertNotEqual(self.cli('doctor').returncode, 0)
        result = self.cli('migrate-profile')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.cli('doctor').returncode, 0)
        self.assertTrue((self.backup_home() / 'config.yaml').exists())

    def test_process_death_after_config_commit_finalizes_same_transaction(self):
        failed = self.cli('migrate-profile',
                          invocation=self.failure_command('actual_replace(src, dst, *args, **kwargs); os._exit(91)'))
        self.assertEqual(failed.returncode, 91)
        self.assertEqual(json.loads(self.config.read_bytes())['hermes_home'], str(self.destination))
        backup = self.backup_home()
        self.assertNotEqual(self.cli('doctor').returncode, 0)
        result = self.cli('migrate-profile')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.backup_home(), backup)
        self.assertEqual(self.cli('doctor').returncode, 0)

    def test_concurrent_real_cli_invocations_commit_a_single_backup(self):
        command = [sys.executable, '-B', str(ROOT / 'launcher.py'), 'migrate-profile']
        procs = [subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True, env=self.env) for _ in range(2)]
        for process in procs:
            _, errors = process.communicate(timeout=30)
            self.assertEqual(process.returncode, 0, errors)
        self.assertFalse(self.source.exists())
        self.assertTrue((self.destination / '.env').is_file())
        self.assertTrue((self.backup_home() / '.env').is_file())

    def test_built_archive_installs_migration_in_real_launcher(self):
        out = self.root / 'release'
        subprocess.run([sys.executable, '-B', str(ROOT / 'build-release.py'), '--out', str(out)],
                       env=self.env, check=True, capture_output=True, text=True, timeout=20)
        with zipfile.ZipFile(out / 'releases/0.1.4/wisp-0.1.4.zip') as archive:
            archive.extractall(out / 'payload')
        command = self.root / 'bin/wisp'
        result = subprocess.run([sys.executable, '-B', str(out / 'payload/install.py'), '--source', str(out / 'payload'),
                                 '--config', str(self.config), '--prefix', str(self.root / 'installed'),
                                 '--bin-dir', str(command.parent)], capture_output=True, text=True, timeout=30,
                                env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        destination = self.root / 'explicit new profile'
        result = self.cli('migrate-profile', '--destination', destination, invocation=[str(command)])
        self.assertEqual(result.returncode, 0, result.stderr)
        doctor = self.cli('doctor', invocation=[str(command)])
        self.assertEqual(doctor.returncode, 0, doctor.stderr)
        self.assertIn(str(destination), doctor.stdout)


if __name__ == '__main__':
    unittest.main()
