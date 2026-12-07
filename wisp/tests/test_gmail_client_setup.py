"""Exercise importing a real-shaped desktop client and inspecting local authorization offline."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock

from test_core import load_core
load_core()
from wisp_test_core import gmail_oauth as oauth


class ClientSetupTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.home = self.root/'profile'
        self.home.mkdir()
        (self.home/'config.yaml').write_text('{}')
        self.client = oauth.GmailClient(self.home, opener=Mock())
        self.source = self.root/'desktop export.json'
        self.export = {'installed':{'client_id':'test-app', 'client_secret':'fixture-secret-value',
                                    'auth_uri':'https://accounts.google.com/o/oauth2/auth',
                                    'token_uri':'https://oauth2.googleapis.com/token'}}
        self.source.write_text(json.dumps(self.export))

    def configure(self):
        return self.client.configure(self.source)

    def grant(self):
        oauth.save_token(self.client.token_path, {'client_id':'test-app', 'token':'fixture-access',
            'refresh_token':'fixture-refresh', 'scopes':list(oauth.SCOPES),
            'expiry':(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()})

    def test_import_installs_a_desktop_client_in_the_selected_profile(self):
        self.configure()
        self.assertEqual(self.client.client_info(),self.export['installed'])
        self.assertEqual(self.client.status()['state'],'missing_token')
        self.client.opener.open.assert_not_called()

    @unittest.skipUnless(os.name=='posix','POSIX credential modes')
    def test_import_protects_both_selected_export_and_installed_copy(self):
        self.source.chmod(0o644)
        self.configure()
        for p in [self.source,self.client.client_path]:
            self.assertEqual(p.stat().st_mode & 0o777,0o600)

    def test_importing_same_grant_twice_is_idempotent(self):
        self.configure();self.grant()
        before=[p.stat().st_mtime_ns for p in (self.client.client_path,self.client.token_path)]
        self.configure()
        self.assertEqual([p.stat().st_mtime_ns for p in (self.client.client_path,self.client.token_path)],before)

    def test_mistaken_client_replacement_preserves_the_current_grant(self):
        self.configure();self.grant()
        self.export['installed']['client_id']='another-app'
        self.source.write_text(json.dumps(self.export))
        with self.assertRaises(ValueError):self.configure()
        self.assertEqual(self.client.status()['state'],'ready')

    def test_web_client_export_is_not_a_desktop_grant(self):
        self.source.write_text(json.dumps({'web':self.export['installed']}))
        with self.assertRaises(ValueError):self.configure()
        self.assertFalse(self.client.client_path.exists())

    def test_invalid_or_oversized_export_cannot_replace_credentials(self):
        for raw in ('{', ' '*65537, json.dumps({'installed':{'client_id':'only-id'}})):
            self.source.write_text(raw)
            with self.subTest(size=len(raw)), self.assertRaises(ValueError):self.configure()
            self.assertFalse(self.client.client_path.exists())

    @unittest.skipUnless(os.name=='posix','POSIX symbolic links')
    def test_import_rejects_a_link_to_another_export(self):
        link=self.root/'linked.json';link.symlink_to(self.source)
        with self.assertRaises(ValueError):self.client.configure(link)
        self.assertFalse(self.client.client_path.exists())

    @unittest.skipUnless(os.name=='posix','POSIX symbolic links')
    def test_client_destination_link_is_preserved_and_reported(self):
        external=self.root/'untouched';external.write_text('unchanged')
        self.client.client_path.symlink_to(external)
        with self.assertRaises(ValueError):self.configure()
        self.assertEqual(external.read_text(),'unchanged')
        self.assertEqual(self.client.status()['state'],'unsafe_client')

    def test_concurrent_imports_keep_one_complete_client(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda _:self.configure(),range(2)))
        self.assertEqual(self.client.client_info(),self.export['installed'])

    @unittest.skipUnless(os.name=='posix','POSIX credential modes')
    def test_loose_client_never_reaches_google(self):
        self.configure();self.grant();self.client.client_path.chmod(0o640)
        self.assertEqual(self.client.status()['state'],'unsafe_client')
        with self.assertRaises(ValueError):self.client.access_token()
        self.client.opener.open.assert_not_called()

    @unittest.skipUnless(os.name=='posix','POSIX credential modes')
    def test_loose_token_never_reaches_google(self):
        self.configure();self.grant();self.client.token_path.chmod(0o644)
        self.assertEqual(self.client.status()['state'],'unsafe_token')
        with self.assertRaises(ValueError):self.client.access_token()
        self.client.opener.open.assert_not_called()

    @unittest.skipUnless(os.name=='posix','POSIX symbolic links')
    def test_dangling_token_link_is_not_treated_as_a_first_login(self):
        self.configure()
        self.client.token_path.parent.mkdir(parents=True, exist_ok=True)
        self.client.token_path.symlink_to(self.root/'elsewhere')
        self.assertEqual(self.client.status()['state'],'unsafe_token')

    def test_configure_command_keeps_secret_values_out_of_output(self):
        run=subprocess.run([sys.executable,'-IB',oauth.__file__,'configure','--hermes-home',str(self.home),
                            '--client-file',str(self.source)],capture_output=True,text=True)
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertNotIn(self.export['installed']['client_secret'],run.stdout+run.stderr)
        self.assertEqual(self.client.status()['state'],'missing_token')

    def test_configure_command_reports_invalid_json_without_echoing_it(self):
        self.source.write_text('sensitive-fixture-invalid-json')
        run=subprocess.run([sys.executable,'-IB',oauth.__file__,'configure','--hermes-home',str(self.home),
                            '--client-file',str(self.source)],capture_output=True,text=True)
        self.assertNotEqual(run.returncode,0)
        self.assertNotIn('sensitive-fixture-invalid-json',run.stderr+run.stdout)
        self.assertNotIn('Traceback',run.stderr)

    def test_git_ignores_client_export_and_profile_grant(self):
        root=Path(__file__).resolve().parents[2]
        paths=['scratch/google_client_secret.json','client_secret_x.apps.googleusercontent.com.json',
               'profile/plugin-data/wisp-core/gmail/token.json']
        result=subprocess.run(['git','-C',str(root),'check-ignore','--stdin'],input='\n'.join(paths)+'\n',
                              capture_output=True,text=True)
        self.assertEqual(set(result.stdout.splitlines()),set(paths))
