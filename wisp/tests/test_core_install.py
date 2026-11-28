import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec=importlib.util.spec_from_file_location('wisp_core_install',Path(__file__).resolve().parents[1]/'install-core.py')
installer=importlib.util.module_from_spec(spec);spec.loader.exec_module(installer)


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.home=self.root/'home';self.home.mkdir()
        self.runtime=self.root/'runtime'
        for name,version in (('@opencode/sdk','2.1.4'),('bun','1.4.4')):
            path=self.runtime/'node_modules'/name;path.mkdir(parents=True)
            (path/'package.json').write_text(json.dumps({'version':version}))
        (self.runtime/'node_modules/@opencode/sdk/dist').mkdir()
        (self.runtime/'node_modules/@opencode/sdk/dist/index.js').write_text('export {};\n')
        (self.runtime/'node_modules/bun/bin').mkdir()
        binary=self.runtime/'node_modules/bun/bin/bun.exe'
        binary.write_text('#!/bin/sh\necho 1.4.4\n');binary.chmod(0o700)
        for name in ('auth.json','config.yaml'):(self.home/name).write_text('preserve-this-fixture')
    def tearDown(self):self.tmp.cleanup()
    def test_missing_explicit_profile_is_not_created_by_runtime_preparation(self):
        missing = self.root / 'mistyped-home'
        with patch.object(installer.subprocess, 'run', side_effect=AssertionError('npm must not start')):
            with self.assertRaisesRegex(ValueError, 'EXISTING_WISP_HOME_REQUIRED'):
                installer.prepare_runtime(missing)
        self.assertFalse(missing.exists())

    @unittest.skipUnless(sys.platform == 'linux', 'Linux profile locks')
    def test_real_cli_refuses_a_profile_locked_for_migration(self):
        import fcntl
        fd = os.open(self.home, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        result = subprocess.run([sys.executable, '-B', installer.__file__,
            '--hermes-home', str(self.home), '--runtime', str(self.runtime)],
            capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('PROFILE_BUSY', result.stderr)
        self.assertFalse((self.home / 'plugins').exists())
    def test_install_and_managed_update_preserve_login_config_and_state(self):
        first=installer.install(self.home,self.runtime)
        self.assertFalse(first['activation_changed']);self.assertFalse(first['config_modified'])
        self.assertEqual(first['model_requests'],0)
        taskfile=self.home/'plugin-data/wisp-core/preserved.txt';taskfile.write_text('candidate evidence')
        second=installer.install(self.home,self.runtime)
        self.assertTrue(Path(second['backup']).is_dir())
        self.assertEqual(taskfile.read_text(),'candidate evidence')
        for name in ('auth.json','config.yaml'):self.assertEqual((self.home/name).read_text(),'preserve-this-fixture')
        self.assertTrue(Path(second['runtime']['worker']).is_file())
    def test_modified_or_foreign_plugin_is_never_overwritten(self):
        installer.install(self.home,self.runtime)
        plugin=self.home/'plugins/wisp-core'
        (plugin/'desktop/plugin.js').write_text('user modification')
        with self.assertRaisesRegex(ValueError,'MODIFIED'):installer.install(self.home,self.runtime)
        self.assertEqual((plugin/'desktop/plugin.js').read_text(),'user modification')
    def test_version_mismatch_or_symlink_is_refused(self):
        (self.runtime/'node_modules/@opencode/sdk/package.json').write_text('{"version":"next"}')
        with self.assertRaisesRegex(ValueError,'PINNED'):installer.install(self.home,self.runtime)
        link=self.root/'linked-home';link.symlink_to(self.home)
        with self.assertRaisesRegex(ValueError,'SYMLINK'):installer.install(link,self.runtime)


    def test_fresh_install_publishes_hermes_desktop_half(self):
        backend = self.home / 'plugins/wisp-core/desktop/plugin.js'
        frontend = self.home / 'desktop-plugins/wisp-core/plugin.js'

        installer.install(self.home, self.runtime)

        self.assertTrue(frontend.is_file())
        self.assertEqual(frontend.read_bytes(), backend.read_bytes())
        seconds, nanos = divmod(backend.stat().st_mtime_ns, 1_000_000_000)
        marker = json.loads((frontend.parent / '.hermes-package.json').read_text())
        self.assertEqual(marker, {
            'package': 'wisp-core',
            'source': str(backend.parent),
            'sourceMtimeMs': seconds * 1000.0 + nanos / 1_000_000.0,
        })

    def test_upgrade_adopts_an_equal_markerless_mirror(self):
        source = self.fixture_source()
        backend = self.home / 'plugins/wisp-core/desktop/plugin.js'
        frontend = self.home / 'desktop-plugins/wisp-core/plugin.js'
        with patch.object(installer, 'SOURCE', source):
            installer.install(self.home, self.runtime)
            frontend.parent.mkdir(parents=True, exist_ok=True)
            frontend.write_bytes(backend.read_bytes())
            (frontend.parent / '.hermes-package.json').unlink(missing_ok=True)
            (source / 'extensions/core/desktop/plugin.js').write_bytes(b'// second release\n')
            installer.install(self.home, self.runtime)

        self.assertEqual(frontend.read_bytes(), b'// second release\n')
        self.assertEqual(frontend.read_bytes(), backend.read_bytes())
        self.assertTrue((frontend.parent / '.hermes-package.json').is_file())

    def test_stale_mirror_is_recognized_by_a_previous_managed_backup(self):
        source = self.fixture_source()
        backend = self.home / 'plugins/wisp-core/desktop/plugin.js'
        frontend = self.home / 'desktop-plugins/wisp-core/plugin.js'
        source_entry = source / 'extensions/core/desktop/plugin.js'
        with patch.object(installer, 'SOURCE', source):
            installer.install(self.home, self.runtime)
            self.assertTrue(frontend.is_file())
            stale_mirror = self.root / 'stale-mirror'
            shutil.copytree(frontend.parent, stale_mirror)
            source_entry.write_bytes(b'// second release\n')
            installer.install(self.home, self.runtime)
            self.assertEqual(frontend.read_bytes(), b'// second release\n')

            # The Hermes mirror still has the first version, while Python has the second.
            shutil.copytree(stale_mirror, frontend.parent, dirs_exist_ok=True)
            source_entry.write_bytes(b'// third release\n')
            installer.install(self.home, self.runtime)

        self.assertEqual(frontend.read_bytes(), b'// third release\n')
        self.assertEqual(frontend.read_bytes(), backend.read_bytes())

    def test_foreign_desktop_plugin_is_preserved_before_any_publish(self):
        expected = Path(installer.SOURCE / 'extensions/core/desktop/plugin.js').read_bytes()
        frontend = self.home / 'desktop-plugins/wisp-core/plugin.js'
        frontend.parent.mkdir(parents=True)
        for plugin_bytes, marker in (
            (b'// user plugin', None),
            (expected, {'package': 'wisp-core', 'source': '/another/source', 'sourceMtimeMs': 1}),
        ):
            with self.subTest(marker=marker):
                frontend.write_bytes(plugin_bytes)
                marker_path = frontend.parent / '.hermes-package.json'
                if marker is not None:
                    marker_path.write_text(json.dumps(marker))

                with self.assertRaisesRegex(ValueError, 'UNMANAGED_OR_MODIFIED_DESKTOP_PLUGIN'):
                    installer.install(self.home, self.runtime)

                self.assertEqual(frontend.read_bytes(), plugin_bytes)
                self.assertFalse((self.home / 'plugins/wisp-core').exists())
                if marker is not None:
                    self.assertEqual(json.loads(marker_path.read_text()), marker)

    def test_manually_modified_managed_mirror_is_preserved(self):
        source = self.fixture_source()
        backend = self.home / 'plugins/wisp-core/desktop/plugin.js'
        frontend = self.home / 'desktop-plugins/wisp-core/plugin.js'
        with patch.object(installer, 'SOURCE', source):
            installer.install(self.home, self.runtime)
            self.assertTrue(frontend.is_file())
            original_backend = backend.read_bytes()
            frontend.write_bytes(b'// user change')
            (source / 'extensions/core/desktop/plugin.js').write_bytes(b'// second release\n')

            with self.assertRaisesRegex(ValueError, 'UNMANAGED_OR_MODIFIED_DESKTOP_PLUGIN'):
                installer.install(self.home, self.runtime)

        self.assertEqual(backend.read_bytes(), original_backend)
        self.assertEqual(frontend.read_bytes(), b'// user change')

    def test_symlinked_desktop_entry_or_marker_is_refused(self):
        desktop_plugins = self.home / 'desktop-plugins'
        desktop_plugins.mkdir()
        outside = self.root / 'outside'
        outside.mkdir()
        (outside / 'plugin.js').write_bytes(b'outside')
        frontend = desktop_plugins / 'wisp-core'
        frontend.symlink_to(outside, target_is_directory=True)

        with self.assertRaisesRegex(ValueError, 'SYMLINK'):
            installer.install(self.home, self.runtime)
        self.assertTrue(frontend.is_symlink())

        frontend.unlink()
        frontend.mkdir()
        marker = frontend / '.hermes-package.json'
        marker.symlink_to(outside / 'plugin.js')
        with self.assertRaisesRegex(ValueError, 'SYMLINK'):
            installer.install(self.home, self.runtime)

        self.assertTrue(marker.is_symlink())
        self.assertEqual((outside / 'plugin.js').read_bytes(), b'outside')
        self.assertFalse((self.home / 'plugins/wisp-core').exists())

    def test_failed_frontend_publish_restores_previous_managed_pair(self):
        source = self.fixture_source()
        backend = self.home / 'plugins/wisp-core/desktop/plugin.js'
        frontend = self.home / 'desktop-plugins/wisp-core/plugin.js'
        marker = frontend.parent / '.hermes-package.json'
        with patch.object(installer, 'SOURCE', source):
            installer.install(self.home, self.runtime)
            self.assertTrue(frontend.is_file())
            old_contents = backend.read_bytes()
            old_marker = marker.read_bytes()
            (source / 'extensions/core/desktop/plugin.js').write_bytes(b'// second release\n')

            with self.fail_first_frontend_publish(frontend.parent):
                with self.assertRaisesRegex(OSError, 'fixture publish failure'):
                    installer.install(self.home, self.runtime)

            self.assertEqual(backend.read_bytes(), old_contents)
            self.assertEqual(frontend.read_bytes(), old_contents)
            self.assertEqual(marker.read_bytes(), old_marker)
            installer.install(self.home, self.runtime)

        self.assertEqual(backend.read_bytes(), b'// second release\n')
        self.assertEqual(frontend.read_bytes(), backend.read_bytes())

    def test_failed_first_install_leaves_neither_half_and_can_retry(self):
        backend = self.home / 'plugins/wisp-core'
        frontend = self.home / 'desktop-plugins/wisp-core'
        with self.fail_first_frontend_publish(frontend):
            with self.assertRaisesRegex(OSError, 'fixture publish failure'):
                installer.install(self.home, self.runtime)

        self.assertFalse(backend.exists())
        self.assertFalse(frontend.exists())
        installer.install(self.home, self.runtime)
        self.assertEqual((backend / 'desktop/plugin.js').read_bytes(), (frontend / 'plugin.js').read_bytes())

    def test_live_task_freezes_both_installed_halves(self):
        installer.install(self.home, self.runtime)
        backend = self.home / 'plugins/wisp-core/desktop/plugin.js'
        frontend = self.home / 'desktop-plugins/wisp-core/plugin.js'
        self.assertTrue(frontend.is_file())
        before = backend.read_bytes()
        database = self.home / 'plugin-data/wisp-core/tasks.sqlite3'
        with sqlite3.connect(database) as conn:
            conn.execute('CREATE TABLE tasks (body TEXT)')
            conn.execute('INSERT INTO tasks VALUES (?)', (json.dumps({'status': 'WAITING_APPROVAL'}),))

        with self.assertRaisesRegex(ValueError, 'ACTIVE_TASK_INSTALL_REFUSED'):
            installer.install(self.home, self.runtime)

        self.assertEqual(backend.read_bytes(), before)
        self.assertEqual(frontend.read_bytes(), before)
        with sqlite3.connect(database) as conn:
            self.assertEqual(conn.execute('SELECT body FROM tasks').fetchall(),
                             [(json.dumps({'status': 'WAITING_APPROVAL'}),)])

    def fixture_source(self):
        source = self.root / 'source'
        (source / 'extensions/core/desktop').mkdir(parents=True)
        (source / 'extensions/core/desktop/plugin.js').write_bytes(b'// first release\n')
        (source / 'executors').mkdir()
        (source / 'executors/opencode-worker.mjs').write_bytes(b'// worker\n')
        return source

    def fail_first_frontend_publish(self, frontend):
        rename = os.rename
        failed = False
        def fail_publish(source, destination, *args, **kwargs):
            nonlocal failed
            if Path(destination) == frontend and not failed:
                failed = True
                raise OSError('fixture publish failure')
            return rename(source, destination, *args, **kwargs)
        return patch.object(installer.os, 'rename', side_effect=fail_publish)


if __name__=='__main__':unittest.main()
