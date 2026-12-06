import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import sys


@unittest.skipUnless(sys.platform == 'linux', 'Wisp native package targets Linux')
class NativeDesktopTests(unittest.TestCase):
    def test_separate_package_and_window_state_share_only_the_configured_task_profile(self):
        from wisp import native_desktop
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runtime = root / 'engine'
            dist = runtime / 'dist'
            dist.mkdir(parents=True)
            (dist / 'index.html').write_text('<head><title>Hermes</title>'
                '<link rel="icon" sizes="180x180" href="./apple-touch-icon.png"></head>')
            (dist / 'apple-touch-icon.png').write_bytes(b'engine icon')
            for name in ('electron-preload.js', 'electron-main.mjs', 'preview-guest-preload.js'):
                (dist / name).touch()
            profile = root / 'profile'
            config = {'desktop': {'app': str(runtime), 'executable': sys.executable,
                                  'hermes_root': str(root), 'version': '0.23.2'},
                      'desktop_data': str(root / 'original-ui'), 'hermes_home': str(profile)}
            with patch.object(native_desktop, 'user_data_home', return_value=root), \
                    patch.object(native_desktop.subprocess, 'Popen') as popen:
                popen.return_value.wait.side_effect = subprocess.TimeoutExpired('electron', 1)
                self.assertEqual(native_desktop.launch(config, {'HERMES_HOME': str(profile)}), 0)
                args, options = popen.call_args
                app = Path(args[0][-1])
                self.assertNotEqual(app, runtime)
                self.assertEqual(json.loads((app / 'package.json').read_text())['name'], 'wisp')
                self.assertTrue((app / 'dist/electron-main.mjs').samefile(dist / 'electron-main.mjs'))
                self.assertIn('wisp-home.js', (app / 'dist/index.html').read_text())
                self.assertIn('sizes="512x512"', (app / 'dist/index.html').read_text())
                self.assertEqual((app / 'dist/apple-touch-icon.png').read_bytes(), (app / 'assets/icon.png').read_bytes())
                self.assertEqual((dist / 'apple-touch-icon.png').read_bytes(), b'engine icon')
                self.assertNotIn('wisp-home.js', (dist / 'index.html').read_text())
                self.assertFalse(any(arg.startswith(('--app=', 'http')) for arg in args[0]))
                self.assertIn('--class=wisp', args[0])
                self.assertEqual(options['env']['HERMES_HOME'], str(profile))
                self.assertNotEqual(options['env']['HERMES_DESKTOP_USER_DATA_DIR'], config['desktop_data'])
                self.assertFalse(Path(config['desktop_data']).exists())
                self.assertEqual(native_desktop.launch(config, {'HERMES_HOME': str(profile)}), 0)
                self.assertEqual(popen.call_args.args[0][-1], str(app))
