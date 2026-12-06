"""Workspace choices are made in the private UI and stay bound to their session and card."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_core import load_core


class WorkspaceBridgeTests(unittest.TestCase):
    def setUp(self):
        cls = load_core()
        import wisp_test_core
        self.core = wisp_test_core
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.projects = self.home / 'projects'
        self.primary = self.projects / 'game'
        self.reference = self.projects / 'manual'
        self.primary.mkdir(parents=True)
        self.reference.mkdir()
        self.svc = cls(self.home / 'private' / 'tasks', launch=lambda task: None)
        for target, name, value in ((Path, 'home', self.home), (self.core, 'get_service', self.svc),
                                    (self.core.runtime,'get_service',self.svc), (self.core,'current_session','desk-a'),
                                    (self.core.runtime,'current_session','desk-a'),
                                    (self.core,'current_development_route',('hermes-openai-codex','gpt-6.2-sol','high'))):
            context=patch.object(target,name,return_value=value)
            context.start()
            self.addCleanup(context.stop)

    def test_neutral_project_lookup_refuses_to_inherit_the_process_directory(self):
        with self.assertRaisesRegex(ValueError,'WORKSPACE_PRIMARY_REQUIRED'):
            self.core.runtime.current_project()

    def test_neutral_conversation_proposes_document_goal_without_model_supplied_roots(self):
        task=json.loads(self.core.propose({'objective':'準備文件','mode':'focused_goal'}))['task']
        self.assertIsNone(task['repo'])
        self.assertEqual(task['workspace_mode'],'general')
        self.assertEqual(task['workspace_selection'],{'primary':None,'references':[]})
        response=json.loads(self.core.propose({'objective':'另一件事','workspace_selection':{'primary':str(self.primary),'references':[]}}))
        self.assertIn('error',response)

    def test_workspace_reselection_does_not_redirect_an_existing_draft(self):
        from wisp_test_core.workspace_picker import WorkspacePicker
        picker=WorkspacePicker(self.svc.store)
        picker.set_selection('desk-a',str(self.primary),[str(self.reference)])
        task=json.loads(self.core.propose({'objective':'工作區草稿','mode':'focused_goal'}))['task']
        self.assertEqual(task['repo'],str(self.primary))
        self.assertEqual(task['workspace_selection']['references'],[{'id':'reference-1','label':'manual'}])
        self.assertNotIn(str(self.reference),json.dumps(task))
        picker.set_selection('desk-a',str(self.reference),[])
        updated=json.loads(self.core.propose({'objective':'原草稿的新名稱','objective_id':task['objective_id'],'version':task['approval_version']}))['task']
        self.assertEqual(updated['repo'],task['repo'])
        self.assertEqual(updated['workspace_selection'],task['workspace_selection'])
        self.assertEqual(self.core.runtime.current_project(),str(self.reference))

    def test_reference_only_goal_prevents_unscoped_native_writes(self):
        from wisp_test_core.workspace_picker import WorkspacePicker
        WorkspacePicker(self.svc.store).set_selection('desk-a',None,[str(self.reference)])
        with patch.object(self.core.runtime,'get_gmail_service') as mail:
            mail.return_value.is_mail_session.return_value=False
            for tool in ('terminal','write_file','delegate_task'):
                self.assertEqual(self.core.protect_draft(tool,session_id='desk-a')['action'],'block',tool)
        task=json.loads(self.core.propose({'objective':'整理參考資料','mode':'focused_goal'}))['task']
        self.assertIsNone(task['repo'])
        self.assertEqual(task['workspace_selection']['references'],[{'id':'reference-1','label':'manual'}])
        self.assertNotIn(str(self.reference),json.dumps(task))

    def test_registered_planning_reads_follow_only_this_sessions_selected_primary(self):
        from wisp_test_core.workspace_picker import WorkspacePicker
        tools = {}
        self.core.register(SimpleNamespace(
            register_tool=lambda **row: tools.update({row['name']: row}),
            register_hook=lambda *args: None, register_middleware=lambda *args: None,
            register_system_prompt_section=lambda *args: None))
        status = tools['wisp_status']
        self.assertIn('primary_inspect', status['schema']['parameters']['properties'])

        def inspect(**args):
            return json.loads(status['handler']({'primary_inspect': args}))

        picker = WorkspacePicker(self.svc.store)
        (self.primary / 'guide.md').write_text('selected project instructions')
        (self.reference / 'guide.md').write_text('different project instructions')
        (self.primary / 'private').mkdir()
        (self.primary / 'private/internal.md').write_text('excluded instructions')
        picker.set_selection('desk-b', str(self.reference), [])
        self.assertEqual(inspect(action='list')['error'], 'WORKSPACE_PRIMARY_REQUIRED')
        picker.set_selection('desk-a', str(self.primary), [str(self.reference)])
        self.assertEqual(inspect(action='list')['entries'], [{'kind': 'file', 'path': 'guide.md'}])
        self.assertEqual(inspect(action='read', path='guide.md')['content'], 'selected project instructions')
        self.assertEqual(inspect(action='search', query='instructions')['matches'], [
            {'path': 'guide.md', 'line': 1, 'text': 'selected project instructions'}])
        for args in ({'action': 'edit'}, {'action': 'read', 'path': 'guide.md', 'reference_id': 'reference-1'},
                     {'action': 'list', 'session_id': 'desk-b'}):
            self.assertIn('error', inspect(**args))
        picker.set_selection('desk-a', str(self.reference), [])
        self.assertEqual(inspect(action='read', path='guide.md')['content'], 'different project instructions')
        picker.set_selection('desk-a', None, [str(self.reference)])
        self.assertEqual(inspect(action='list')['error'], 'WORKSPACE_PRIMARY_REQUIRED')

    def test_selected_primary_requires_scoped_reads_and_neutral_chat_retains_native_reads(self):
        from wisp_test_core.workspace_picker import WorkspacePicker
        picker = WorkspacePicker(self.svc.store)
        with patch.object(self.core.runtime, 'get_gmail_service') as mail:
            mail.return_value.is_mail_session.return_value = False
            for refs in ([], [str(self.reference)]):
                picker.set_selection('desk-a', str(self.primary), refs)
                for tool in ('read_file', 'search_files'):
                    guard = self.core.protect_draft(tool, session_id='desk-a')
                    self.assertEqual((guard or {}).get('action'), 'block', tool)
                self.assertIsNone(self.core.protect_draft('wisp_status', session_id='desk-a'))
            picker.set_selection('desk-a', None, [])
            for tool in ('read_file', 'search_files'):
                self.assertIsNone(self.core.protect_draft(tool, session_id='desk-a'))

    def test_conversation_project_discovery_reads_the_selected_project(self):
        from wisp_test_core.workspace_picker import WorkspacePicker
        (self.primary / 'src').mkdir()
        (self.primary / 'src/tax_service.mjs').write_text('export function taxRounding() { return 0; }')
        (self.primary / 'private').mkdir()
        (self.primary / 'private/internal.mjs').write_text('taxRounding')
        WorkspacePicker(self.svc.store).set_selection('desk-a', str(self.primary), [str(self.reference)])
        result = json.loads(self.core.status({'project_query': 'tax rounding'}))
        self.assertEqual(result['source_paths'], ['src/tax_service.mjs'])
        listing = json.loads(self.core.status({'project_files': True}))
        self.assertEqual(listing['entries'], ['src/'])
