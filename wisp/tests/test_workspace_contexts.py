"""Workspace roles are human-selected and remain bound to the original card."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_core import load_core

SESSION = 'multi-workspace'
ROUTE = {'provider': 'hermes-openai-codex', 'model': 'fixture-model'}


class WorkspaceContextsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='wisp-contexts-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.primary, self.first, self.second = [self.root / name for name in ('primary', 'manual', 'samples')]
        for directory, content in ((self.primary, 'primary'), (self.first, 'manual needle'),
                                   (self.second, 'sample needle')):
            directory.mkdir()
            (directory / 'guide.md').write_text(content + '\n')
        self.selection = {'primary': str(self.primary), 'references': [str(self.first), str(self.second)]}
        self.service = load_core()(self.root / 'state', launch=lambda task: None)

    def propose(self, *, brief=None, selection=None):
        return self.service.propose(SESSION, self.second,
            {'objective': 'Improve the approved guide', 'allowed_paths': ['guide.md'], **ROUTE, **(brief or {})},
            workspace_selection=self.selection if selection is None else selection)

    def test_roles_freeze_through_edit_revision_apply_and_rollback(self):
        (self.primary / 'check.py').write_text('assert True\n')
        task = self.propose(brief={'read_paths': ['check.py'], 'allowed_commands': [
            {'id': 'test', 'argv': ['python3', '-B', 'check.py']},
        ]})
        ident = task['objective_id']
        version = task['approval_version']
        self.assertEqual(task['repo'], str(self.primary))
        self.assertEqual(task['workspace_selection'], self.selection)
        edited = self.service.edit_draft(SESSION, self.second, ident, version, {'objective': 'Refresh the guide'})
        self.assertEqual(edited['workspace_selection'], self.selection)
        version = edited['approval_version']
        self.service.approve(SESSION, ident, version)
        with self.assertRaisesRegex(ValueError, 'REFERENCE_READ_ONLY'):
            self.service.tool(ident, version, {'action': 'edit', 'path': 'guide.md',
                                               'reference_id': 'reference-1', 'content': 'change original'})
        self.service.tool(ident, version, {'action': 'edit', 'path': 'guide.md', 'content': 'changed\n'})
        self.service.settle(ident, version, native_session='fixture', text='Done', success=True)
        (self.primary / 'note.md').write_text('source note\n')
        with self.assertRaises(ValueError):
            self.service.revise(SESSION, ident, version, 'Update the reference', scope={
                'allowed_paths': [str(self.first / 'guide.md')],
            })
        with self.assertRaisesRegex(ValueError, 'WORKSPACE_SELECTION_IMMUTABLE'):
            self.service.revise(SESSION, ident, version, 'Change workspace', scope={'workspace_selection': self.selection})
        pending = self.service.revise(SESSION, ident, version, 'Update `note.md`.', scope={'allowed_paths': ['note.md']})
        self.assertEqual(pending['status'], 'WAITING_SCOPE_APPROVAL')
        resumed = self.service.decide_scope(SESSION, ident, version, pending['scope_request']['id'], True)
        version = resumed['approval_version']
        self.assertEqual(resumed['workspace_selection'], self.selection)
        self.assertEqual(self.service.tool(ident, version, {
            'action': 'read', 'reference_id': 'reference-2', 'path': 'guide.md',
        })['content'], 'sample needle\n')
        self.service.record_check(ident, version, 'test', {'exit_code': 0})
        self.service.settle(ident, version, native_session='fixture', text='Done', success=True)
        self.service.accept(SESSION, ident, version)
        preview = self.service.preview_apply(SESSION, ident, version)
        self.assertTrue(preview['ready'])
        applied = self.service.apply(SESSION, ident, version, preview['token'])
        self.assertEqual(applied['integration']['status'], 'APPLIED')
        self.assertEqual((self.primary / 'guide.md').read_text(), 'changed\n')
        reverted = self.service.rollback(SESSION, ident, version, applied['integration']['id'])
        self.assertEqual(reverted['integration']['status'], 'ROLLED_BACK')
        self.assertEqual((self.primary / 'guide.md').read_text(), 'primary\n')
        self.assertEqual((self.first / 'guide.md').read_text(), 'manual needle\n')
        self.assertEqual((self.second / 'guide.md').read_text(), 'sample needle\n')

    def test_general_goal_reads_two_references_and_writes_detached_document(self):
        task = self.service.propose_general(SESSION, 'focused_goal', 'Summarize the selected references',
            [{'title': '清單', 'format': 'markdown', 'expected': '摘要'}], **ROUTE,
            workspace_selection={'primary': None, 'references': self.selection['references']})
        ident = task['objective_id']
        self.assertIsNone(task['repo'])
        self.assertEqual(task['workspace_selection']['references'], self.selection['references'])
        self.service.lock_goal(SESSION, ident, 1)
        (self.first / 'nested').mkdir()
        (self.first / 'nested' / 'details.txt').write_text('second-line needle\n')
        (self.first / '.env').write_text('private hidden needle')
        (self.first / 'auth.json').write_text('private credential needle')
        (self.first / 'server.pem').write_text('private key needle')
        (self.first / 'binary.txt').write_bytes(b'\x00private binary needle')
        (self.first / 'oversized.txt').write_bytes(b'x' * (256 * 1024 + 1))
        (self.first / 'aliased.md').symlink_to(self.second / 'guide.md')
        (self.first / 'linked-folder').symlink_to(self.second)
        os.link(self.second / 'guide.md', self.first / 'hardlink.md')
        os.mkfifo(self.first / 'device.txt')

        def invoke(action, *, reference_id='reference-1', **args):
            return self.service.tool(ident, 1, {'action': action, 'reference_id': reference_id, **args})

        self.assertEqual(set((row['path'], row['kind']) for row in invoke('list')['entries']),
                         {('guide.md', 'file'), ('nested', 'directory')})
        self.assertEqual({row['path'] for row in invoke('search', query='needle')['matches']},
                         {'guide.md', 'nested/details.txt'})
        self.assertEqual(invoke('read', path='guide.md')['content'], 'manual needle\n')
        for action in ('edit', 'replace', 'replace_many', 'check', 'publish_image'):
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, 'REFERENCE_READ_ONLY'):
                invoke(action, path='guide.md')
        for invalid in ('../guide.md', '/etc/passwd', '.env', 'auth.json', 'server.pem', 'binary.txt',
                        'oversized.txt', 'aliased.md', 'linked-folder/guide.md', 'hardlink.md', 'device.txt'):
            with self.subTest(path=invalid), self.assertRaises(ValueError):
                invoke('read', path=invalid)
        with self.assertRaisesRegex(ValueError, 'REFERENCE_NOT_ALLOWED'):
            invoke('read', reference_id=str(self.first), path='guide.md')
        self.assertEqual(invoke('list', reference_id='reference-2')['entries'], [])
        self.first.rename(self.root / 'old-manual')
        self.first.mkdir()
        (self.first / 'guide.md').write_text('replacement folder')
        with self.assertRaisesRegex(ValueError, 'REFERENCE_UNAVAILABLE'):
            invoke('read', path='guide.md')

        path = task['spec']['artifacts'][0]['path']
        self.service.tool(ident, 1, {'action': 'edit', 'path': path, 'content': '# Document\n'})
        settled = self.service.settle(ident, 1, native_session='fixture', text='Done', success=True)
        self.assertEqual(settled['status'], 'REVIEW')
        self.assertEqual(self.service.task_workspace(settled).joinpath(path).read_text(), '# Document\n')

    def test_primary_apply_and_rollback_refuse_a_changed_mount_identity(self):
        from wisp_test_core import workspace_context

        directory = self.primary / 'docs'
        directory.mkdir()
        name = 'docs/guide.md'
        path = self.primary / name
        path.write_text('original bytestream\n')
        new_file = 'other/new.md'
        task = self.propose(brief={'allowed_paths': [name, new_file], 'allowed_commands': [
            {'id': 'check', 'argv': ['python3', '-B', '-c', 'pass']},
        ]})
        ident = task['objective_id']
        self.service.approve(SESSION, ident, 1)
        self.service.tool(ident, 1, {'action': 'edit', 'path': name, 'content': 'approved update\n'})
        self.service.tool(ident, 1, {'action': 'edit', 'path': new_file, 'content': 'approved new file\n'})
        self.service.record_check(ident, 1, 'check', {'exit_code': 0})
        self.service.settle(ident, 1, native_session='fixture', text='Done', success=True)
        self.service.accept(SESSION, ident, 1)
        preview = self.service.preview_apply(SESSION, ident, 1)
        actual_mount_id = workspace_context._mount_id
        directory_inode = directory.stat().st_ino
        file_inode = path.stat().st_ino

        def mock_mount_id(fd):
            if os.fstat(fd).st_ino in blocked_inodes:
                return 'separate-mount'
            return actual_mount_id(fd)

        for blocked_inodes in ({directory_inode}, {file_inode}):
            with patch.object(workspace_context, '_mount_id', side_effect=mock_mount_id):
                with self.assertRaisesRegex(ValueError, 'PRIMARY_MOUNT_REJECTED'):
                    self.service.apply(SESSION, ident, 1, preview['token'])
                self.assertEqual(path.read_text(), 'original bytestream\n')
        applied = self.service.apply(SESSION, ident, 1, preview['token'])
        self.assertEqual(applied['integration']['status'], 'APPLIED')
        self.assertEqual(path.read_text(), 'approved update\n')
        self.assertEqual(self.primary.joinpath(new_file).read_text(), 'approved new file\n')
        blocked_inodes = {directory_inode}
        with patch.object(workspace_context, '_mount_id', side_effect=mock_mount_id):
            with self.assertRaisesRegex(ValueError, 'PRIMARY_MOUNT_REJECTED'):
                self.service.rollback(SESSION, ident, 1, applied['integration']['id'])
        self.assertEqual(path.read_text(), 'approved update\n')
        restored = self.service.rollback(SESSION, ident, 1, applied['integration']['id'])
        self.assertEqual(restored['integration']['status'], 'ROLLED_BACK')
        self.assertEqual(path.read_text(), 'original bytestream\n')
        self.assertFalse(self.primary.joinpath(new_file).exists())

    def test_model_and_overlapping_or_system_paths_cannot_assign_authority(self):
        for brief in ({'workspace_selection': self.selection}, {'repo': str(self.second)},
                      {'references': [str(self.second)]}, {'primary': str(self.second)}):
            with self.subTest(brief=brief), self.assertRaisesRegex(ValueError, 'WORKSPACE_SELECTION_IMMUTABLE'):
                self.propose(brief=brief)
        for path in (self.primary, self.root, Path('/etc'), self.root / 'not-present', self.service.root):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.propose(selection={'primary': str(self.primary), 'references': [str(path)]})
        self.assertFalse(self.service.store.list(SESSION))

    def test_command_cannot_target_a_reference(self):
        with self.assertRaisesRegex(ValueError, 'REFERENCE_READ_ONLY'):
            self.propose(brief={'allowed_commands': [
                {'id': 'read-ref', 'argv': ['python3', str(self.first / 'guide.md')]},
            ]})


    @unittest.skipUnless(os.getenv('WISP_OFFLINE_INTEGRATION') == '1', 'explicit offline SDK integration opt-in')
    def test_actual_sdk_reference_reads_and_write_denial(self):
        from test_integration import RUNTIME
        from wisp.smoke import response
        from wisp_test_core.executor import run_task

        task = self.propose()
        ident = task['objective_id']
        self.service.approve(SESSION, ident, 1)
        steps = [
            {'action': 'list', 'reference_id': 'reference-1'},
            {'action': 'search', 'reference_id': 'reference-2', 'query': 'needle'},
            {'action': 'read', 'reference_id': 'reference-1', 'path': 'guide.md'},
            {'action': 'edit', 'reference_id': 'reference-1', 'path': 'guide.md', 'content': 'blocked'},
            {'action': 'edit', 'path': 'guide.md', 'content': 'changed from both references\n'},
            None,
        ]
        calls = []

        def transport(data, timeout):
            calls.append(data['body'])
            return response(len(calls), steps[len(calls) - 1])

        run_task(self.service, ident, 1, RUNTIME, transport)
        settled = self.service.snapshot(SESSION, ident)
        self.assertEqual(settled['status'], 'REVIEW', {key: settled.get(key) for key in ('events', 'summary', 'error')})
        self.assertEqual(len(calls), len(steps))
        first = calls[0]
        schema = next(tool['parameters'] for tool in first['tools'] if tool['name'] == 'wisp_workspace')
        self.assertIn('list', schema['properties']['action']['enum'])
        self.assertIn('reference_id', schema['properties'])
        self.assertIn('reference-1', json.dumps(first))
        all_calls = json.dumps(calls)
        self.assertIn('manual needle', all_calls)
        self.assertIn('sample needle', all_calls)
        self.assertIn('REFERENCE_READ_ONLY', all_calls)
        for root in (self.primary, self.first, self.second):
            self.assertNotIn(str(root), all_calls)
        self.assertIn('+changed from both references', settled['diff'])
        self.assertEqual((self.primary / 'guide.md').read_text(), 'primary\n')
        self.assertEqual((self.first / 'guide.md').read_text(), 'manual needle\n')

    @unittest.skipUnless(os.getenv('WISP_OFFLINE_INTEGRATION') == '1', 'explicit offline SDK integration opt-in')
    def test_actual_sdk_delivers_documents_from_references_without_a_primary(self):
        from test_integration import RUNTIME
        from wisp.smoke import response
        from wisp_test_core.executor import run_task

        task = self.service.propose_general(SESSION, 'focused_goal', 'Summarize the selected notes',
            [{'title': '清單', 'format': 'markdown', 'expected': '摘要'}], **ROUTE,
            workspace_selection={'primary': None, 'references': self.selection['references']})
        ident = task['objective_id']
        artifact = task['spec']['artifacts'][0]['path']
        self.service.lock_goal(SESSION, ident, 1)
        steps = [
            {'action': 'read', 'reference_id': 'reference-1', 'path': 'guide.md'},
            {'action': 'edit', 'path': artifact, 'content': '# Document\n'},
            None,
        ]
        calls = []

        def transport(data, timeout):
            calls.append(data['body'])
            return response(len(calls), steps[len(calls) - 1])

        run_task(self.service, ident, 1, RUNTIME, transport)
        settled = self.service.snapshot(SESSION, ident)
        self.assertEqual(settled['status'], 'REVIEW', settled.get('error'))
        self.assertIsNone(settled['repo'])
        self.assertEqual(len(calls), len(steps))
        schema = next(tool['parameters'] for tool in calls[0]['tools'] if tool['name'] == 'wisp_workspace')
        self.assertNotIn('check', schema['properties']['action']['enum'])
        self.assertIn('manual needle', json.dumps(calls))
        self.assertEqual(Path(settled['candidate_directory']).joinpath(artifact).read_text(), '# Document\n')

    @unittest.skipUnless(os.getenv('WISP_OFFLINE_INTEGRATION') == '1', 'explicit offline SDK integration opt-in')
    def test_bun_process_cannot_use_os_filesystem_or_network_except_its_sandbox(self):
        from test_integration import RUNTIME
        from wisp_test_core.executor import run_task

        task = self.propose()
        ident = task['objective_id']
        self.service.approve(SESSION, ident, 1)
        secret = self.root / '.env'
        secret.write_text('synthetic-env-isolation-canary')
        unselected = self.root / 'unselected'
        unselected.mkdir()
        outside = unselected / 'outside.md'
        outside.write_text('synthetic-unselected-isolation-canary')
        worker = self.root / 'boundary.mjs'
        denied = json.dumps([str(self.primary / 'guide.md'), str(self.first / 'guide.md'),
                             str(self.second / 'guide.md'), str(secret), str(outside), '/etc/passwd'])
        original_namespace = json.dumps(os.readlink('/proc/self/ns/net'))
        worker.write_text(
            "import {readFileSync,writeFileSync,readdirSync,readlinkSync} from 'node:fs';\n"
            "import {createInterface} from 'node:readline';\n"
            "import assert from 'node:assert/strict';\n"
            "for await (const line of createInterface({input:process.stdin})) {\n"
            "try {\n"
            "const {data}=JSON.parse(line);\n"
            "assert.equal(readFileSync(data.directory+'/guide.md','utf8'),'primary\\n');\n"
            "assert.throws(()=>writeFileSync(data.directory+'/guide.md','forbidden'));\n"
            f"for (const name of {denied}) {{\n"
            "  assert.throws(()=>readFileSync(name)); assert.throws(()=>writeFileSync(name,'forbidden'));\n"
            "}\n"
            "assert.ok(readdirSync('/proc').filter(x=>/^\\d+$/.test(x)).length<12);\n"
            "assert.equal(process.env.FAKE_HOST_SECRET,undefined);\n"
            f"assert.notEqual(readlinkSync('/proc/self/ns/net'),{original_namespace});\n"
            "assert.equal(readFileSync('/proc/net/route','utf8').trim().split('\\n').length,1);\n"
            "console.log(JSON.stringify({kind:'settled',data:{success:true,text:'sandbox canaries blocked'}}));\n"
            "process.exit(0);\n"
            "} catch (e) { console.log(JSON.stringify({kind:'settled',data:{success:false,code:'ISOLATION_TEST_FAILED',text:e.message}}));process.exit(1); }\n"
            "}\n")
        with patch.dict(os.environ, {'FAKE_HOST_SECRET': 'synthetic-secret'}):
            run_task(self.service, ident, 1, {**RUNTIME, 'worker': str(worker)},
                     transport=lambda data, timeout: self.fail('unexpected model call'))
        result = self.service.snapshot(SESSION, ident)
        self.assertEqual(result['status'], 'REVIEW', {key: result.get(key) for key in ('events', 'summary', 'error')})
        self.assertEqual(result['summary'], 'sandbox canaries blocked')
        self.assertEqual(result['requests_used'], 0)
        self.assertEqual((self.first / 'guide.md').read_text(), 'manual needle\n')
        self.assertEqual(secret.read_text(), 'synthetic-env-isolation-canary')


if __name__ == '__main__':
    unittest.main()
