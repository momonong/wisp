"""Installation tests use real files and a non-networked synthetic engine."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT=Path(__file__).resolve().parent


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='wisp install 中文 ')
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.prefix=self.root/'app'; self.bin=self.root/'bin'; self.config=self.root/'config.json'
        self.source=self.root/'source'; self.source.mkdir()
        self.env=dict(os.environ,PATH=os.defpath)
        for name in ['launcher.py','profile_migration.py','host_doctor.py','smoke.py','install.py','app_mode.py',
                     'native_desktop.py','wisp-main.cjs','wisp-home.js','wisp-home.css']:
            shutil.copyfile(ROOT/name,self.source/name)
        shutil.copyfile(ROOT/'extensions/core/platform_support.py', self.source/'platform_support.py')
        shutil.copyfile(ROOT/'extensions/core/gmail_oauth.py', self.source/'gmail_oauth.py')
        shutil.copyfile(ROOT/'pwa/wisp-icon-512.png', self.source/'wisp-icon-512.png')
        files={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in self.source.iterdir()}
        (self.source/'manifest.json').write_text(json.dumps({'version':'0.1.4','files':files}))
        self.engine=self.root/'hermes'; self.engine.write_text('#!/bin/sh\nprintf "Hermes v0.23.1\\n"\n'); self.engine.chmod(0o700)

    def install_desktop(self):
        return subprocess.run([str(self.bin/'wisp'), 'install-desktop'], env=self.env,
                              capture_output=True, text=True)

    def install_checkout(self):
        return subprocess.run([sys.executable, '-B', str(ROOT/'install.py'), '--from-checkout',
            '--prefix', str(self.prefix), '--bin-dir', str(self.bin), '--config', str(self.config),
            '--hermes', str(self.engine)], env=self.env, capture_output=True, text=True)

    @unittest.skipUnless(sys.platform == 'linux', 'XDG launcher is a native Linux feature')
    def test_checkout_and_built_release_install_identical_idempotent_shortcuts(self):
        self.bin = self.root/'bin "$` %U \\ 中文'
        data = self.root/'xdg'
        self.env['XDG_DATA_HOME'] = str(data)
        release = self.root/'release'
        built = subprocess.run([sys.executable, '-B', str(ROOT/'build-release.py'), '--out', str(release)],
                               capture_output=True, text=True)
        self.assertEqual(built.returncode, 0, built.stderr)
        archive = release/'releases/0.1.4/wisp-0.1.4.zip'
        tools = self.root/'fixture tools'
        tools.mkdir()
        curl = tools/'curl'
        curl.write_text('#!' + sys.executable + '\nimport os, shutil, sys\n'
                        'shutil.copyfile(os.environ["WISP_TEST_ARCHIVE"], sys.argv[sys.argv.index("-o") + 1])\n')
        curl.chmod(0o700)
        options = ['--prefix', str(self.prefix), '--bin-dir', str(self.bin), '--config', str(self.config),
                   '--hermes', str(self.engine)]

        desktop = data/'applications/wisp.desktop'
        icon = data/'icons/hicolor/512x512/apps/wisp.png'
        previous = None
        for installer, env in [
            ([sys.executable, '-B', str(ROOT/'install.py'), '--from-checkout'], self.env),
            (['bash', str(release/'install.sh')],
             {**self.env, 'WISP_TEST_ARCHIVE': str(archive), 'PATH': os.pathsep.join([str(tools), self.env['PATH']])}),
        ]:
            installed = subprocess.run([*installer, *options], env=env, capture_output=True, text=True)
            self.assertEqual(installed.returncode, 0, installed.stderr)
            shortcut = self.install_desktop()
            self.assertEqual(shortcut.returncode, 0, shortcut.stderr)
            snapshot = tuple((item.read_bytes(), item.stat().st_mtime_ns) for item in (desktop, icon))
            if previous:
                self.assertEqual(snapshot, previous)
            previous = snapshot
        self.assertIn('StartupWMClass=wisp', desktop.read_text())
        self.assertEqual(icon.read_bytes(), (ROOT/'pwa/wisp-icon-512.png').read_bytes())

        if shutil.which('desktop-file-validate'):
            validated = subprocess.run(['desktop-file-validate', str(desktop)], capture_output=True, text=True)
            self.assertEqual(validated.returncode, 0, validated.stdout + validated.stderr)
        if shutil.which('gio'):
            recorder = self.root/'called'
            shim = self.bin/'wisp'
            shim.write_text('#!' + sys.executable + '\nimport os,sys\nfrom pathlib import Path\n'
                            'Path(os.environ["WISP_TEST_CALLED"]).write_text(repr(sys.argv[1:]))\n')
            launched = subprocess.run(['gio', 'launch', str(desktop)],
                                      env={**self.env, 'WISP_TEST_CALLED': str(recorder)},
                                      capture_output=True, text=True)
            self.assertEqual(launched.returncode, 0, launched.stdout + launched.stderr)
            deadline = time.monotonic() + 2
            while not recorder.exists() and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertEqual(recorder.read_text(), "['native-app']")

    @unittest.skipUnless(sys.platform == 'linux', 'XDG launcher is a native Linux feature')
    def test_desktop_install_refuses_foreign_entries_and_symlinks(self):
        data = self.root/'xdg'
        self.env['XDG_DATA_HOME'] = str(data)
        installed = self.install_checkout()
        self.assertEqual(installed.returncode, 0, installed.stderr)
        desktop = data/'applications/wisp.desktop'
        icon = data/'icons/hicolor/512x512/apps/wisp.png'
        desktop.parent.mkdir(parents=True)
        desktop.write_text('[Desktop Entry]\nType=Application\nName=Foreign\nExec=foreign\n')
        original = desktop.read_bytes()
        result = self.install_desktop()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(desktop.read_bytes(), original)
        self.assertFalse(icon.exists())

        desktop.unlink()
        external = self.root/'external'
        external.write_bytes(b'foreign icon')
        icon.parent.mkdir(parents=True)
        icon.symlink_to(external)
        result = self.install_desktop()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertFalse(desktop.exists())
        self.assertTrue(icon.is_symlink())
        self.assertEqual(external.read_bytes(), b'foreign icon')

        icon.unlink()
        icon.write_bytes(b'custom icon')
        result = self.install_desktop()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertFalse(desktop.exists())
        self.assertEqual(icon.read_bytes(), b'custom icon')

    @unittest.skipUnless(sys.platform == 'linux', 'XDG launcher is a native Linux feature')
    def test_known_legacy_desktop_is_backed_up_once_before_upgrade(self):
        data = self.root/'xdg'
        self.env.update(HOME=str(self.root), XDG_DATA_HOME=str(data))
        self.bin = self.root/'.local/bin'
        installed = self.install_checkout()
        self.assertEqual(installed.returncode, 0, installed.stderr)
        desktop = data/'applications/wisp.desktop'
        desktop.parent.mkdir(parents=True)
        legacy = ('[Desktop Entry]\nType=Application\nName=Wisp\nGenericName=Wisp via Hermes Desktop\n'
                  'Comment=Open the existing Wisp profile in official Hermes Desktop\n'
                  f'Exec={self.bin}/wisp desktop\nTryExec={self.bin}/wisp\n'
                  f'Icon={self.root}/.local/share/icons/wisp-hermes.png\nTerminal=false\nCategories=Utility;\n'
                  'StartupNotify=true\nStartupWMClass=hermes\n').encode()
        customized = legacy + b'Actions=Other;\n'
        desktop.write_bytes(customized)
        refused = self.install_desktop()
        self.assertEqual(refused.returncode, 1, refused.stderr)
        self.assertEqual(desktop.read_bytes(), customized)

        former = data / 'wisp' / 'desktop-backups'
        former.mkdir(parents=True)
        former.chmod(0o775)
        archive = former / 'previous.desktop'
        archive.write_bytes(b'previous registration')
        desktop.write_bytes(legacy)
        accepted = self.install_desktop()
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertIn('StartupWMClass=wisp', desktop.read_text())
        self.assertEqual(archive.read_bytes(), b'previous registration')
        self.assertEqual(former.stat().st_mode & 0o777, 0o775)
        backup = data/'wisp-desktop/backups/wisp.desktop.hermes'
        self.assertEqual(backup.parents[1].stat().st_mode & 0o777, 0o700)
        self.assertEqual(backup.read_bytes(), legacy)
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        recorded = backup.stat().st_mtime_ns
        self.assertEqual(self.install_desktop().returncode, 0)
        self.assertEqual(backup.stat().st_mtime_ns, recorded)

    def install(self,*extra):
        return subprocess.run([sys.executable,'-B',str(ROOT/'install.py'),'--source',str(self.source),
            '--prefix',str(self.prefix),'--bin-dir',str(self.bin),'--config',str(self.config),'--hermes',str(self.engine),*extra],env=self.env,capture_output=True,text=True)

    def test_partial_launcher_payload_cannot_install_a_broken_smoke_command(self):
        manifest_path = self.source/'manifest.json'
        manifest = json.loads(manifest_path.read_text())
        manifest['files'].pop('smoke.py')
        manifest_path.write_text(json.dumps(manifest))
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.bin/'wisp').exists())

    def test_installed_command_works_with_spaces_and_reinstall_preserves_auth(self):
        first=self.install(); self.assertEqual(first.returncode,0,first.stderr)
        config=json.loads(self.config.read_text()); h=Path(config['hermes_home'])
        (h/'auth.json').write_text('DO_NOT_COPY_OR_REPLACE')
        before=(self.config.read_bytes(),(h/'config.yaml').read_bytes())
        run=subprocess.run([str(self.bin/'wisp'),'doctor'],capture_output=True,text=True)
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertIn('0.23.1',run.stdout)
        second=self.install(); self.assertEqual(second.returncode,0,second.stderr)
        self.assertEqual(before,(self.config.read_bytes(),(h/'config.yaml').read_bytes()))
        self.assertEqual((h/'auth.json').read_text(),'DO_NOT_COPY_OR_REPLACE')

    def test_new_install_uses_profile_under_prefix(self):
        result=self.install()
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(json.loads(self.config.read_text())['hermes_home'],str(self.prefix/'profile'))
        self.assertTrue((self.prefix/'profile/config.yaml').is_file())
        self.assertFalse((self.prefix/'hermes').exists())

    def test_unmanaged_legacy_profile_requires_explicit_adoption(self):
        legacy=self.prefix/'hermes'; legacy.mkdir(parents=True)
        (legacy/'config.yaml').write_text('legacy fixture')
        result=self.install()
        self.assertNotEqual(result.returncode,0)
        self.assertIn('--hermes-home',result.stderr)
        self.assertFalse(self.config.exists())
        self.assertFalse((self.prefix/'profile').exists())
        self.assertEqual((legacy/'config.yaml').read_text(),'legacy fixture')
        adopted=self.install('--hermes-home',str(legacy))
        self.assertEqual(adopted.returncode,0,adopted.stderr)
        self.assertEqual(json.loads(self.config.read_text())['hermes_home'],str(legacy))

    def test_foreign_wisp_command_is_never_overwritten(self):
        self.bin.mkdir(); target=self.bin/'wisp'; target.write_text('some other program')
        result=self.install()
        self.assertNotEqual(result.returncode,0)
        self.assertEqual(target.read_text(),'some other program')
        self.assertFalse(self.config.exists())

    def test_foreign_wisp_elsewhere_on_path_is_not_silently_shadowed(self):
        foreign=self.root/'foreign';foreign.mkdir()
        command=foreign/'wisp';command.write_text('#!/bin/sh\necho FOREIGN\n');command.chmod(0o700)
        self.env['PATH']=str(self.bin)+os.pathsep+str(foreign)+os.pathsep+os.defpath
        result=self.install()
        self.assertNotEqual(result.returncode,0)
        self.assertIn(str(command),result.stderr)
        self.assertFalse((self.bin/'wisp').exists())

    def test_modified_owned_shim_is_not_overwritten(self):
        self.assertEqual(self.install().returncode,0)
        target=self.bin/'wisp'; target.write_text('user customized command')
        self.assertNotEqual(self.install().returncode,0)
        self.assertEqual(target.read_text(),'user customized command')

    def test_tampered_payload_is_refused_before_installing(self):
        with (self.source/'launcher.py').open('a') as f: f.write('\nraise RuntimeError("tampered")\n')
        result=self.install()
        self.assertNotEqual(result.returncode,0)
        self.assertFalse((self.bin/'wisp').exists())
        self.assertFalse(self.config.exists())

    def test_adopted_home_is_not_rewritten(self):
        home=self.root/'existing profile'; home.mkdir()
        (home/'config.yaml').write_text('user config\n'); (home/'auth.json').write_text('PRIVATE')
        result=self.install('--hermes-home',str(home))
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual((home/'config.yaml').read_text(),'user config\n')
        self.assertEqual((home/'auth.json').read_text(),'PRIVATE')

    def test_plain_reinstall_reuses_saved_profile_without_engine_calls(self):
        home=self.root/'existing profile'; home.mkdir()
        desktop=self.root/'existing desktop'
        dist=self.root/'prebuilt'; dist.mkdir(); (dist/'index.html').write_text('ready')
        self.assertEqual(self.install('--hermes-home',str(home),'--desktop-data',str(desktop),'--webapp-dist',str(dist)).returncode,0)
        before=self.config.read_bytes()
        self.engine.write_text('#!/bin/sh\nexit 73\n')
        result=subprocess.run([sys.executable,'-B',str(ROOT/'install.py'),'--source',str(self.source),
            '--prefix',str(self.prefix),'--bin-dir',str(self.bin),'--config',str(self.config)],env=self.env,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(self.config.read_bytes(),before)
        self.assertFalse((self.prefix/'profile').exists())

    def test_reinstall_does_not_rebuild_an_existing_default_profile(self):
        self.assertEqual(self.install().returncode,0)
        self.engine.write_text('#!/bin/sh\nexit 73\n')
        before=(self.config.read_bytes(),(self.prefix/'profile/config.yaml').read_bytes())
        result=self.install()
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(before,(self.config.read_bytes(),(self.prefix/'profile/config.yaml').read_bytes()))

    def test_reinstall_preserves_optional_desktop_configuration(self):
        self.assertEqual(self.install().returncode,0)
        config=json.loads(self.config.read_text())
        config['desktop']={'executable':str(self.root/'electron'),'app':str(self.root/'app'),
                           'hermes_root':str(self.root/'engine'),'cwd':str(self.root),'version':'0.23.2'}
        self.config.write_text(json.dumps(config))
        before=self.config.read_bytes()
        self.engine.write_text('#!/bin/sh\nexit 73\n')
        result=self.install()
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(self.config.read_bytes(),before)

    def test_broken_candidate_keeps_working_command_and_receipt(self):
        self.assertEqual(self.install().returncode,0)
        command=self.bin/'wisp'; receipt=self.prefix/'install-receipt.json'
        before=(command.read_bytes(),receipt.read_bytes(),self.config.read_bytes())
        (self.source/'launcher.py').write_text('raise RuntimeError("candidate failure")\n')
        manifest=json.loads((self.source/'manifest.json').read_text())
        manifest['files']['launcher.py']=hashlib.sha256((self.source/'launcher.py').read_bytes()).hexdigest()
        (self.source/'manifest.json').write_text(json.dumps(manifest))
        result=self.install()
        self.assertNotEqual(result.returncode,0)
        self.assertEqual(before,(command.read_bytes(),receipt.read_bytes(),self.config.read_bytes()))
        self.assertEqual(subprocess.run([str(command),'--version'],capture_output=True).returncode,0)

    def test_explicit_profile_change_is_still_refused(self):
        self.assertEqual(self.install().returncode,0)
        alternate=self.root/'alternate';alternate.mkdir()
        before=self.config.read_bytes()
        result=self.install('--hermes-home',str(alternate))
        self.assertNotEqual(result.returncode,0)
        self.assertEqual(self.config.read_bytes(),before)

    def test_manifest_traversal_or_symlink_is_refused(self):
        outside=self.root/'outside.py'; outside.write_text('protected')
        data={'version':'0.1.4','files':{'../outside.py':hashlib.sha256(outside.read_bytes()).hexdigest()}}
        (self.source/'manifest.json').write_text(json.dumps(data))
        self.assertNotEqual(self.install().returncode,0)
        self.assertEqual(outside.read_text(),'protected')
        self.assertFalse((self.bin/'wisp').exists())


if __name__=='__main__': unittest.main()
