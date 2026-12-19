import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_core import load_core, CORE


class PluginTests(unittest.TestCase):
    def setUp(self):
        self.Service = load_core()
        self.tmp=tempfile.TemporaryDirectory()
        root=Path(self.tmp.name); self.repo=root/'repo'; self.repo.mkdir()
        (self.repo/'app.py').write_text('x = 1\n')
        self.launched=[]
        self.service=self.Service(root/'state',launch=lambda t:self.launched.append(t['objective_id']))
        self.task=self.service.propose('chat-a',str(self.repo),{'objective':'Fix x','read_paths':['app.py'],'allowed_paths':['app.py'],
            'allowed_commands':[{'id':'test','argv':['python3','-B','app.py']}],'model':'test-model','provider':'hermes-openai-codex'})

    def tearDown(self): self.tmp.cleanup()

    def test_status_gives_the_reader_the_real_result_before_the_raw_task(self):
        import wisp_test_core as core
        ident = self.task['objective_id']
        with patch.object(core, 'get_service', return_value=self.service), \
                patch.object(core, 'current_session', return_value='chat-a'):
            pending = json.loads(core.status({'objective_id': ident}))
            self.assertEqual(list(pending)[0], 'answer_brief')
            self.assertEqual(pending['answer_brief'][0]['result'], '已提出方案，還沒開始修改。')
            self.assertIn('批准開發', pending['answer_brief'][0]['next_step'])
            self.assertEqual(pending['tasks']['objective_id'], ident)
            self.service.store.update(ident, lambda row: row.update(
                status='ACCEPTED', integration={'status':'APPLIED'}))
            applied = json.loads(core.status({'objective_id': ident}))['answer_brief'][0]
            self.assertEqual(applied['result'], '修改已套回本機專案。')
            self.assertIn('另行核對', applied['next_step'])
            self.service.store.update(ident, lambda row: row.update(
                completion={'source_apply_required': False},
                integration={'status': 'APPLIED', 'kind': 'profile_delivery'}))
            document = json.loads(core.status({'objective_id': ident}))['answer_brief'][0]
            self.assertEqual(document['result'], '文件已保存。')
            self.assertNotIn('套回', str(document))
            self.assertEqual(self.launched, [])

    def test_model_tools_exclude_development_approval_and_mail_dispatch(self):
        import wisp_test_core
        class Context:
            tools=[]
            def register_tool(self,**kw): self.tools.append(kw)
            def register_hook(self,*a,**kw): pass
            def register_middleware(self,*a,**kw): pass
            def register_system_prompt_section(self,*a,**kw): pass
        ctx=Context(); wisp_test_core.register(ctx)
        self.assertEqual({t['name'] for t in ctx.tools},{'wisp_propose','wisp_status','wisp_gmail','wisp_agy_handoff','wisp_conversation_brief'})
        self.assertTrue(all('approve' not in t['schema']['parameters'].get('properties',{}) for t in ctx.tools))
        gmail=next(t for t in ctx.tools if t['name']=='wisp_gmail')
        self.assertEqual(set(gmail['schema']['parameters']['properties']['action']['enum']), {'status','search','read','draft','case_status','case_draft'})

    def test_agy_handoff_returns_a_local_markdown_attachment_without_starting_a_task(self):
        import wisp_test_core as core
        folder = Path(self.tmp.name) / 'documents'
        folder.mkdir()
        def cache_document(data, name):
            path = folder / name
            path.write_bytes(data)
            return str(path)
        tools = {}
        ctx = SimpleNamespace(register_tool=lambda **tool: tools.update({tool['name']: tool}),
                              register_hook=lambda *args: None, register_middleware=lambda *args: None,
                              register_system_prompt_section=lambda *args: None)
        core.register(ctx)
        args = {'title':'搜尋結果', 'goal':'保留篩選條件', 'context':'已有清單頁',
                'scope':'只調整清單', 'tasks':[{'task':'重現操作','deliverable':'失敗案例'},
                                          {'task':'修正返回行為','deliverable':'保留篩選的清單'}],
                'acceptance':['返回後仍顯示相同篩選']}
        handler = tools['wisp_agy_handoff']['handler']
        with patch.dict(sys.modules, {'gateway.platforms.base':SimpleNamespace(cache_document_from_bytes=cache_document)}), \
                patch.object(core,'get_service',side_effect=AssertionError('handoff dispatched a task')):
            result = json.loads(handler(args))
            self.assertIn('error', json.loads(handler({**args, 'tasks':[]})))
            self.assertIn('error', json.loads(handler({**args, 'destination':'elsewhere'})))
        path, = folder.iterdir()
        self.assertEqual(path.suffix,'.md')
        self.assertEqual(result['attachment'], 'MEDIA:' + str(path))
        content = path.read_text(encoding='utf-8')
        for value in ('搜尋結果','保留篩選條件','已有清單頁','只調整清單','失敗案例','保留篩選的清單','返回後仍顯示相同篩選'):
            self.assertIn(value,content)
        self.assertLess(content.index('重現操作'), content.index('修正返回行為'))

    def test_direct_agy_tools_redirect_to_the_document_but_discussing_agy_is_allowed(self):
        import wisp_test_core as core
        with patch.object(core.runtime, 'get_gmail_service') as mail, patch.object(core, 'get_service', return_value=self.service):
            mail.return_value.is_mail_session.return_value = False
            for command in ('agy', '/opt/bin/agy --print', '& "C:\\Apps\\agy.exe" -p', 'cd project && agy -p task'):
                reply = core.protect_draft('terminal', args={'command':command}, session_id='chat-a')
                self.assertEqual(reply['action'],'block',command)
                self.assertIn('wisp_agy_handoff',reply['message'])
            self.assertEqual(core.protect_draft('mcp_agy_run',session_id='chat-a')['action'],'block')
            for command in ('git status','echo "agy"','git log -- agy','echo "guide; agy handoff"'):
                self.assertIsNone(core.protect_draft('terminal',args={'command':command},session_id='chat-a'),command)
            self.assertIsNone(core.protect_draft('wisp_agy_handoff',session_id='chat-a'))

    def test_natural_mail_intent_protects_first_and_reopened_turn_before_any_mail_call(self):
        import wisp_test_core as core
        from wisp_test_core.gmail import GmailService
        home = Path(self.tmp.name)/'profile'
        with patch.object(core.runtime,'get_gmail_service',side_effect=lambda:GmailService(home)):
            turn = core.recall(session_id='mail-chat', user_message='幫我讀會議改期這封信，擬一封回覆。')
            self.assertIn('missing_client', turn['context'])
            self.assertTrue(GmailService(home).is_mail_session('mail-chat'))
            for name in ('terminal','read_file','browser','gmail_send','wisp_propose'):
                self.assertEqual(core.protect_draft(name, session_id='mail-chat')['action'],'block', name)
            self.assertIsNone(core.protect_draft('wisp_gmail',session_id='mail-chat'))
            self.assertIn('授權寄出',core.recall(session_id='mail-chat',user_message='現在寄出')['context'])
            self.assertIsNone(core.mail_context('development','實作 Gmail 設定介面的單元測試'))
            self.assertFalse(GmailService(home).is_mail_session('development'))
            self.assertIsNone(core.protect_draft('read_file',session_id='development'))

    def test_http_requires_the_original_mail_session_version_and_explicit_send_route(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from wisp_test_core.gmail import GmailService
        home = Path(self.tmp.name)/'profile'
        spec = importlib.util.spec_from_file_location('wisp_mail_api',CORE/'dashboard/plugin_api.py')
        api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(api)
        replace_mail = patch.object(api.runtime, 'get_gmail_service', side_effect=lambda:GmailService(home))
        replace_mail.start()
        self.addCleanup(replace_mail.stop)
        app = FastAPI()
        app.include_router(api.router)
        client = TestClient(app)
        self.assertEqual(client.get('/gmail/status').json()['state'],'missing_client')
        drafts = client.get('/gmail/drafts',params={'session_id':'other'})
        self.assertEqual(drafts.json(),{'drafts':[]})
        self.assertIn('no-store',drafts.headers['cache-control'])
        url = '/gmail/drafts/' + 'a' * 32
        self.assertEqual(client.get(url,params={'session_id':'other'}).status_code,404)
        self.assertEqual(client.get(url+'/send').status_code,405)
        for payload in ({'session_id':'x','version':True},{'session_id':'x','version':0},
                        {'session_id':'x','version':1,'recipient':'other@example.invalid'}):
            self.assertEqual(client.post(url+'/send',json=payload).status_code,422)
        self.assertEqual(client.post(url+'/send',json={'session_id':'other','version':1}).status_code,404)

    def test_rest_requires_matching_session_and_version_and_rejects_extra_fields(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        spec=importlib.util.spec_from_file_location('wisp_test_api',CORE/'dashboard/plugin_api.py')
        api=importlib.util.module_from_spec(spec); spec.loader.exec_module(api)
        api.get_service=lambda:self.service
        app=FastAPI(); app.include_router(api.router)
        client=TestClient(app)
        payload={'session_id':'chat-b','task_id':self.task['objective_id'],'version':1,'action':'approve'}
        self.assertEqual(client.post('/action',json=payload).status_code,409)
        payload['session_id']='chat-a'; payload['version']=2
        self.assertEqual(client.post('/action',json=payload).status_code,409)
        payload['version']=1; payload['max_requests']=100
        self.assertEqual(client.post('/action',json=payload).status_code,422)
        del payload['max_requests']
        self.assertEqual(client.post('/action',json=payload).status_code,200)
        self.assertEqual(client.post('/action',json=payload).status_code,409)
        self.assertEqual(len(self.launched),1)
        listing = client.get('/tasks', params={'session_id':'chat-b'})
        self.assertEqual(listing.json()['tasks'], [])
        self.assertIn('no-store', listing.headers.get('cache-control', ''))

    def test_rest_apply_preview_confirm_reopen_rollback_and_project_sharing(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        spec=importlib.util.spec_from_file_location('wisp_test_apply_api',CORE/'dashboard/plugin_api.py')
        api=importlib.util.module_from_spec(spec); spec.loader.exec_module(api)
        api.get_service=lambda:self.service
        app=FastAPI(); app.include_router(api.router)
        client=TestClient(app)
        ident=self.task['objective_id']
        payload={'session_id':'chat-a','task_id':ident,'version':1}
        self.service.approve('chat-a',ident,1)
        self.service.tool(ident,1,{'action':'edit','path':'app.py','content':'x = 2\n'})
        self.service.record_check(ident,1,'test',{'exit_code':0})
        self.service.settle(ident,1,native_session='fixture',text='fixture',success=True)
        self.service.accept('chat-a',ident,1)
        preview=client.post('/action',json={**payload,'action':'preview_apply'})
        self.assertEqual(preview.status_code,200,preview.text)
        self.assertTrue(preview.json()['ready'])
        self.assertEqual((self.repo/'app.py').read_text(),'x = 1\n')
        denied=client.post('/action',json={**payload,'action':'apply','preview_token':preview.json()['token'],'actor':'delegated-operator'})
        self.assertEqual(denied.status_code,422)
        applied=client.post('/action',json={**payload,'action':'apply','preview_token':preview.json()['token']})
        self.assertEqual(applied.status_code,200,applied.text)
        self.assertEqual(applied.json()['integration']['status'],'APPLIED')
        self.assertEqual((self.repo/'app.py').read_text(),'x = 2\n')
        self.service=self.Service(self.service.root)
        reopened=client.get(f'/tasks/{ident}',params={'session_id':'chat-a'})
        self.assertEqual(reopened.json()['integration']['id'],applied.json()['integration']['id'])
        rollback=client.post('/action',json={**payload,'action':'rollback','apply_id':applied.json()['integration']['id']})
        self.assertEqual(rollback.json()['integration']['status'],'ROLLED_BACK')
        self.assertEqual((self.repo/'app.py').read_text(),'x = 1\n')
        shared=client.post('/action',json={**payload,'action':'share_project','allow':True})
        self.assertEqual(shared.status_code,200,shared.text)
        self.assertTrue(shared.json()['sharing']['enabled'])

    def test_rest_offline_verification_does_not_accept_client_test_results(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from wisp_test_core.verification import run_verification
        spec=importlib.util.spec_from_file_location('wisp_test_verify_api',CORE/'dashboard/plugin_api.py')
        api=importlib.util.module_from_spec(spec); spec.loader.exec_module(api)
        api.get_service=lambda:self.service
        app=FastAPI(); app.include_router(api.router)
        client=TestClient(app)
        ident=self.task['objective_id']
        payload={'session_id':'chat-a','task_id':ident,'version':1}
        self.service.approve('chat-a',ident,1)
        self.service.settle(ident,1,native_session='fixture',text='stopped',success=False,code='REQUEST_LIMIT')
        self.service.verify_launch=lambda task:None
        denied=client.post('/action',json={**payload,'action':'verify','exit_code':0})
        self.assertEqual(denied.status_code,422)
        preview=client.post('/action',json={**payload,'action':'preview_verify'})
        self.assertEqual(preview.status_code,200,preview.text)
        confirmed=client.post('/action',json={**payload,'action':'verify','preview_token':preview.json()['token']})
        self.assertEqual(confirmed.json()['status'],'VERIFYING')
        run_verification(self.service,ident,1,execute=lambda *a,**kw:{'exit_code':0})
        accepted=client.post('/action',json={**payload,'action':'accept'})
        self.assertEqual(accepted.json()['completion']['execution_outcome'],'operator-verified-candidate')


if __name__=='__main__': unittest.main()
