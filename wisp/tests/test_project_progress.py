from contextlib import closing, nullcontext
import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from test_core import CORE, load_core


class ProjectProgressTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        load_core()
        from wisp_test_core.store import Store
        self.store = Store(Path(tmp.name) / 'profile/plugin-data/wisp-core')
        spec = importlib.util.spec_from_file_location('wisp_progress_api', CORE / 'dashboard/plugin_api.py')
        api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(api)
        self.progress = importlib.import_module(api.name + '.project_progress')
        self.enterContext(patch.object(self.progress, '_gpu_cache', None))
        self.read_gpu = self.progress._gpu_usage
        self.gpu = self.enterContext(patch.object(self.progress, '_gpu_usage', return_value=[]))
        self.enterContext(patch.object(api, 'get_service', return_value=SimpleNamespace(store=self.store)))
        app = FastAPI()
        app.include_router(api.router)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_driver_unavailable_does_not_block_progress_and_no_identifiers_leak(self):
        self.sessions([])
        self.overview()
        self.overview()
        self.gpu.assert_called_once()
        with patch.object(self.progress.Path, 'is_file', return_value=True), \
                patch.object(self.progress.subprocess, 'run') as driver:
            driver.return_value.stdout = 'NVIDIA GeForce RTX 5090 Laptop GPU, 12, 910, 24576\n'
            self.assertEqual(self.read_gpu(), [
                dict(name='RTX 5090 Laptop', percent=12, used_mib=910, total_mib=24576)])
            driver.return_value.stdout = 'other, 130, 3, 1'
            self.assertEqual(self.read_gpu(), [])
            driver.side_effect = OSError()
            self.assertEqual(self.read_gpu(), [])

    def sessions(self, rows, native=None):
        def page(**args):
            self.assertFalse(args['include_archived'])
            self.assertEqual(args['exclude_sources'], ['cron'])
            first = args['offset']
            return rows[first:first + args['limit']]

        db = SimpleNamespace(list_sessions_rich=page)
        self.enterContext(patch.object(self.progress.projects, 'session_db', return_value=nullcontext(db)))
        self.enterContext(patch.object(self.progress.projects, 'native_directory', return_value=native or ({}, {})))

    def insert(self, sid, ident, status, **facts):
        task = dict(session_id=sid, objective_id=ident, status=status, objective='確認合成結果', updated_at=1)
        with self.store.connection() as conn:
            conn.execute('INSERT INTO tasks VALUES (?,?,?)', (ident, sid, json.dumps({**task, **facts})))

    def overview(self):
        with closing(sqlite3.connect(self.store.db)) as observer:
            version = observer.execute('PRAGMA data_version').fetchone()
            result = self.client.get('/project-progress')
            self.assertEqual(observer.execute('PRAGMA data_version').fetchone(), version)
        self.assertEqual(result.status_code, 200, result.text[:100])
        self.assertIn('no-store', result.headers['cache-control'])
        return result.json()

    def test_grouping_and_visible_identity_do_not_materialize_or_expose_archives(self):
        native_id = 'hermes:' + 'a' * 64
        self.sessions([{'id': 'tip', '_lineage_ids': ['old', 'tip']}, {'id': 'pending'},
                       {'id': 'empty'}, {'id': 'native'}, {'id': 'picker'}, {'id': 'repo'},
                       {'id': 'hidden', 'hidden': True}, {'id': 'job', 'source': 'cron'},
                       {'id': 'archived', 'archived': True}],
                      ({'old': native_id, 'native': native_id}, {native_id: 'Same'}))
        with self.store.connection() as conn:
            self.progress.projects.apply_choice(conn, 'old', 'Same', 'same')
            conn.execute('INSERT INTO conversation_project_reservations VALUES (?,?,?,?)',
                         ('pending', 'Same', 'same', 1))
            conn.execute('CREATE TABLE workspace_selection (session TEXT PRIMARY KEY, body TEXT)')
            conn.execute('INSERT INTO workspace_selection VALUES (?,?)',
                         ('picker', json.dumps({'primary': '/fixture/private/Picker'})))
        for sid in ('old', 'tip', 'job', 'foreign', 'archived', 'hidden', 'picker', 'repo'):
            self.insert(sid, sid + '-card', 'RUNNING', repo='/fixture/private/Folder')
        data = self.overview()
        self.assertEqual((data['totals']['conversations'], data['totals']['tasks']), (6, 4))
        groups = {p['group']: p for p in data['projects']}
        self.assertEqual(set(groups), {'same', native_id, 'picker', 'folder', None})
        self.assertEqual(groups['same']['counts']['conversations'], 2)
        self.assertEqual({i['session_id'] for i in groups['same']['items']}, {'tip', 'old'})
        self.assertEqual({i['conversation_id'] for i in groups['same']['items']}, {'tip'})
        self.assertEqual(groups[None]['items'], [])
        self.assertNotIn('/fixture', json.dumps(data))

    def test_categories_use_the_original_project_identity_and_preserve_all_card_counts(self):
        native = 'hermes:' + 'a'*64
        self.sessions([{'id':'same'}, {'id':'manual'}, {'id':'blank'}],
                      ({'same':native}, {native:'Notes'}))
        with self.store.connection() as conn:
            self.progress.projects.apply_choice(conn, 'manual', 'Notes', 'notes')
        self.insert('same', 'a', 'RUNNING')
        self.insert('manual', 'b', 'REVIEW')
        before = self.overview()
        groups = {p['group']:p for p in before['projects']}
        self.assertEqual(groups[native]['category'], '研究與寫作')
        self.assertIsNone(groups[None]['category_key'])
        self.assertNotEqual(groups[native]['category_key'], groups['notes']['category_key'])
        key = groups['notes']['category_key']
        saved = self.client.put('/project-category', json={'category_key':key, 'category':'日誌'})
        self.assertEqual(saved.status_code, 200)
        after = self.overview()
        self.assertEqual(before['totals'], after['totals'])
        self.assertEqual({p['group']:p['category'] for p in after['projects']},
                         {native:'研究與寫作', 'notes':'日誌', None:''})
        for a, b in zip(before['projects'], after['projects']):
            self.assertEqual(a['items'], b['items'])

    def test_count_only_accepted_deliveries_and_show_current_checks(self):
        self.sessions([{'id': 'chat'}])
        self.insert('chat', 'review', 'REVIEW', updated_at=20, candidate_fingerprint='current',
                    approval_version=3, allowed_commands=[{'id': 'test'}],
                    checks=[{'id': 'test', 'fingerprint': 'old', 'version': 3, 'exit_code': 0}])
        self.insert('chat', 'waiting', 'WAITING_CHECKPOINT', stage_index=0, locked_spec={'stages': [{}, {}]})
        self.insert('chat', 'accepted', 'ACCEPTED')
        self.insert('chat', 'applied', 'ACCEPTED', integration={'status': 'APPLIED'})
        self.insert('chat', 'delivered', 'ACCEPTED', completion={'source_apply_required': False})
        self.insert('chat', 'reverted', 'ACCEPTED', integration={'status': 'ROLLED_BACK'})
        self.insert('chat', 'unconfirmed', 'TERMINATION_UNKNOWN')
        self.insert('chat', 'inconsistent', 'REVIEW', integration={'status': 'APPLIED'})
        self.insert('chat', 'unknown', 'ACCEPTED', integration={'status': 'unexpected'},
                    completion={'source_apply_required': False})
        self.insert('chat', 'failed', 'FAILED')
        self.insert('chat', 'active', 'VERIFYING')
        self.insert('chat', 'draft', 'DRAFT')
        data = self.overview()
        project, = data['projects']
        self.assertEqual(project['counts'], data['totals'])
        self.assertEqual(data['totals'], dict(conversations=1, tasks=12, running=1, decision=6,
                                             failed=1, completed=2, other=2))
        self.assertEqual(project['items'][0]['objective_id'], 'review')
        self.assertEqual(project['items'][0]['updated_at'], 20)
        self.assertIn('0/1', project['items'][0]['summary'])
        self.assertTrue(any('第 1/2 階段' in item['summary'] for item in project['items']))
        completed = {i['objective_id'] for i in project['items'] if i['state'] == 'completed'}
        self.assertEqual(completed, {'applied', 'delivered'})

    def test_team_is_advisory_without_probes_or_private_card_fields(self):
        self.sessions([{'id': 'chat', 'title': '檢查/private/example',
                        'git_repo_root': '/private/user@example.org'}])
        self.insert('chat', 'a', 'PROPOSED', objective='確認修改。\nprivate-details', mode='quick_fix',
                    allowed_paths=['private-file'], allowed_commands=[{'id': 't'}], repo='/private/work',
                    model='gpt-6.3-astra', provider='hermes-openai-codex', reasoning_effort='high',
                    approval_token='private-token', diff='private-diff', source={'owner': 'private-owner'})
        self.insert('chat', 'b', 'RUNNING', model='gpt-6.3-astra', objective='token=private-secret',
                    team={'state': 'running', 'parts': [{'service': 'codex', 'state': 'received'},
                          {'service': 'gemini', 'state': 'running', 'work': 'test', 'prompt': 'private-msg'}]})
        self.insert('chat', 'c', 'RUNNING', model='private-model', objective='檢查D:\\private\\app')
        self.insert('chat', 'd', 'PROPOSED', mode='quick_fix', allowed_paths=['a'], allowed_commands=[{'id': 't'}],
                    repo='/private/work', model='gpt-6.3-astra', provider='hermes-openai-codex',
                    reasoning_effort='high', workspace_selection={'references': ['/private/ref']})
        with patch.object(self.progress.team_development, '_read', side_effect=AssertionError):
            result = self.overview()
        cards = {item['objective_id']: item for item in result['projects'][0]['items']}
        self.assertTrue(cards['a']['team_available'])
        self.assertEqual(cards['a']['model'], 'gpt-6.3-astra')
        self.assertFalse(cards['b']['team_available'])
        self.assertFalse(cards['d']['team_available'])
        self.assertIn('Gemini', cards['b']['summary'])
        self.assertIn('1/2', cards['b']['summary'])
        self.assertNotIn('model', cards['b'])
        self.assertNotIn('private', json.dumps(result))

    def test_totals_cover_multiple_session_pages_and_more_than_fifty_cards(self):
        self.sessions([{'id': f'chat-{n}'} for n in range(501)])
        with self.store.connection() as conn:
            conn.executemany('INSERT INTO tasks VALUES (?,?,?)',
                             [(f'item-{n}', 'chat-500', '{"status":"FAILED"}') for n in range(51)])
        data = self.overview()
        self.assertEqual(data['totals']['conversations'], 501)
        self.assertEqual(data['totals']['failed'], 51)
        self.assertEqual(len(data['projects'][0]['items']), 51)

    def test_no_visible_sessions_or_untrusted_identity(self):
        with patch.object(self.progress.projects, 'session_db', return_value=nullcontext(None)):
            self.assertEqual(self.overview()['totals'], self.progress._counts())
        self.sessions([])
        self.assertEqual(self.overview()['projects'], [])
        self.sessions([{'id': 'chat'}])
        self.insert('chat', 'a', 'REVIEW', session_id='private-foreign')
        result = self.client.get('/project-progress')
        self.assertEqual(result.status_code, 503)
        self.assertEqual(result.json()['detail'], 'PROJECT_PROGRESS_UNAVAILABLE')

    def test_sensitive_groups_keep_distinct_opaque_identities(self):
        self.sessions([{'id': 'a'}, {'id': 'b'}, {'id': 'empty'}],
                      ({'a': '/private/A', 'b': '/private/B'}, {'/private/A': '/private/A', '/private/B': 'B'}))
        data = self.overview()
        self.assertNotIn('private', json.dumps(data))
        self.assertEqual(len({p['group'] for p in data['projects']}), 3)
        self.assertEqual(data['projects'][0]['project'], '私人專案')

    @unittest.skipUnless(importlib.util.find_spec('hermes_state'), 'Hermes SessionDB is required')
    def test_real_compression_and_archive(self):
        from hermes_state import SessionDB
        path = self.store.root.parent.parent / 'state.db'
        with closing(SessionDB(path)) as db:
            db.create_session('old', 'desktop')
            db.end_session('old', 'compression')
            db.create_session('tip', 'desktop', parent_session_id='old')
            db.create_session('archive', 'desktop')
        with closing(sqlite3.connect(path)) as conn:
            conn.execute("UPDATE sessions SET archived=1 WHERE id='archive'")
            conn.commit()
        self.insert('old', 'a', 'REVIEW')
        self.insert('archive', 'b', 'RUNNING')
        result = self.overview()
        self.assertEqual(result['totals']['conversations'], 1)
        item, = result['projects'][0]['items']
        self.assertEqual((item['session_id'], item['conversation_id']), ('old', 'tip'))
