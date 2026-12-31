from contextlib import closing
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

    def test_category_follows_the_project_across_sessions_views_and_reopens(self):
        from wisp_test_core.store import Store
        first = self.list(focused='chat-root')
        active = first['focused']
        key = active['category_key']
        self.assertRegex(key, r'^[a-f0-9]{64}$')
        self.assertEqual(active['category'], 'AI 與開發')
        self.assertIsNone(next(i for i in first['items'] if i['id'] == 'chat-alone')['category_key'])
        self.assertNotIn('/fixture', json.dumps(first))
        updated = self.client.put('/project-category', json={'category_key': key, 'category': '  個人工具  '})
        self.assertEqual(updated.json(), {'category_key': key, 'category': '個人工具'})
        self.assertIn('no-store', updated.headers['cache-control'])
        self.store = Store(self.store.root)
        assigned = self.assign('chat-old', 'named', label='Wisp', select=True).json()
        self.assertEqual((assigned['category_key'], assigned['category']), (key, '個人工具'))
        page = self.list(focused='chat-root')
        group = next(p for p in page['projects'] if p['group'] == 'wisp')
        self.assertEqual((group['category_key'], group['category']), (key, '個人工具'))
        self.assertEqual(page['focused']['category'], '個人工具')
        self.assertEqual([i['category'] for i in page['items'] if i['group'] == 'wisp'], ['個人工具'] * 2)
        self.assertEqual(self.client.put('/project-category', json={'category_key': key, 'category': ''}).status_code, 200)
        self.assertEqual(self.list(focused='chat-root')['focused']['category'], '')
        self.assertEqual(self.assign('chat-old', 'named', label='mAkEr-_ Studio').json()['category'], '創作與興趣')
        self.assertEqual(self.assign('chat-old', 'named', label='Maker Studio Test').json()['category'], '')
        with self.store.connection(immediate=False) as conn:
            self.assertEqual(conn.execute('SELECT * FROM project_categories').fetchall(), [(key, '')])
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM tasks').fetchone()[0], 1)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM project_sharing').fetchone()[0], 0)

    def test_folds_seed_once_and_merge_per_category_across_devices(self):
        from wisp_test_core.store import Store
        workspace = self.client.get('/project-folds').json()['workspace']
        initial = {'workspace': workspace, 'revision': 0, 'collapsed': []}
        self.assertEqual(self.list()['project_folds'], initial)

        def save(revision, changes, accepted=None, **options):
            response = self.client.put('/project-folds', json=dict(workspace=workspace, revision=revision, changes=changes, **options))
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn('no-store', response.headers['cache-control'])
            result = response.json()
            self.assertEqual(result.pop('accepted'), list(changes) if accepted is None else accepted)
            return result

        desktop = save(0, {'AI 與開發': True}, initialize=True)
        self.assertEqual(desktop, {'workspace': workspace, 'revision': 1, 'collapsed': ['AI 與開發']})
        self.assertEqual(save(0, {'研究與寫作': True}, accepted=[], initialize=True), desktop)
        # The phone opens AI, then a delayed desktop edit touches two sections.
        self.assertEqual(save(1, {'AI 與開發': False}), {'workspace': workspace, 'revision': 2, 'collapsed': []})
        merged = save(1, {'AI 與開發': True, '研究與寫作': True}, accepted=['研究與寫作'])
        self.assertEqual(merged, {'workspace': workspace, 'revision': 3, 'collapsed': ['研究與寫作']})
        self.assertEqual(save(1, {'AI 與開發': True, '研究與寫作': True}, accepted=[]), merged)
        self.assertEqual(save(99, {'': True}, accepted=[]), merged)
        self.store = Store(self.store.root)
        self.assertEqual(self.list(limit=1)['project_folds'], merged)
        response = self.client.get('/project-folds')
        self.assertIn('no-store', response.headers['cache-control'])
        self.assertEqual(response.json(), merged)
        self.assertEqual(save(3, {'研究與寫作': False, '': False}), {'workspace': workspace, 'revision': 4, 'collapsed': []})
        self.assertEqual(save(0, {'AI 與開發': True}, initialize=True, accepted=[])['collapsed'], [])
        self.store = Store(self.home.parent / 'other-profile/plugin-data/wisp-core')
        other = self.client.get('/project-folds').json()
        self.assertNotEqual(workspace, other['workspace'])
        self.assertEqual(save(0, {'': True}, accepted=[]), other)
        self.assertEqual(other['collapsed'], [])

    def test_folds_accept_only_profile_categories_and_strict_boolean_changes(self):
        workspace = self.client.get('/project-folds').json()['workspace']
        key = self.list(focused='chat-root')['focused']['category_key']
        self.assertEqual(self.client.put('/project-category', json={'category_key': key, 'category': '自己的分類'}).status_code, 200)
        for invalid in [{'revision': -1}, {'revision': True}, {'changes': {}}, {'changes': {'': 1}},
                        {'changes': {'': 'false'}}, {'changes': {str(i): True for i in range(257)}},
                        {'profile': '/other'}, {'initialize': '1'}]:
            body = {'workspace': workspace, 'revision': 0, 'changes': {'': True}, **invalid}
            self.assertEqual(self.client.put('/project-folds', json=body).status_code, 422)
        changes = {'': True, '自己的分類': True, '已刪除的分類': True, '未設類別': True}
        result = self.client.put('/project-folds', json={'workspace': workspace, 'revision': 0, 'changes': changes})
        self.assertEqual(result.json(), {'workspace': workspace, 'accepted': ['', '自己的分類'], 'revision': 1, 'collapsed': ['', '自己的分類']})
        self.assertEqual(self.list(focused='chat-root')['focused']['category'], '自己的分類')

    def test_concurrent_devices_preserve_unrelated_changes(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from wisp_test_core.conversation_projects import ProjectFolds, project_folds

        workspace = self.client.get('/project-folds').json()['workspace']
        ready = Barrier(2, timeout=5)

        def write(category):
            update = ProjectFolds(workspace=workspace, revision=0, changes={category: True})
            ready.wait()
            with self.store.connection() as conn:
                return project_folds(conn, update)['revision']

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(write, ['研究與寫作', 'AI 與開發'])), [1, 2])
        self.assertEqual(self.client.get('/project-folds').json(),
                         {'workspace': workspace, 'revision': 2, 'collapsed': ['AI 與開發', '研究與寫作']})

    def test_category_requires_an_existing_local_project_and_plain_name(self):
        from wisp_test_core.store import Store
        key = self.list(focused='chat-root')['focused']['category_key']
        def put(category, target=key):
            return self.client.put('/project-category', json={'category_key':target, 'category':category})
        for invalid in (' ', 'a/b', 'a\\b', 'a\nb', '\u202eabc', '../', '.env', 'a@b', 'token=x', '未設類別', '全部類別', 'x'*21, 42):
            self.assertEqual(put(invalid).status_code, 422)
        self.assertEqual(put('分類', 'invalid').status_code, 422)
        self.assertEqual(put('分類', 'f'*64).status_code, 404)
        with self.store.connection(immediate=False) as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM project_categories').fetchone()[0], 0)
        self.store = Store(self.home.parent / 'other-profile/plugin-data/wisp-core')
        self.assertEqual(put('分類').status_code, 404)

    def propose(self, session='chat-root', objective='Verify the new project view'):
        from wisp_test_core.service import Service
        service = Service(self.store.root, launch=lambda _: self.fail('must not launch'))
        repo = self.home / 'private-repo'
        repo.mkdir()
        (repo / 'a.py').write_text('print(1)\n')
        task = service.propose(session, repo, {'objective': objective,
            'read_paths': ['a.py'], 'allowed_paths': ['a.py'],
            'allowed_commands': [{'id': 'test', 'argv': ['python3', '-B', 'a.py']}],
            'model': 'test-model', 'provider': 'hermes-openai-codex'})
        return service, repo, task

    def test_review_tracks_compacted_conversation_and_only_current_evidence(self):
        service, repo, task = self.propose()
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
        self.assertIsNone(response.json()['next_offset'])
        self.assertFalse(response.json()['more'])
        self.assertNotIn('session_id', card)
        self.assertNotIn('objective_id', card)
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

    def cards(self, session='chat-tip', **params):
        response = self.client.get('/conversation-cards', params={'session_id': session, **params})
        self.assertEqual(response.status_code, 200, response.text[:100])
        self.assertIn('no-store', response.headers['cache-control'])
        return response.json()

    def test_cards_recover_original_owner_without_exposing_task_details_or_writing(self):
        service, _, task = self.propose(objective='Verify the new project view.\nprivate-objective')
        ident = task['objective_id']
        service.record_note('chat-root', ident, 1, '1'*32, 'decision', 'private-note')
        self.store.update(ident, lambda t: t.update(candidate_fingerprint='private-latest', diff='+private-diff',
            summary='private-summary', approval_token='private-token', changes=['a.py'],
            checks=[{'id':'test', 'version':1, 'fingerprint':'old', 'exit_code':0, 'output':'private-log'}]))
        with closing(sqlite3.connect(self.store.db)) as observer:
            before = observer.execute('PRAGMA data_version').fetchone()
            page = self.cards(lineage='chat-old')
            self.assertEqual(observer.execute('PRAGMA data_version').fetchone(), before)
        item, = page['items']
        self.assertEqual(page, {'session_id': 'chat-tip', 'items': [item], 'next_offset': None})
        required = {'objective_id', 'session_id', 'title', 'status', 'integration_status', 'tests', 'next_step'}
        self.assertTrue(required <= item.keys() <= required | {'manual_acceptance', 'delivery'})
        self.assertEqual((item['objective_id'], item['session_id']), (ident, 'chat-root'))
        self.assertEqual(item['title'], 'Verify the new project view')
        self.assertEqual(item['tests'], {'passed': 0, 'required': 1})
        for secret in ('private-', 'a.py', 'python3', 'approval_version', str(self.home)):
            self.assertNotIn(secret, json.dumps(page))
        self.store.update(ident, lambda t: t['checks'][0].update(fingerprint='private-latest'))
        self.assertEqual(self.cards()['items'][0]['tests']['passed'], 1)
        with patch.object(self.api, 'get_service', return_value=service):
            tip = self.client.get('/tasks?session_id=chat-tip')
            root = self.client.get('/tasks?session_id=chat-root')
        self.assertEqual((tip.status_code, root.status_code), (200, 200))
        self.assertNotIn(ident, tip.text)
        self.assertIn(ident, root.text)
        with self.assertRaisesRegex(ValueError, 'SESSION_MISMATCH'):
            self.store.load(ident, 'chat-tip')

    def test_cards_and_review_page_by_update_then_rowid_without_partial_history(self):
        from wisp_test_core import history_evidence
        from test_history_evidence import entry
        service, repo, task = self.propose()
        ident = task['objective_id']
        history_evidence.save(self.store, str(repo), history_evidence.prepare({'entries':[entry(1)]}, {'T07'}), 'test')
        service.set_project_sharing('chat-root', ident, 1, True)
        seed = self.store.load(ident)
        # The earliest insert has the newest update; all others tie across segments.
        expected = [(ident, 'chat-root', 'Verify the new project view')]
        with self.store.connection() as conn:
            for n in range(20, 0, -1):
                key, owner, title = f'card-{n}', 'chat-tip' if n % 2 else 'chat-root', f'Card {n}'
                clone = dict(seed, objective_id=key, session_id=owner, objective=title, updated_at=10)
                if n == 9:
                    clone['repo'] = '/fixture/another-project'
                conn.execute('INSERT INTO tasks VALUES (?,?,?)', (key, owner, json.dumps(clone)))
                expected.insert(1, (key, owner, title))
        first = self.cards()
        self.assertEqual((len(first['items']), first['next_offset']), (20, 20))
        last = self.cards(offset=first['next_offset'])
        self.assertIsNone(last['next_offset'])
        self.assertEqual([(i['objective_id'], i['session_id'], i['title']) for i in first['items'] + last['items']],
                         expected)
        self.assertEqual(self.cards(offset=1, limit=1)['next_offset'], 2)
        self.assertIsNone(self.cards(limit=40)['next_offset'])
        for offset in (0, 6, 12, 18):
            response = self.client.get('/conversation-review', params={'session_id':'chat-tip', 'offset':offset})
            self.assertEqual(response.status_code, 200)
            page = response.json()
            self.assertEqual([c['title'] for c in page['tasks']], [t for _, _, t in expected[offset:offset+6]])
            self.assertEqual(page['more'], offset < 18)
            self.assertEqual(page['next_offset'], offset + 6 if offset < 18 else None)
            self.assertNotIn('history_quotes', page)

    def test_cards_require_current_identity_and_allow_archived_conversations(self):
        _, _, task = self.propose('chat-alone')
        with sqlite3.connect(self.home / 'state.db') as fixture:
            fixture.execute('UPDATE sessions SET archived=1 WHERE id=?', ('chat-alone',))
        self.assertEqual(self.cards('chat-alone')['items'][0]['objective_id'], task['objective_id'])
        self.assertEqual(self.cards(lineage='chat-alone'), {'session_id':'chat-tip', 'items':[], 'next_offset':None})
        for session in ('chat-root', 'cron-job', 'missing'):
            self.assertEqual(self.client.get('/conversation-cards', params={'session_id':session}).status_code, 404)
        for params in ({'offset':-1}, {'limit':0}, {'limit':41}):
            response = self.client.get('/conversation-cards', params={'session_id': 'chat-tip', **params})
            self.assertEqual(response.status_code, 422)
        self.assertEqual(self.client.get('/conversation-review?session_id=chat-tip&offset=-1').status_code, 422)
        with patch.object(self.api, 'get_service', side_effect=sqlite3.OperationalError('private-error')):
            response = self.client.get('/conversation-cards?session_id=chat-tip')
            self.assertEqual(response.status_code, 503)
            self.assertNotIn('private-error', response.text)
        ident = task['objective_id']
        for owner, key in (('chat-root', ident), ('chat-alone', 'wrong-id')):
            self.store.update(ident, lambda t: t.update(session_id=owner, objective_id=key))
            for path in ('/conversation-cards', '/conversation-review'):
                self.assertEqual(self.client.get(path, params={'session_id':'chat-alone'}).status_code, 503)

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
