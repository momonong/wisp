"""Wisp opts its dedicated Hermes home into the native chat-first layout once."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_core import load_core


class DesktopLayoutTests(unittest.TestCase):
    def setUp(self):
        load_core()
        from wisp_test_core import runtime
        from hermes_cli import ui_preferences
        self.runtime = runtime
        self.preferences = ui_preferences
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / 'wisp'
        self.plugin = self.home / 'plugins' / 'wisp-core'
        self.plugin.mkdir(parents=True)
        environment = patch.dict(os.environ, {'HERMES_HOME': str(self.home)})
        environment.start()
        self.addCleanup(environment.stop)

    def test_native_simple_default_is_seeded_once_and_respects_later_advanced_choice(self):
        mode = 'hermes.desktop.interfaceMode.v1'
        other = 'hermes.desktop.fileBrowserOpen'
        self.preferences.write_preferences({other: 'true'})
        self.runtime.seed_chat_layout(self.plugin)
        first = self.preferences.read_preferences()
        self.assertEqual(first['values'][mode], 'simple')
        self.assertEqual(first['values'][other], 'true')
        self.runtime.seed_chat_layout(self.plugin)
        self.assertEqual(self.preferences.read_preferences(), first)
        advanced = self.preferences.write_preferences({mode: None})
        self.runtime.seed_chat_layout(self.plugin)
        self.assertEqual(self.preferences.read_preferences(), advanced)

    def test_checkout_other_profile_and_named_profile_cannot_seed_a_shared_store(self):
        for plugin in (Path(__file__).parent, self.home.parent / 'other' / 'plugins' / 'wisp-core'):
            self.runtime.seed_chat_layout(plugin)
            self.assertFalse(self.preferences.store_path().exists())
        profile = self.home / 'profiles' / 'secondary'
        with patch.dict(os.environ, {'HERMES_HOME': str(profile)}):
            self.runtime.seed_chat_layout(profile / 'plugins' / 'wisp-core')
            self.assertEqual(self.preferences.store_path().parent, self.home)
            self.assertFalse(self.preferences.store_path().exists())
