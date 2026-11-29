import importlib.util
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from test_core import CORE, load_core


NEUTRAL = {'primary': None, 'references': []}


@unittest.skipUnless(sys.platform == 'linux', 'workspace browsing uses Linux directory descriptors and mount IDs')
class WorkspacePickerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        load_core()
        from wisp_test_core.store import Store
        self.store = Store(self.root / 'state')
        self.home = self.root / 'home'
        self.projects = self.home / 'projects'
        self.primary = self.projects / 'demo'
        self.reference = self.projects / 'handbook'
        self.documents = self.home / 'Documents'
        for path in (self.primary, self.reference, self.documents, self.home / 'personal'):
            path.mkdir(parents=True)
        home = patch('pathlib.Path.home', return_value=self.home)
        home.start()
        self.addCleanup(home.stop)

    def picker(self):
        from wisp_test_core.workspace_picker import WorkspacePicker
        return WorkspacePicker(self.store)

    def test_new_session_is_neutral_and_only_allowed_roots_are_discovered(self):
        picker = self.picker()
        self.assertEqual(picker.selection('one'), NEUTRAL)
        self.assertEqual(picker.state('one')['recent'], [])
        listing = picker.browse()
        self.assertEqual({row['path']: row['selectable'] for row in listing['directories']},
                         {str(self.projects): False, str(self.documents): True})
        self.assertFalse(listing['selectable'])
        self.assertEqual(picker.set_selection('one', str(self.documents), []),
                         {'primary': str(self.documents), 'references': []})
        with self.assertRaises(ValueError):
            picker.set_selection('one', str(self.projects), [])

    def test_session_roles_persist_and_profile_recents_are_shared(self):
        picker = self.picker()
        selection = {'primary': str(self.primary), 'references': [str(self.reference), str(self.documents)]}
        self.assertEqual(picker.set_selection('one', **selection), selection)
        self.assertEqual(self.picker().selection('one'), selection)
        self.assertEqual(picker.selection('two'), NEUTRAL)
        self.assertEqual(picker.state('two')['recent'], [selection['primary'], *selection['references']])
        self.assertEqual(picker.set_selection('two', None, [str(self.reference)]),
                         {'primary': None, 'references': [str(self.reference)]})
        self.assertEqual(picker.state('one')['recent'][0], str(self.reference))
        self.assertEqual(picker.set_selection('one', None, []), NEUTRAL)
        self.assertEqual(picker.selection('two')['references'], [str(self.reference)])

    def test_invalid_replacement_preserves_the_previous_selection(self):
        picker = self.picker()
        previous = picker.set_selection('one', str(self.primary), [str(self.reference)])
        child = self.primary / 'nested'
        child.mkdir()
        for primary, refs in (
            (str(self.primary), [str(self.primary)]),
            (str(self.primary), [str(child)]),
            (str(child), [str(self.primary)]),
            (None, [str(self.reference), str(self.reference)]),
            (None, [str(self.reference)] * 17),
            (str(self.home / 'personal'), []),
            (str(self.primary / '..' / self.reference.name), []),
            (str(self.root), []),
        ):
            with self.subTest(primary=primary, refs=refs), self.assertRaises(ValueError):
                picker.set_selection('one', primary, refs)
        self.assertEqual(picker.selection('one'), previous)
        self.assertEqual(picker.state('one')['recent'], [str(self.primary), str(self.reference)])

    def test_browse_is_one_level_and_hides_sensitive_directories_and_files(self):
        for name in ('.hidden', 'credentials', 'SSH', 'token_cache'):
            (self.projects / name).mkdir()
        (self.primary / 'nested').mkdir()
        (self.projects / 'file.txt').write_text('file contents should not be exposed')
        listing = self.picker().browse(str(self.projects))
        self.assertEqual(listing['parent'], None)
        self.assertEqual([row['name'] for row in listing['directories']], ['demo', 'handbook'])
        self.assertEqual(self.picker().browse(str(self.primary))['parent'], str(self.projects))
        for name in ('.hidden', 'credentials', 'SSH', 'token_cache', 'file.txt'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.picker().browse(str(self.projects / name))

    def test_symlink_is_refused_in_listing_and_after_selection(self):
        picker = self.picker()
        picker.set_selection('one', str(self.primary), [str(self.reference)])
        picker.set_bookmark(str(self.primary), True)
        self.primary.rmdir()
        try:
            self.primary.symlink_to(self.home / 'personal', target_is_directory=True)
        except OSError:
            self.skipTest('directory symlinks unavailable')
        with self.assertRaisesRegex(ValueError, 'WORKSPACE_SELECTION_UNAVAILABLE'):
            picker.selection('one')
        with self.assertRaises(ValueError):
            picker.browse(str(self.primary))
        self.assertEqual([row['path'] for row in picker.browse(str(self.projects))['directories']], [str(self.reference)])
        state = picker.state('one')
        self.assertTrue(state['selection_unavailable'])
        self.assertEqual(state['selection'], {'primary': None, 'references': [str(self.reference)]})
        self.assertEqual(state['recent'], [str(self.reference)])
        self.assertEqual(state['bookmarks'], [])
        picker.set_selection('one', **state['selection'])
        self.assertEqual(picker.selection('one'), state['selection'])

    def test_full_path_can_open_a_directory_beyond_the_capped_listing(self):
        picker = self.picker()
        for index in range(200):
            (self.projects / f'folder-{index:03d}').mkdir()
        target = self.projects / 'zzz-target'
        target.mkdir()
        listing = picker.browse(str(self.projects))
        self.assertTrue(listing['truncated'])
        self.assertEqual(len(listing['directories']), 200)
        self.assertNotIn(str(target), [row['path'] for row in listing['directories']])
        self.assertTrue(picker.browse(str(target))['selectable'])
        with picker.open_selected_directory(str(target)) as fd:
            self.assertEqual(os.fstat(fd).st_ino, target.stat().st_ino)
        with self.assertRaises(OSError):
            os.fstat(fd)

    def test_mount_boundaries_exclude_selected_roots_and_nested_children(self):
        from wisp_test_core import workspace_picker
        picker = self.picker()
        mounted = self.primary / 'mount'
        nested = mounted / 'nested'
        nested.mkdir(parents=True)
        picker.set_selection('one', str(nested), [str(self.documents)])
        mounted_inodes = {path.stat().st_ino for path in (mounted, self.documents)}
        self.assertTrue(all(path.stat().st_dev == self.home.stat().st_dev for path in (mounted, self.documents)))

        def mount_id(fd):
            return 385 if os.fstat(fd).st_ino in mounted_inodes else 384

        with patch.object(workspace_picker, '_mount_id', side_effect=mount_id, create=True):
            self.assertEqual([row['path'] for row in picker.browse()['directories']], [str(self.projects)])
            self.assertEqual(picker.browse(str(self.primary))['directories'], [])
            for path in (mounted, nested, self.documents):
                with self.subTest(path=path):
                    with self.assertRaisesRegex(ValueError, 'WORKSPACE_MOUNT_REJECTED'):
                        picker.browse(str(path))
                    with self.assertRaisesRegex(ValueError, 'WORKSPACE_MOUNT_REJECTED'):
                        picker.set_selection('two', str(path), [])
            with self.assertRaisesRegex(ValueError, 'WORKSPACE_SELECTION_UNAVAILABLE'):
                picker.selection('one')

    def test_missing_no_follow_or_mount_data_fails_closed(self):
        from wisp_test_core import workspace_picker
        picker = self.picker()
        with patch.object(workspace_picker.os, 'supports_dir_fd', set()):
            with self.assertRaisesRegex(ValueError, 'WORKSPACE_ISOLATION_UNAVAILABLE'):
                picker.browse(str(self.projects))
        with patch.object(workspace_picker, '_mount_id',
                          side_effect=ValueError('WORKSPACE_ISOLATION_UNAVAILABLE'), create=True):
            with self.assertRaisesRegex(ValueError, 'WORKSPACE_ISOLATION_UNAVAILABLE'):
                picker.browse()
            with self.assertRaisesRegex(ValueError, 'WORKSPACE_ISOLATION_UNAVAILABLE'):
                picker.set_selection('one', str(self.primary), [])

    def test_sensitive_worker_names_are_not_selectable_or_listed(self):
        picker = self.picker()
        names = ['team credentials', 'browser.cookies', 'service api-key', 'identity.pem', 'vendor', 'rtl\u202etext']
        for name in names:
            (self.projects / name).mkdir()
        self.assertEqual([row['name'] for row in picker.browse(str(self.projects))['directories']], ['demo', 'handbook'])
        for name in names:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'WORKSPACE_PATH_DENIED'):
                picker.set_selection('one', str(self.projects / name), [])

    def test_workspace_roots_cannot_grant_the_plugin_profile(self):
        from wisp_test_core.store import Store
        from wisp_test_core.workspace_picker import WorkspacePicker
        profile = self.documents / 'fixture-profile'
        picker = WorkspacePicker(Store(profile / 'plugin-data/wisp-core'))
        self.assertEqual(picker.browse(str(self.documents))['directories'], [])
        with self.assertRaises(ValueError):
            picker.browse(str(profile))
        with self.assertRaises(ValueError):
            picker.set_selection('one', str(self.documents), [])

    def test_bookmark_changes_are_profile_local_and_idempotent(self):
        picker = self.picker()
        path = str(self.reference)
        picker.set_bookmark(path, True)
        self.picker().set_bookmark(path, True)
        self.assertEqual(self.picker().state('two')['bookmarks'], [path])
        picker.set_bookmark(path, False)
        self.picker().set_bookmark(path, False)
        self.assertEqual(picker.state('one')['bookmarks'], [])
        self.assertEqual(picker.selection('one'), NEUTRAL)

    def test_api_reuses_private_namespace_and_does_not_echo_invalid_paths(self):
        spec = importlib.util.spec_from_file_location('wisp_workspace_picker_api', CORE / 'dashboard/plugin_api.py')
        api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(api)
        app = FastAPI()
        app.include_router(api.router)
        with patch.object(api, 'get_service', return_value=SimpleNamespace(store=self.store)), TestClient(app) as client:
            query = {'session_id': 'one'}
            state = client.get('/workspaces', params=query)
            self.assertEqual(state.status_code, 200, state.text)
            self.assertEqual(state.json()['selection'], NEUTRAL)
            self.assertIn('no-store', state.headers['Cache-Control'])
            data = {**query, 'primary': None, 'references': [str(self.reference)]}
            update = client.put('/workspaces', json=data)
            self.assertEqual(update.status_code, 200, update.text)
            self.assertEqual(update.json()['selection']['references'], data['references'])
            bookmark = client.put('/workspaces/bookmarks', json={**query, 'path': str(self.reference), 'enabled': True})
            self.assertEqual(bookmark.status_code, 200, bookmark.text)
            self.assertEqual(bookmark.json()['bookmarks'], data['references'])
            browse = client.get('/workspaces/browse', params={**query, 'path': str(self.projects)})
            self.assertEqual(browse.status_code, 200, browse.text)
            self.assertNotEqual(browse.json()['directories'], [])
            private = str(self.root / 'private__do_not_echo')
            for response in (client.get('/workspaces/browse', params={**query, 'path': private}),
                             client.put('/workspaces', json={**data, 'primary': private}),
                             client.put('/workspaces', json={**data, 'primary': [private]})):
                self.assertIn(response.status_code, (409, 422))
                self.assertNotIn(private, response.text)
