import importlib.util
import json
import sqlite3
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from test_core import CORE, load_core


@unittest.skipUnless(importlib.util.find_spec('hermes_state'), 'Hermes SessionDB is required')
class ConversationProjectsTests(unittest.TestCase):
    def setUp(self):
        from hermes_state import SessionDB

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / 'test-profile'
        load_core()
        from wisp_test_core.store import Store
        self.store = Store(self.home / 'plugin-data/wisp-core')
        db = SessionDB(self.home / 'state.db')
        try:
            for session, title, source in [('chat-root', 'Workflow design', 'desktop'),
                                           ('chat-old', 'Research results', 'desktop'),
                                           ('chat-alone', 'Personal discussion', 'desktop'),
                                           ('cron-job', 'Scheduled check', 'cron')]:
                db.create_session(session, source)
                db.set_session_title(session, title)
            db.end_session('chat-root', 'compression')
            db.create_session('chat-tip', 'desktop', parent_session_id='chat-root')
        finally:
            db.close()
        self.workspace = '/home/fixture/projects/Wisp'
        with self.store.connection() as conn:
            conn.execute('CREATE TABLE workspace_selection (session TEXT PRIMARY KEY, body TEXT NOT NULL)')
            conn.execute('INSERT INTO workspace_selection VALUES (?,?)',
                         ('chat-root', json.dumps({'primary': self.workspace, 'references': ['/fixture/Notes']})))
            conn.execute('INSERT INTO tasks VALUES (?,?,?)', ('task-old', 'chat-old',
                         json.dumps({'repo': '/fixture/work/NeuroAI', 'updated_at': 10})))
        spec = importlib.util.spec_from_file_location('wisp_projects_api', CORE / 'dashboard/plugin_api.py')
        api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(api)
        app = FastAPI()
        app.include_router(api.router)
        self.api = api
        service = patch.object(api, 'get_service', side_effect=lambda: SimpleNamespace(store=self.store))
        service.start()
        self.addCleanup(service.stop)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def list(self, **params):
        response = self.client.get('/conversation-projects', params=params)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn('no-store', response.headers['cache-control'])
        return response.json()

    def assign(self, session, mode, **fields):
        return self.client.put('/conversation-projects', json={'session_id': session, 'mode': mode, **fields})

    def test_legacy_sessions_are_grouped_and_page_without_raw_paths_or_jobs(self):
        result = self.list(focused='chat-root')
        projects = {row['id']: row['project'] for row in result['items']}
        self.assertEqual(projects, {'chat-tip': 'Wisp', 'chat-old': 'NeuroAI', 'chat-alone': None})
        self.assertEqual(result['focused']['key'], 'chat-root')
        self.assertEqual(result['focused']['id'], 'chat-tip')
        self.assertNotIn('/fixture/', json.dumps(result))
        first = self.list(limit=1, focused='chat-tip')
        following = self.list(limit=2, offset=first['next_offset'])
        self.assertEqual(len(first['items']) + len(following['items']), 3)
        self.assertIsNone(following['next_offset'])

    def test_review_tracks_compacted_conversation_and_only_current_evidence(self):
        from wisp_test_core.service import Service
        service = Service(self.store.root, launch=lambda _: self.fail('must not launch'))
        repo = self.home / 'private-repo'
        repo.mkdir()
        (repo / 'a.py').write_text('print(1)\n')
        task = service.propose('chat-root', repo, {'objective': 'Verify the new project view',
            'read_paths': ['a.py'], 'allowed_paths': ['a.py'],
            'allowed_commands': [{'id': 'test', 'argv': ['python3', '-B', 'a.py']}],
            'model': 'test-model', 'provider': 'hermes-openai-codex'})
        ident = task['objective_id']
        service.record_note('chat-root', ident, 1, '1'*32, 'decision', 'show the portfolio first')
        service.record_note('chat-root', ident, 1, '2'*32, 'decision', 'stale decision')
        service.update_note('chat-root', ident, 1, '2'*32, 1, 'withdrawn')
        self.store.update(ident, lambda t: t.update(candidate_fingerprint='latest', diff='+' * 8021,
            changes=['a.py'], checks=[{'id':'test', 'version':1, 'fingerprint':'old',
                                        'exit_code':0, 'output':'private logs'}]))
        before = self.store.load(ident)
        def review(session):
            return self.client.get('/conversation-review', params={'session_id': session})
        response = review('chat-tip')
        self.assertEqual(response.status_code, 200, response.text[:100])
        self.assertIn('no-store', response.headers['cache-control'])
        card, = response.json()['tasks']
        self.assertEqual(card['tests'], {'passed':0, 'required':1})
        self.assertEqual(card['files'], ['a.py'])
        self.assertTrue(card['diff_truncated'])
        self.assertEqual(len(card['diff']), 8000)
        self.assertEqual(card['notes'], [{'kind':'decision', 'text':'show the portfolio first', 'source':'gui'}])
        for secret in ['private-repo', 'private logs', 'stale decision', 'approval_version']:
            self.assertNotIn(secret, response.text)
        self.assertEqual(review('chat-alone').json()['tasks'], [])
        for unknown in ('chat-root', 'cron-job', 'missing'):
            self.assertEqual(review(unknown).status_code, 404)
        self.assertEqual(self.store.load(ident), before)
        self.store.update(ident, lambda t: t['checks'][0].update(fingerprint='latest'))
        self.assertEqual(review('chat-tip').json()['tasks'][0]['tests']['passed'], 1)
        from wisp_test_core import history_evidence
        from test_history_evidence import entry
        history_evidence.save(self.store, str(repo), history_evidence.prepare({'entries':[entry(1)]}, {'T07'}), 'test')
        self.assertNotIn('history_quotes', review('chat-tip').json())
        service.set_project_sharing('chat-root', ident, 1, True)
        self.assertEqual(review('chat-tip').json()['history_quotes'][0]['quote'], '原句 1')
        self.assertNotIn('history_quotes', review('chat-alone').json())
        self.assertNotIn('history_quotes', service.project_context('chat-tip', repo))
        service.set_project_sharing('chat-root', ident, 1, False)
        self.assertNotIn('history_quotes', review('chat-tip').json())

    def test_task_catalogue_retains_cards_without_an_active_conversation(self):
        with self.store.connection() as conn:
            task = {'objective': 'Read the Goal', 'status': 'ACCEPTED',
                    'integration': {'status': 'APPLIED'}, 'repo': '/private/path'}
            conn.execute('INSERT INTO tasks VALUES (?,?,?)', ('retained', 'old-session', json.dumps(task)))
        response = self.client.get('/task-catalogue', params={'limit': 1})
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response.headers['cache-control'])
        self.assertEqual(response.json(), {
            'items': [{'objective_id': 'retained', 'session_id': 'old-session',
                       'objective': 'Read the Goal', 'status': 'APPLIED', 'title': 'Read the Goal'}], 'next_offset': 1})
        self.assertIsNone(self.client.get('/task-catalogue?offset=1&limit=1').json()['next_offset'])

    def test_override_persists_with_lineage_and_can_restore_workspace(self):
        from wisp_test_core.store import Store
        response = self.assign('chat-tip', 'named', label='  新專案  ')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['project'], '新專案')
        self.store = Store(self.store.root)
        self.assertEqual(self.list(focused='chat-root')['focused']['project'], '新專案')
        self.assertIsNone(self.assign('chat-root', 'unfiled').json()['project'])
        self.assertEqual(self.list(focused='chat-tip')['focused']['source'], 'manual')
        self.assertEqual(self.assign('chat-tip', 'workspace').json()['project'], 'Wisp')
        with self.store.connection(immediate=False) as conn:
            value = conn.execute('SELECT body FROM workspace_selection WHERE session=?', ('chat-root',)).fetchone()[0]
        self.assertEqual(json.loads(value)['primary'], self.workspace)

    def test_native_project_on_both_clients_and_empty_configured_folder(self):
        from hermes_cli import projects_db
        folder = self.home.parent / 'directory-one'
        folder.mkdir()
        with projects_db.connect_closing(self.home/'projects.db') as conn:
            projects_db.create_project(conn, name='閱讀計畫', folders=[str(folder)])
            projects_db.create_project(conn, name='空專案', folders=[str(self.home.parent/'directory-two')])
        with sqlite3.connect(self.home / 'state.db') as fixture:
            fixture.execute('UPDATE sessions SET cwd=? WHERE id=?', (str(folder),'chat-old'))
        result = self.list()
        self.assertEqual({p['project'] for p in result['projects']}, {'閱讀計畫','空專案','Wisp'})
        row = next(row for row in result['items'] if row['id']=='chat-old')
        self.assertEqual((row['source'],row['project']), ('hermes','閱讀計畫'))
        self.assertNotIn(str(folder), json.dumps(result))
        target = next(p for p in result['projects'] if p['project']=='空專案')
        moved = self.assign('chat-old','named',label=target['project'],group=target['group'],select=True)
        self.assertEqual(moved.json()['group'],target['group'])
        self.assertEqual(self.list(focused='chat-old')['focused']['project'],'空專案')
        self.assertEqual(self.assign('chat-old','workspace').json()['project'],'閱讀計畫')

    def test_reserved_project_visible_only_when_new_session_exists_and_retained_on_archive(self):
        from hermes_state import SessionDB
        sid = '20261213_121314_ab0123'
        for _ in range(2):
            r = self.assign(sid,'named',label='週末規劃',select=True,pending=True)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertTrue(r.json()['pending'])
        self.assertNotIn(sid, [i['id'] for i in self.list()['items']])
        db = SessionDB(self.home/'state.db')
        try:
            db.create_session(sid,'desktop')
            db.append_message(sid,'user','請整理下週末的規劃')
            self.assertEqual(self.list(focused=sid)['focused']['project'],'週末規劃')
            with sqlite3.connect(self.home / 'state.db') as fixture:
                fixture.execute('UPDATE sessions SET archived=1 WHERE id=?', (sid,))
            self.assertNotIn(sid,[i['id'] for i in self.list()['items']])
            self.assertIn(sid,[i['id'] for i in self.list(archived='true')['items']])
        finally:
            db.close()
        with self.store.connection(immediate=False) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM conversation_project_reservations').fetchone()[0],0)

    def test_foreign_sessions_jobs_and_bad_labels_cannot_be_assigned(self):
        from wisp_test_core.store import Store
        for session in ['foreign-id', 'cron-job']:
            self.assertEqual(self.assign(session, 'named', label='Other').status_code, 404)
        for label in [' ', 'x/y', '\u202eabc']:
            self.assertEqual(self.assign('chat-tip', 'named', label=label).status_code, 422)
        self.assertEqual(self.assign('chat-tip', 'unfiled', label='Other').status_code, 422)
        self.store = Store(self.home.parent / 'other-profile/plugin-data/wisp-core')
        self.assertEqual(self.list()['items'], [])
        self.assertEqual(self.assign('chat-tip', 'named', label='Other').status_code, 404)
