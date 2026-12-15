"""Portable preferences are owned by their profile, and are live request context."""
import asyncio
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_core import CORE, load_core

SAFE_FORMAT = '交付清單附檢核方塊，使用繁體中文'
PROJECT_DECISION = '這個專案保留原有的 CLI 入口'


def fixture_payload(text=SAFE_FORMAT, **extra):
    return {'session_id': 'fixture-chat', 'category': 'format', 'scope': 'personal',
            'content': text, **extra}


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.service = load_core()(self.root / 'profile-a')
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.task = self.service.propose('fixture-chat', self.repo, {
            'objective': '討論交付樣貌', 'mode': 'focused_goal',
            'model': 'fixture-model', 'provider': 'hermes-openai-api'})

    def test_versioned_mutations_survive_restart_and_never_cross_profile(self):
        from wisp_test_core import memories

        row = memories.create(self.service.store, fixture_payload())
        output = subprocess.check_output([sys.executable, '-B', '-c', '''
from test_core import load_core
import json, sys
service = load_core()(sys.argv[1])
from wisp_test_core import memories
print(json.dumps(memories.list_all(service.store)))
''', str(self.service.root)], cwd=Path(__file__).parent)
        self.assertEqual(json.loads(output), [row])
        self.assertEqual(memories.list_all(load_core()(self.root / 'profile-b').store), [])
        self.assertEqual(row['source_session_id'], 'fixture-chat')
        self.assertIsNone(row['source_task_id'])
        self.assertTrue(row['enabled'])
        updated = memories.update(self.service.store, {'id': row['id'], 'version': 1,
                                  'content': '重點放在開頭', 'enabled': False})
        self.assertEqual(updated['created_at'], row['created_at'])
        self.assertGreaterEqual(updated['updated_at'], row['updated_at'])
        self.assertEqual(updated['version'], 2)
        self.assertEqual(memories.for_project(self.service.store), [])
        self.assertEqual(memories.list_all(self.service.store)[0]['content'], '重點放在開頭')
        with self.assertRaisesRegex(ValueError, 'MEMORY_VERSION_CONFLICT'):
            memories.delete(self.service.store, {'id': row['id'], 'version': 1})
        memories.delete(self.service.store, {'id': row['id'], 'version': 2})
        self.assertEqual(memories.list_all(self.service.store), [])

    def test_project_scope_comes_from_owned_task(self):
        from wisp_test_core import memories

        memories.create(self.service.store, fixture_payload())
        data = fixture_payload(PROJECT_DECISION, scope='project', category='decision',
                               task_id=self.task['objective_id'])
        with self.assertRaisesRegex(ValueError, 'MEMORY_SOURCE_UNAVAILABLE'):
            memories.create(self.service.store, {**data, 'session_id':'another-chat'})
        saved = memories.create(self.service.store, data)
        self.assertEqual(saved['project'], str(self.repo))
        self.assertEqual(saved['source_task_id'], self.task['objective_id'])
        relevant = lambda project: [item['content'] for item in memories.for_project(self.service.store, project)]
        self.assertEqual(relevant(str(self.repo)), [PROJECT_DECISION, SAFE_FORMAT])
        self.assertEqual(relevant(str(self.root)), [SAFE_FORMAT])
        self.assertEqual(relevant(None), [SAFE_FORMAT])

    def test_sensitive_shapes_never_write_or_echo(self):
        from wisp_test_core import memories

        original = memories.create(self.service.store, fixture_payload())
        fixtures = [
            'API key: ' + 'example-' * 3,
            '密碼＝' + 'synthetic value',
            '我的密碼是' + '純合成測試',
            'the password is ' + 'fixture-only',
            'Bearer ' + 'test_' * 5,
            *[prefix + 'FiXtUrE0' * 5 for prefix in (
                'dp.ct.', 'dp.pt.', 'dp.st.', 'dp.st.dev_team-1.', 'dp.sa.',
                'dp.said.', 'dp.scim.', 'dp.audit.', 'npm_', 'glpat-', 'dckr_pat_',
            )],
            '本機值' + 'dp.st.dev_team-1.' + 'FiXtUrE0' * 5,
            'sk-' + 'test' * 6,
            'eyJ' + 'd' * 12 + '.eyJ' + 'e' * 12 + '.' + 'f' * 12,
            '0000' + ' ' + '0000' + ' ' + '0000' + ' ' + '0000',
            'Ｚ' + '２' + '０' * 8,
        ]
        for text in fixtures:
            with self.subTest(shape=fixtures.index(text)):
                for command, data in (
                    (memories.create, fixture_payload(text)),
                    (memories.update, {'id': original['id'], 'version': 1, 'content': text}),
                ):
                    with self.assertRaisesRegex(ValueError, '^MEMORY_SENSITIVE_CONTENT$') as error:
                        command(self.service.store, data)
                    self.assertFalse(text in str(error.exception))
        saved = memories.list_all(self.service.store)
        self.assertEqual(len(saved), 1)
        self.assertTrue(saved[0] == original)

    def test_hook_reloads_preferences_for_new_chat_and_after_delete_without_replay(self):
        import wisp_test_core as core
        from wisp_test_core import memories, memory_context

        hooks, middleware = {}, {}
        ctx = SimpleNamespace(register_tool=lambda **_: None, register_system_prompt_section=lambda *_: None,
            register_hook=lambda name, hook: hooks.setdefault(name, []).append(hook),
            register_middleware=lambda name, callback: middleware.setdefault(name, callback))
        core.register(ctx)
        self.assertIn(memory_context.start_turn, hooks['pre_llm_call'])
        request = {'input': [{'role': 'user', 'content': [{'type':'input_text', 'text':'幫我規劃交付'}]}],
                   'instructions': '任何工具須由人類批准', 'tools': [{'name': 'wisp_propose'}],
                   'store': False}
        turns = [{'session_id': 'different-chat', 'turn_id': 'turn-one', 'platform': 'desktop'},
                 {'session_id': 'another-new-chat', 'turn_id': 'turn-two', 'platform': 'desktop'}]
        row = memories.create(self.service.store, fixture_payload())
        fake_home = SimpleNamespace(get_hermes_home=lambda: self.root / 'selected')
        with patch.dict(sys.modules, {'hermes_constants': fake_home}), \
             patch.object(core.runtime, 'get_service', return_value=self.service), \
             patch.object(core.runtime, 'current_workspace', return_value={'primary':str(self.repo), 'references':[]}):
            for turn in turns:
                self.assertIsNone(memory_context.start_turn(
                    **turn, user_message='Wisp Goal 草稿（尚未開工）\n幫我規劃交付', is_first_turn=True))
                result = middleware['llm_request'](request=request, **turn)['request']
                self.assertIn(SAFE_FORMAT, json.dumps(result, ensure_ascii=False))
                self.assertEqual(result['instructions'], request['instructions'])
                self.assertEqual(result['tools'], request['tools'])
                self.assertNotIn(SAFE_FORMAT, json.dumps(request, ensure_ascii=False))
            self.assertIsNone(middleware['llm_request'](request=request, **{**turns[0],
                'turn_id': 'turn-one:plugin-side-question'}))
            memories.delete(self.service.store, {'id': row['id'], 'version': 1})
            self.assertIsNone(middleware['llm_request'](request=request, **turns[0]))

    def test_project_memories_apply_to_repo_planning_but_not_daily_drafts_or_external_chat(self):
        from wisp_test_core import memories, memory_context
        import wisp_test_core as core

        memories.create(self.service.store, fixture_payload())
        memories.create(self.service.store, fixture_payload(PROJECT_DECISION, scope='project',
                        category='decision', task_id=self.task['objective_id']))
        request = {'input': [{'role': 'user', 'content': '規劃'}]}
        fake_home = SimpleNamespace(get_hermes_home=lambda: self.root / 'selected')
        selected = str(self.repo)
        with patch.dict(sys.modules, {'hermes_constants': fake_home}), \
             patch.object(core.runtime, 'get_service', return_value=self.service), \
             patch.object(core.runtime, 'current_workspace', side_effect=lambda _: {'primary':selected, 'references':[]}):
            def context(turn, message, platform='desktop'):
                scope = {'session_id': 'new-chat', 'turn_id': turn, 'platform': platform}
                memory_context.start_turn(**scope, user_message=message)
                result = memory_context.planning_request(request, **scope)
                return json.dumps(result, ensure_ascii=False)

            self.assertNotIn(SAFE_FORMAT, context('ordinary-chat', '規劃開發'))
            self.assertIn(PROJECT_DECISION, context('repo-turn', 'Wisp Goal 草稿（尚未開工）\n規劃開發'))
            daily = context('daily-turn', 'Wisp 日常 Goal 草稿（尚未開工）\n規劃維修')
            self.assertIn(SAFE_FORMAT, daily)
            self.assertNotIn(PROJECT_DECISION, daily)
            self.assertNotIn(SAFE_FORMAT, context('bot-turn', '規劃', platform='slack'))
            selected = None
            self.assertNotIn(PROJECT_DECISION, context('no-local-workspace', 'Wisp Goal 草稿（尚未開工）\n規劃'))

        card = memory_context.for_card(self.service.store, {**self.task, 'workspace_mode':'general', 'repo':None})
        self.assertEqual([row['content'] for row in card['user_preferences']], [SAFE_FORMAT])
        self.assertNotIn('user_preferences', self.service.store.load(self.task['objective_id']))

    def test_approved_worker_uses_live_formatting_without_saving_it_to_native_history(self):
        from wisp_test_core import memories
        from wisp_test_core.memory_context import worker_request

        row = memories.create(self.service.store, fixture_payload())
        memories.create(self.service.store, fixture_payload(PROJECT_DECISION, category='decision'))
        request = {'url': 'https://wisp.invalid/v1/responses', 'body': {
            'input': [{'role': 'user', 'content': [{'type':'input_text', 'text':'approved brief'}]}],
            'tools': [{'name': 'workspace'}],
        }}
        wire = worker_request(self.service.store, self.task, request)
        self.assertIn(SAFE_FORMAT, json.dumps(wire, ensure_ascii=False))
        self.assertNotIn(PROJECT_DECISION, json.dumps(wire, ensure_ascii=False))
        self.assertNotIn(SAFE_FORMAT, json.dumps(request, ensure_ascii=False))
        self.assertEqual(wire['body']['tools'], request['body']['tools'])
        memories.delete(self.service.store, {'id': row['id'], 'version': 1})
        self.assertEqual(worker_request(self.service.store, self.task, request), request)

    def test_running_worker_reloads_preferences_after_deletion_between_provider_requests(self):
        from wisp_test_core import memories
        from wisp_test_core.executor import run_task

        service = type(self.service)(self.root / 'worker-profile', launch=lambda task: None)
        (self.repo / 'notes.md').write_text('fixture', encoding='utf-8')
        task = service.propose('worker-chat', self.repo, {
            'objective': 'Prepare user-facing notes', 'allowed_paths': ['notes.md'],
            'provider': 'hermes-openai-api', 'model': 'fixture-model',
        })
        row = memories.create(service.store, fixture_payload())
        worker = self.root / 'worker.py'
        worker.write_text("""
import json, sys
entry = json.loads(sys.stdin.readline())
assert 'preferences' not in entry['data'] and 'user_preferences' not in entry['data']
for n in range(2):
    print(json.dumps({'kind':'model', 'id': str(n), 'data': {'body': {
        'input':[{'role':'user','content':'approved goal'}],
        'tools':[{'name':'workspace'}]}}}), flush=True)
    assert 'result' in json.loads(sys.stdin.readline())
print(json.dumps({'kind':'settled','data':{'success':True,'text':'fixture'}}), flush=True)
""", encoding='utf-8')
        seen = []

        def transport(wire, timeout):
            seen.append(wire['body'])
            if len(seen) == 1:
                memories.delete(service.store, {'id':row['id'], 'version':1})
            return {'status':200, 'body':'fixture'}

        service.approve('worker-chat', task['objective_id'], 1)
        with patch('wisp_test_core.executor.require_support'), patch('wisp_test_core.executor.worker_invocation',
                return_value=([sys.executable, str(worker)], {})):
            run_task(service, task['objective_id'], 1,
                     {'bun':sys.executable, 'worker':str(worker), 'sdk':''}, transport=transport)
        self.assertEqual(len(seen), 2)
        self.assertIn(SAFE_FORMAT, seen[0]['input'][0]['content'])
        self.assertEqual(seen[1]['input'][0]['content'], 'approved goal')
        self.assertEqual(seen[0]['tools'], seen[1]['tools'])
        result = service.store.load(task['objective_id'])
        self.assertEqual([request['status'] for request in result['requests']], ['completed', 'completed'])
        self.assertNotIn(SAFE_FORMAT, json.dumps(result, ensure_ascii=False))

    def test_private_rest_does_not_echo_invalid_body(self):
        from fastapi import FastAPI
        import httpx

        spec = importlib.util.spec_from_file_location('wisp_memory_test_api', CORE / 'dashboard/plugin_api.py')
        api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(api)
        app = FastAPI()
        app.include_router(api.router)
        async def exercise(client):
            response = await client.post('/memories', json=fixture_payload())
            self.assertEqual(response.status_code, 201)
            row = response.json()
            observed = await client.get('/memories')
            self.assertEqual(observed.json()['memories'], [row])
            self.assertIn('no-store', observed.headers['Cache-Control'])
            synthetic = 'dp.st.dev.' + 'FiXtUrE0' * 5
            for payload in (fixture_payload(synthetic), fixture_payload(content={'unknown': synthetic})):
                error = await client.post('/memories', json=payload)
                self.assertEqual(error.status_code, 422)
                self.assertFalse(synthetic in error.text)
            response = await client.patch('/memories', json={'id': row['id'], 'version': 1, 'enabled': False})
            self.assertEqual(response.json()['enabled'], False)
            response = await client.request('DELETE', '/memories', json={'id': row['id'], 'version': 2})
            self.assertEqual(response.status_code, 200)
            self.assertEqual((await client.get('/memories')).json()['memories'], [])

        async def run():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url='http://fixture') as client:
                await exercise(client)

        with patch.object(api, 'get_service', return_value=self.service):
            asyncio.run(run())
