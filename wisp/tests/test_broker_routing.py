"""Exercise the Wisp route and ledger without reaching a provider."""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock, patch

from test_core import load_core

load_core()

from wisp_test_core import broker_codex, broker_integration as integration, broker_payload, case_advice, model_ledger
from wisp_test_core.broker_payload import classify, task_for
from wisp_test_core import quota_sdk_bridge as sdk_bridge
from wisp_test_core.broker_routing import Config, LOCAL_ROUTE, Router, config_path
from wisp_test_core.store import Store


class FakeBroker:
    def __init__(self):
        self.calls = []
        self.answer = {'status':'completed', 'attempted':True, 'target':'edge-fixture',
                       'model':'fixture/text', 'usage':{'input_tokens':7, 'output_tokens':2, 'total_tokens':9},
                       'result':{'text':'測試完成'}}

    def __call__(self, operation, task):
        self.calls.append((operation, task))
        return self.answer.copy()


class BrokerRoutingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.profile = Path(temp.name)
        self.store = Store(self.profile / 'plugin-data' / 'wisp-core')
        self.broker = FakeBroker()
        self.router = Router(self.store, 'fixture-scope', self.broker)

    def test_text_request_uses_catalog_wire_feature_and_keeps_ledger_capability(self):
        reply = self.router.local('session','turn','request',task_for({'input':'合成文字'}))
        operation, packet = self.broker.calls[0]
        self.assertEqual(operation,'run')
        self.assertEqual(packet['capability'],'text_generation')
        self.assertEqual(packet['requirements']['features'],['text'])
        self.assertEqual(reply['feature'],'text_generation')

    def test_lightweight_case_classification_excludes_system_history_and_tools(self):
        message = '請把這個活動分類成報修、採購或其他。'
        self.assertTrue(classify(message))
        task = task_for({'instructions':'PRIVATE_HISTORY','input':[{'role':'user','content':message}],
                         'tools':[{'type':'function', 'name':'discard-me', 'parameters':{}}]},
                        light_message=message)
        self.assertEqual(task['requirements']['features'], ['case_classify'])
        self.assertEqual(task['execution_policy'], 'local_only')
        self.assertEqual(task['provider'], 'selfhost')
        self.assertNotIn('PRIVATE_HISTORY', str(task))
        self.assertNotIn('discard-me', str(task))

    def test_local_unknown_is_durable_and_same_operation_is_never_submitted_again(self):
        task = task_for({'input':[{'role':'user','content':'This is synthetic.'}]})
        self.broker.answer = {'status':'unknown','attempted':True,'code':'wait_timeout'}
        first = self.router.local('session','turn','request',task)
        self.assertEqual(first['status'],'unknown')
        reopened = Router(self.store, 'fixture-scope', self.broker)
        second = reopened.local('session','turn','request',task)
        self.assertEqual(second['key'],first['key'])
        self.assertEqual([action for action,_ in self.broker.calls], ['run'])
        self.broker.answer = FakeBroker().answer
        evidence = reopened.reconcile('session',first['key'])
        self.assertEqual(evidence['status'],'completed')
        self.assertEqual([action for action,_ in self.broker.calls], ['run','read'])
        self.assertEqual(self.broker.calls[1][1]['request_key'], first['key'])

    def test_atomic_claim_allows_only_one_submit_across_concurrent_routes(self):
        task = task_for({'input':'synthetic request'})
        with ThreadPoolExecutor(max_workers=4) as pool:
            receipts = list(pool.map(lambda _:self.router.local('session','turn','request',task), range(4)))
        self.assertEqual(len({row['key'] for row in receipts}), 1)
        self.assertEqual([operation for operation,_ in self.broker.calls], ['run'])

    def test_changing_project_scope_leaves_unknown_operation_locked(self):
        task = task_for({'input':'synthetic request'})
        self.broker.answer = {'status':'unknown'}
        receipt = self.router.local('session','turn','request',task)
        other = Router(self.store,'another-scope',self.broker)
        with self.assertRaisesRegex(ValueError,'BROKER_SCOPE_CHANGED'):
            other.reconcile('session',receipt['key'])
        with self.assertRaisesRegex(ValueError,'BROKER_SCOPE_CHANGED'):
            other.local('session','turn','request',task)
        self.assertEqual(len(self.broker.calls),1)

    def test_original_session_owns_lookup_and_public_receipts(self):
        receipt = self.router.local('owner','turn','request',task_for({'input':'synthetic'}))
        self.assertEqual(Router.receipts(self.store,'another-session'),[])
        with self.assertRaisesRegex(ValueError,'BROKER_OPERATION_NOT_FOUND'):
            self.router.reconcile('another-session',receipt['key'])
        self.assertEqual(Router.receipts(self.store,'owner')[0]['key'],receipt['key'])

    def test_read_failure_cannot_release_unknown_attempt(self):
        self.broker.answer = {'status':'unknown','attempted':True,'code':'transport_unknown'}
        receipt = self.router.local('session','turn','request',task_for({'input':'synthetic'}))
        self.broker.answer = {'status':'not_dispatched','attempted':False,'code':'sdk_misconfigured'}
        evidence = self.router.reconcile('session',receipt['key'])
        self.assertEqual((evidence['status'],evidence['attempted'],evidence['code']),
                         ('unknown',True,'transport_unknown'))
        self.assertEqual(model_ledger.summary(self.store,'session')['current_session']['local_requests'],1)

    def test_turn_budget_counts_subscription_refusal_before_local(self):
        router = Router(self.store,'fixture-scope',self.broker,budget=1)
        receipt, claimed = router.reserve('session','turn','request',model_ledger.SUBSCRIPTION,'text_generation')
        self.assertTrue(claimed)
        router.finish('session',receipt['key'],{'status':'failed','code':'codex_overloaded'})
        with self.assertRaisesRegex(ValueError,'BROKER_TURN_BUDGET_EXHAUSTED'):
            router.local('session','turn','request',task_for({'input':'fixture'}))
        self.assertEqual(self.broker.calls,[])
        router.local('session','new-turn','request',task_for({'input':'fixture'}))

    def test_offered_route_without_dispatch_does_not_count_as_model_call(self):
        self.broker.answer = {'status':'not_dispatched','attempted':False,'code':'broker_no_local_route'}
        self.router.local('session','turn','request',task_for({'input':'fixture'}))
        count = model_ledger.summary(self.store,'session')['current_session']
        self.assertEqual((count['requests'],count['local_requests'],count['subscription_requests']), (0,0,0))

    def test_local_usage_is_not_subscription_and_missing_usage_stays_unknown(self):
        self.router.local('session','turn','request',task_for({'input':'fixture'}))
        self.broker.answer.pop('usage')
        self.router.local('session','turn','another-request',task_for({'input':'fixture'}))
        count = model_ledger.summary(self.store,'session')['current_session']
        self.assertEqual((count['local_requests'],count['subscription_requests'],count['requests_with_total_tokens']),(2,0,1))
        self.assertEqual(count['tokens'],{'input_tokens':7,'output_tokens':2,'total_tokens':9})

    def test_receipts_store_no_prompt_tool_result_or_reply_content(self):
        self.broker.answer['result']['text'] = 'CONFIDENTIAL_REPLY_FIXTURE'
        self.router.local('session','turn','request',task_for({'input':'CONFIDENTIAL_PROMPT_FIXTURE'}))
        db = self.store.db.read_bytes()
        self.assertNotIn(b'CONFIDENTIAL_REPLY_FIXTURE',db)
        self.assertNotIn(b'CONFIDENTIAL_PROMPT_FIXTURE',db)


def tools_request():
    return {'input':'Use the approved fixture tool.', 'tools':[
        {'type':'function','name':'lookup_fixture','description':'Fetch a test value.',
         'parameters':{'type':'object','properties':{'id':{'type':'string'}},'required':['id']}}],
            'tool_choice':'required'}


def image_item(data=None):
    encoded = base64.b64encode(data or b'\x89PNG\r\n\x1a\nfixture').decode()
    return {'type':'input_image','image_url':'data:image/png;base64,'+encoded}


class PayloadTests(unittest.TestCase):
    def test_unrequested_or_overlong_classification_uses_regular_path(self):
        self.assertTrue(classify('Classify these three fixture items.'))
        self.assertFalse(classify('不要分類，先解讀所有工程紀錄。'))
        self.assertFalse(classify('分類'+'長'*400))

    def test_long_text_and_relevant_system_prompt_remain_ordered(self):
        content = '整理解讀' * 1000
        task = task_for({'instructions':'Use these private rules.',
                         'input':[{'role':'developer','content':'Work offline.'},{'role':'user','content':content}]})
        self.assertEqual(task['requirements']['features'],['text'])
        self.assertEqual([(row['role'],row['content']) for row in task['input']['messages']],[
            ('system','Use these private rules.'),('system','Work offline.'),('user',content)])
        self.assertNotIn('model',task)

    def test_preferred_cloud_model_and_tokens_are_not_forwarded_as_local_identity(self):
        task = task_for({'model':'gpt-6.2-sol','input':'fixture','max_output_tokens':9000})
        self.assertNotIn('model',task)
        self.assertEqual(task['max_output_tokens'],1024)
        self.assertEqual(task['provider'],'selfhost')

    def test_private_provider_cache_and_reasoning_are_not_broker_inputs(self):
        task = task_for({'extra_headers':{'authorization':'PRIVATE_TOKEN'},
                         'input':[{'type':'reasoning','encrypted_content':'PRIVATE_OPAQUE'},
                                  {'role':'user','content':'safe fixture'}]})
        self.assertNotIn('PRIVATE_',str(task))

    def test_provider_owned_continuation_is_rejected_before_submit(self):
        with self.assertRaisesRegex(ValueError,'BROKER_PROVIDER_CONTINUATION_UNSUPPORTED'):
            task_for({'input':'fixture','previous_response_id':'resp_a'})

    def test_inline_image_selects_vision_and_preserves_exact_bytes(self):
        encoded = image_item()
        task = task_for({'input':[{'role':'user','content':[{'type':'input_text','text':'color?'},encoded]}]})
        self.assertEqual(task['capability'],'vision')
        self.assertEqual(task['requirements']['features'],['vision'])
        self.assertEqual(task['input']['messages'][0]['content'][1],{
            'type':'image','mime_type':'image/png','data': encoded['image_url'].split(',',1)[1]})

    def test_remote_image_urls_are_rejected_without_fetching(self):
        with self.assertRaisesRegex(ValueError,'BROKER_INLINE_IMAGE_REQUIRED'):
            task_for({'input':[{'role':'user','content':[{'type':'input_image','image_url':'https://example.test/private'}]}]})

    def test_oversized_inline_image_is_rejected(self):
        too_big = b'\x89PNG\r\n\x1a\n'+b'0'*(1024*1024)
        with self.assertRaisesRegex(ValueError,'BROKER_IMAGE_LIMIT'):
            task_for({'input':[{'role':'user','content':[image_item(too_big)]}]})

    def test_multiple_inline_images_exceed_candidate_media_contract(self):
        with self.assertRaisesRegex(ValueError,'BROKER_IMAGE_LIMIT'):
            task_for({'input':[{'role':'user','content':[image_item(),image_item()]}]})

    def test_text_budget_is_counted_as_utf8_bytes(self):
        with self.assertRaisesRegex(ValueError,'BROKER_CONTENT_LIMIT'):
            task_for({'input':'圖' * 34000})

    def test_unsupported_document_does_not_disappear_from_history(self):
        with self.assertRaisesRegex(ValueError,'BROKER_CONTENT_UNSUPPORTED'):
            task_for({'input':[{'role':'user','content':[{'type':'input_file','file_id':'doc_1'}]}]})

    def test_tool_definitions_and_choice_land_in_family_options(self):
        task = task_for(tools_request())
        self.assertEqual(task['requirements']['features'],['text','function_calling'])
        self.assertEqual(task['options']['tool_choice'],'required')
        schema = task['options']['tools'][0]
        self.assertEqual(schema['type'],'function')
        self.assertEqual(schema['function']['name'],'lookup_fixture')
        self.assertEqual(schema['function']['parameters']['required'],['id'])

    def test_named_tool_choice_translates_to_a_single_required_function(self):
        request = tools_request()
        request['tools'].append({'type':'function','name':'another_fixture','parameters':{'type':'object'}})
        request['tool_choice'] = {'type':'function','name':'lookup_fixture'}
        options = task_for(request)['options']
        self.assertEqual(options['tool_choice'],'required')
        self.assertEqual([tool['function']['name'] for tool in options['tools']],['lookup_fixture'])

    def test_disallowed_tool_choice_does_not_return_a_tool_for_execution(self):
        task = task_for({**tools_request(),'tool_choice':'none'})
        call = {'id':'call_fixture','type':'function','function':{'name':'lookup_fixture','arguments':'{}'}}
        with self.assertRaisesRegex(ValueError,'BROKER_TOOL_RESULT_REFUSED'):
            broker_payload.model_output({'text':'','tool_calls':[call]},task)

    def test_responses_tool_round_keeps_same_ids_and_tool_results(self):
        request = tools_request()
        request['input'] = [
            {'role':'user','content':'What is the status?'},
            {'type':'function_call','call_id':'call_demo','name':'lookup_fixture','arguments':'{"id":"x"}'},
            {'type':'function_call_output','call_id':'call_demo','output':'ready'},
            {'type':'function_call','call_id':'call_again','name':'lookup_fixture','arguments':'{"id":"y"}'},
            {'type':'function_call_output','call_id':'call_again','output':'finished'},
        ]
        messages = task_for(request)['input']['messages']
        self.assertEqual([row['role'] for row in messages],['user','assistant','tool','assistant','tool'])
        self.assertEqual(messages[1]['tool_calls'][0]['id'],messages[2]['tool_call_id'])
        self.assertEqual(messages[3]['tool_calls'][0]['id'],messages[4]['tool_call_id'])
        self.assertEqual(messages[4]['content'],'finished')

    def test_chat_tool_round_keeps_chat_completion_conversation_shape(self):
        call = {'id':'call_z','type':'function','function':{'name':'lookup_fixture','arguments':'{}'}}
        request = {key:value for key,value in tools_request().items() if key != 'input'}
        request['messages'] = [{'role':'user','content':'fixture'},
                               {'role':'assistant','content':None,'tool_calls':[call]},
                               {'role':'tool','tool_call_id':'call_z','content':'found'}]
        rows = task_for(request)['input']['messages']
        self.assertEqual(rows[1]['tool_calls'],[call])
        self.assertEqual(rows[2],{'role':'tool','content':'found','tool_call_id':'call_z'})

    def test_tool_call_arguments_must_be_json_object(self):
        task = task_for(tools_request())
        with self.assertRaisesRegex(ValueError,'BROKER_TOOL_CALL_INVALID'):
            broker_payload.model_output({'tool_calls':[{'id':'call_z','function':{
                'name':'lookup_fixture','arguments':'["not","an","object"]'}}]},task)

    def test_unoffered_tool_cannot_reach_hermes_tool_execution(self):
        task = task_for({'input':'fixture'})
        with self.assertRaisesRegex(ValueError,'BROKER_TOOL_RESULT_REFUSED'):
            broker_payload.model_output({'tool_calls':[{'id':'call_z','function':{
                'name':'send_mail','arguments':'{}'}}]},task)

    def test_empty_result_has_no_synthetic_successful_answer(self):
        with self.assertRaisesRegex(ValueError,'BROKER_EMPTY_RESULT'):
            broker_payload.model_output({'text':' '},task_for({'input':'fixture'}))

    def test_caller_stream_flag_does_not_change_encrypted_job_protocol(self):
        task = task_for({**tools_request(),'stream':True,'stream_options':{'include_usage':True}})
        self.assertNotIn('stream',task)
        self.assertNotIn('stream',task['options'])

    def test_case_facts_never_include_communication_or_identity(self):
        task = broker_payload.case_task({'lifecycle_state':'WAITING_EXTERNAL','next_action':'WAIT_FOR_REPLY',
                    'recipient':'PRIVATE_ADDR','subject':'PRIVATE_SUBJECT','latest_inbound':{'body':'PRIVATE_MAIL'}})
        self.assertEqual(task['requirements']['features'],['case_state'])
        self.assertNotIn('PRIVATE_',json.dumps(task))
        self.assertEqual(json.loads(task['input']['messages'][1]['content']),{
            'state':'WAITING_EXTERNAL','next_action':'WAIT_FOR_REPLY','reply_detected':True,'check_failed':False})


class SdkError(RuntimeError):
    def __init__(self, code, **facts):
        self.detail = {'error':code,**facts}


class FixtureProjectClient:
    def __init__(self):
        self.calls = []
        self.plan = {'execution_policy':'local_only','execution_location':'local','selected_target_id':'planned'}
        self.public = {'request_key':'fixture-key','state':'completed','result_available':True,
                       'execution_policy':'local_only','execution_location':'local',
                       'target_id':'actual-edge','model':'edge/synthetic'}
        self.answer = {'state':'completed','result':{'text':'fixture answer'},
                       'usage':{'input_tokens':2,'output_tokens':1,'total_tokens':3}}
        self.error = None

    def explain(self, task):
        self.calls.append(('explain',task))
        return self.plan

    def run(self, task, *, wait_timeout):
        self.calls.append(('run',task['request_key'],wait_timeout))
        if self.error:
            raise self.error
        return self.answer

    def status(self, key):
        self.calls.append(('status',key))
        return self.public

    def result(self, key):
        self.calls.append(('result',key))
        return self.answer


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.client = FixtureProjectClient()
        self.task = {**task_for({'input':'fixture'}),'request_key':'fixture-key'}

    def run_job(self):
        return sdk_bridge.run_operation(self.client,'run',self.task,42,SdkError)

    def test_bridge_records_actual_target_instead_of_explain_prediction(self):
        receipt = self.run_job()
        self.assertEqual(receipt['status'],'completed')
        self.assertEqual((receipt['target'],receipt['model']),('actual-edge','edge/synthetic'))
        self.assertEqual(receipt['usage']['total_tokens'],3)
        self.assertEqual([call[0] for call in self.client.calls],['explain','run','status'])

    def test_no_local_candidate_is_a_dry_result_without_counted_dispatch(self):
        self.client.plan['selected_target_id'] = None
        receipt = self.run_job()
        self.assertEqual((receipt['status'],receipt['attempted']),('not_dispatched',False))
        self.assertEqual([call[0] for call in self.client.calls],['explain'])

    def test_nonlocal_execution_policy_cannot_be_sent_by_bridge(self):
        self.task['execution_policy'] = 'cloud_only'
        self.assertEqual(self.run_job()['code'],'broker_policy_refused')
        self.assertEqual(self.client.calls,[])

    def test_local_transport_wait_timeout_is_never_replayed(self):
        self.client.error = SdkError('wait_timeout',state='running')
        receipt = self.run_job()
        self.assertEqual((receipt['status'],receipt['attempted']),('unknown',True))
        self.assertEqual([row[0] for row in self.client.calls],['explain','run'])

    def test_bridge_recovery_uses_original_key_and_never_submits(self):
        result = sdk_bridge.run_operation(self.client,'read',{'request_key':'fixture-key'},42,SdkError)
        self.assertEqual(result['status'],'completed')
        self.assertEqual(self.client.calls,[('status','fixture-key'),('result','fixture-key')])

    def test_provider_evidence_returning_different_key_cannot_appear_verified(self):
        self.client.public['request_key'] = 'another-key'
        receipt = self.run_job()
        self.assertEqual(receipt['status'],'unknown')
        self.assertNotIn('result',receipt)

    def test_terminal_negative_result_stays_failed_and_has_no_output(self):
        self.client.error = SdkError('job_failed',state='failed',error_code='worker_refused')
        receipt = self.run_job()
        self.assertEqual((receipt['status'],receipt['code']),('failed','worker_refused'))
        self.assertNotIn('result',receipt)

    def test_sdk_token_must_be_in_owner_private_file_and_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            token_path = Path(directory) / 'credential'
            token_path.write_text('synthetic-token-not-for-network')
            token_path.chmod(0o644)
            with self.assertRaisesRegex(ValueError,'BROKER_PRIVATE_CREDENTIAL_REQUIRED'):
                sdk_bridge._credential(token_path)
            token_path.chmod(0o600)
            self.assertEqual(sdk_bridge._credential(token_path),'synthetic-token-not-for-network')


def active_config(profile, **changes):
    trust = profile / 'trusted-profile.json'
    trust.write_text('{}')
    values = {'sdk_python':sys.executable,'base_url':'https://fixture.invalid/quota/api/v1',
              'token_file':str(profile/'project.token'),'trust_profile':str(trust),
              'trust_state':str(profile/'trust.sqlite')}
    values.update(changes)
    path = config_path(profile)
    path.write_text(json.dumps(values))
    path.chmod(0o600)
    return Config.read(profile)


def sse(*events):
    return ''.join('data: '+json.dumps(event,ensure_ascii=False)+'\r\n\r\n' for event in events)


def fixture_codex_body(*, usage=None, output=None, status='completed'):
    return sse({'type':'response.'+status,'response':{'status':status,'id':'resp_fixture',
              'output':output if output is not None else [{'type':'message','role':'assistant','status':'completed',
                'content':[{'type':'output_text','text':'訂閱正常回應'}]}],
              'usage':usage}})


class CodexTests(unittest.TestCase):
    def test_credentialed_codex_sse_requires_completion_and_keeps_reported_usage(self):
        transport = Mock(return_value={'status':200,'body':fixture_codex_body(
            usage={'input_tokens':5,'output_tokens':3,'total_tokens':8})})
        result = broker_codex.attempt({'input':'test','extra_headers':{'authorization':'fixture-secret'}},
                                     'gpt-6.2-sol',transport=transport)
        self.assertEqual(result['status'],'completed')
        self.assertEqual(result['usage']['total_tokens'],8)
        self.assertEqual(result['upstream_id'],'resp_fixture')
        transport.assert_called_once()
        payload = transport.call_args.args[0]['body']
        self.assertNotIn('extra_headers',payload)

    def test_sse_with_partial_text_preserves_content_and_receipt_identity_without_retry(self):
        body = sse({'type':'response.created','response':{'id':'resp_lost'}},
                   {'type':'response.output_text.delta','delta':'部分內容'})
        result = broker_codex.parse_sse(body,'fixture-model')
        self.assertEqual((result['status'],result['partial'],result['upstream_id']),
                         ('unknown','部分內容','resp_lost'))
        self.assertNotIn('fallback',result)

    def test_sse_terminal_incomplete_can_report_use_without_completion(self):
        result = broker_codex.parse_sse(fixture_codex_body(status='incomplete',
                                      usage={'input_tokens':8,'total_tokens':8}),'fixture-model')
        self.assertEqual(result['status'],'unknown')
        self.assertEqual(result['usage']['total_tokens'],8)

    def test_two_conflicting_sse_terminals_do_not_look_completed(self):
        text = fixture_codex_body() + sse({'type':'error','code':'fixture_inconsistent_terminal'})
        self.assertEqual(broker_codex.parse_sse(text,'fixture-model')['status'],'unknown')

    def test_plain_503_is_unknown_even_if_retry_after_is_advertised(self):
        transport = Mock(return_value={'status':503,'retryable':False,'headers':{'retry-after':'2'}})
        outcome = broker_codex.attempt({'input':'fixture'},'fixture',transport=transport)
        self.assertEqual(outcome['status'],'unknown')
        self.assertFalse(outcome.get('fallback'))
        transport.assert_called_once()

    def test_provider_overload_admits_one_fallback_without_second_codex_call(self):
        transport = Mock(return_value={'status':503,'retryable':True})
        outcome = broker_codex.attempt({'input':'fixture'},'fixture',transport=transport)
        self.assertEqual(outcome['code'],'codex_overloaded')
        self.assertTrue(outcome['fallback'])
        transport.assert_called_once()


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.profile = Path(temp.name)
        self.store = Store(self.profile/'plugin-data'/'wisp-core')
        self.broker = FakeBroker()
        self.config = active_config(self.profile,cloud_sessions=['approved-chat'],local_tools=['lookup_fixture'])
        self.enterContext(patch.object(Config,'call',side_effect=self.broker))
        self.codex = self.enterContext(patch.object(broker_codex,'attempt'))
        self.codex.return_value = broker_codex.parse_sse(fixture_codex_body(),'gpt-6.2-sol')

    def execute(self, request=None, **settings):
        defaults = {'session_id':'approved-chat','turn_id':'turn-a','api_request_id':'request-1',
                    'api_mode':'codex_responses','provider':'openai-codex',
                    'base_url':'https://chatgpt.com/backend-api/codex','model':'gpt-6.2-sol','store':self.store}
        defaults.update(settings)
        return integration.execute_turn(self.profile,request or {'input':'What is the fixture status?'},**defaults)

    def test_disabled_profile_keeps_unchanged_hermes_entry_point(self):
        config_path(self.profile).unlink()
        request = {'input':'example'}
        original = Mock(return_value=object())
        with patch.object(integration,'_profile',return_value=self.profile):
            actual = integration.execution(request,original,session_id='demo',turn_id='turn',platform='desktop')
        self.assertIs(actual,original.return_value)
        original.assert_called_once_with(request)
        self.assertEqual(self.broker.calls,[])

    def test_only_explicitly_approved_conversation_can_use_codex(self):
        response = self.execute(session_id='private-chat')
        self.assertEqual(response.output_text,'測試完成')
        self.codex.assert_not_called()
        self.assertEqual(self.broker.calls[0][1]['provider'],'selfhost')
        receipt = Router.receipts(self.store,'private-chat')[0]
        self.assertEqual(receipt['source'],LOCAL_ROUTE)

    def test_approved_short_response_uses_codex_and_does_not_dispatch_local(self):
        response = self.execute()
        self.assertEqual(response.output[0].content[0].text,'訂閱正常回應')
        self.codex.assert_called_once()
        self.assertEqual(self.broker.calls,[])
        count = model_ledger.summary(self.store,'approved-chat')['current_session']
        self.assertEqual((count['subscription_requests'],count['local_requests']),(1,0))

    def test_heavy_turn_and_tool_turn_stay_local_in_approved_chat(self):
        revised = {'input':'整理由 30 個項目組成的合成紀錄。'}
        self.assertEqual(self.execute(revised,plan=(None,True)).output_text,'測試完成')
        self.broker.answer['result'] = {'tool_calls':[{'id':'call_fixture','type':'function',
                                      'function':{'name':'lookup_fixture','arguments':'{}'}}]}
        self.assertEqual(self.execute(tools_request(),api_request_id='tool-round').output[0].name,'lookup_fixture')
        self.codex.assert_not_called()
        self.assertEqual(self.broker.calls[0][1]['requirements']['features'],['text'])
        self.assertIn('function_calling',self.broker.calls[1][1]['requirements']['features'])

    def test_wisp_preferences_exclude_the_turn_from_subscription(self):
        self.execute(middleware_trace=[{'source':'wisp-core','reason':'user-preferences'}])
        self.codex.assert_not_called()
        self.assertEqual(len(self.broker.calls),1)

    def test_native_case_contact_is_not_sent_to_codex_even_when_session_is_listed(self):
        from wisp_test_core.case_lifecycle import CaseStore
        self.store.create({'objective_id':'fixture-case','session_id':'approved-chat','status':'APPLIED'})
        CaseStore(self.store).start('fixture-case','approved-chat','repair@example.invalid','PRIVATE_SUBJECT','PRIVATE_BODY')
        self.execute()
        self.codex.assert_not_called()
        self.assertEqual(len(self.broker.calls),1)

    def test_overload_fallback_counts_distinct_subscription_and_local_attempts(self):
        self.codex.return_value = {'status':'failed','code':'codex_overloaded','fallback':True}
        response = self.execute()
        self.assertEqual(response.output_text,'測試完成')
        self.codex.assert_called_once()
        self.assertEqual([method for method,_ in self.broker.calls],['run'])
        count = model_ledger.summary(self.store,'approved-chat')['current_session']
        self.assertEqual((count['subscription_requests'],count['local_requests'],count['requests']), (1,1,2))
        self.assertEqual(count['tokens']['total_tokens'],9)

    def test_undispatched_cloud_attempt_falls_back_without_subscription_charge(self):
        self.codex.return_value = {'status':'not_dispatched','code':'codex_not_dispatched',
                                   'attempted':False,'fallback':True}
        self.assertEqual(self.execute().output_text,'測試完成')
        count = model_ledger.summary(self.store,'approved-chat')['current_session']
        self.assertEqual((count['subscription_requests'],count['local_requests']),(0,1))

    def test_unknown_codex_outcome_is_neither_sent_local_nor_retried(self):
        self.codex.return_value = {'status':'unknown','code':'codex_outcome_unknown'}
        first = self.execute()
        second = self.execute()
        self.assertEqual(first.id,second.id)
        self.assertIn('結果待確認',first.output_text)
        self.assertEqual(self.broker.calls,[])
        self.codex.assert_called_once()

    def test_partial_codex_output_is_preserved_and_never_sent_to_local(self):
        self.codex.return_value = broker_codex.parse_sse(
            sse({'type':'response.output_text.delta','delta':'原段落'}),'fixture')
        response = self.execute()
        self.assertIn('原段落',response.output_text)
        self.assertIn('結果待確認',response.output_text)
        self.assertEqual(self.broker.calls,[])

    def test_recent_slow_completed_request_only_affects_subsequent_operations(self):
        now = [1000]
        router = Router(self.store,self.config.scope,self.broker,clock=lambda:now[0])
        old, new = router.reserve('approved-chat','prior-turn','prior-request',model_ledger.SUBSCRIPTION,'text_generation')
        self.assertTrue(new)
        now[0] += 20
        router.finish('approved-chat',old['key'],{'status':'completed'})
        with patch.object(integration,'_router',return_value=(self.config,router)):
            self.assertEqual(self.execute(turn_id='next-turn').output_text,'測試完成')
        self.codex.assert_not_called()

    def test_malformed_opt_in_profile_ends_the_turn_without_cloud_dispatch(self):
        config_path(self.profile).write_text('not json')
        self.assertIn('路由設定',self.execute().output_text)
        self.codex.assert_not_called()
        self.assertEqual(self.broker.calls,[])

    def test_missing_classification_hook_does_not_bypass_active_profile(self):
        downstream = Mock()
        with patch.object(integration,'_profile',return_value=self.profile):
            context = {'session_id':'approved-chat','turn_id':'unregistered-fixture-turn','platform':'desktop',
                       'api_request_id':'request-17','api_mode':'codex_responses','provider':'openai-codex',
                       'base_url':'https://chatgpt.com/backend-api/codex','model':'gpt-6.2-sol'}
            with patch.object(integration.runtime,'get_service',return_value=SimpleNamespace(store=self.store)):
                self.assertEqual(integration.execution({'input':'fixture'},downstream,**context).output_text,'測試完成')
        self.codex.assert_not_called()
        downstream.assert_not_called()

    def test_registered_classification_hook_and_middleware_use_only_the_user_candidate(self):
        import wisp_test_core as plugin
        attached = SimpleNamespace(
            register_tool=Mock(),register_system_prompt_section=Mock(),register_hook=Mock(),register_middleware=Mock())
        plugin.register(attached)
        hooks = attached.register_hook.call_args_list
        begin = next(call.args[1] for call in hooks if call.args[0]=='pre_api_request')
        start = next(call.args[1] for call in hooks if call.args[0]=='pre_llm_call'
                     and call.args[1].__module__.endswith('broker_integration'))
        execute = next(call.args[1] for call in attached.register_middleware.call_args_list
                       if call.args[0]=='llm_execution')
        context = {'session_id':'approved-chat','turn_id':'hook-fixture-turn','platform':'desktop',
                   'api_request_id':'request-30','api_mode':'codex_responses','provider':'openai-codex',
                   'base_url':'https://chatgpt.com/backend-api/codex','model':'gpt-6.2-sol'}
        original = Mock()
        ask = '請把以下狀況分類成報修或採購。'
        with (patch.object(integration,'_profile',return_value=self.profile),
              patch.object(integration.runtime,'get_service',return_value=SimpleNamespace(store=self.store))):
            start(**context,user_message=ask)
            begin(**context)
            self.assertEqual(execute({'input':ask,'instructions':'hidden-history'},original,**context).output_text,'測試完成')
            integration.end_turn(**context)
        sent = self.broker.calls[0][1]
        self.assertEqual(sent['requirements']['features'],['case_classify'])
        self.assertNotIn('hidden-history',str(sent))
        original.assert_not_called()
        self.assertEqual(model_ledger.summary(self.store,'approved-chat')['current_session']['requests'],1)

    def test_maintenance_advice_is_durable_once_per_state_and_does_not_modify_case(self):
        cases,case = self.draft_case()
        previous = case.copy()
        self.broker.answer['result'] = {'text':'1'}
        first = integration.observe_case(self.profile,self.store,case,'maintenance')
        second = integration.observe_case(self.profile,self.store,case,'maintenance')
        self.assertEqual(first['key'],second['key'])
        self.assertEqual(self.broker.calls[0][1]['requirements']['features'],['case_state'])
        self.assertEqual(len(self.broker.calls),1)
        self.assertEqual(case,previous)
        actual = cases.for_session(case['session_id'])
        self.assertEqual(actual.pop('model_advice')['request_key'],first['key'])
        self.assertEqual(actual,previous)
        self.assertNotIn('repair@example.invalid',str(self.broker.calls[0][1]))

    def test_reconfiguration_does_not_bypass_unknown_cloud_operation(self):
        self.codex.return_value = {'status':'unknown','code':'codex_outcome_unknown'}
        original = self.execute()
        active_config(self.profile,cloud_sessions=[])
        reloaded = self.execute()
        self.assertEqual(reloaded.id,original.id)
        self.codex.assert_called_once()
        self.assertEqual(self.broker.calls,[])

    def test_local_unknown_stays_owned_if_session_later_allows_codex(self):
        active_config(self.profile,cloud_sessions=[])
        self.broker.answer = {'status':'unknown','code':'wait_timeout'}
        original = self.execute()
        active_config(self.profile,cloud_sessions=['approved-chat'])
        replay = self.execute()
        self.assertEqual(replay.id,original.id)
        self.codex.assert_not_called()
        self.assertEqual([method for method,_ in self.broker.calls],['run'])

    def test_native_case_status_question_stays_authoritative_and_dispatches_facts(self):
        import wisp_test_core as plugin
        from wisp_test_core.case_lifecycle import CaseStore
        from wisp_test_core.gmail import GmailService
        service = SimpleNamespace(store=self.store)
        self.store.create({'objective_id':'fixture-case','session_id':'approved-chat','status':'APPLIED'})
        cases = CaseStore(self.store)
        draft = cases.start('fixture-case','approved-chat','repair@example.invalid','PRIVATE_SUBJECT',
                            'PRIVATE_BODY')['draft']
        cases.claim_send('fixture-case','approved-chat',draft['id'],1)
        cases.finish_send('fixture-case','approved-chat',draft['id'],1,account='owner@example.invalid',
                          thread_id='private-thread',message_id='private-message')
        self.broker.answer['result'] = {'text':'1'}
        scheduled = []

        submit = integration.schedule_case_observation

        def schedule(*args):
            future = submit(*args)
            scheduled.append(future)
            return future

        with (patch.object(plugin,'get_service',return_value=service),
              patch.object(plugin.runtime,'get_gmail_service',return_value=GmailService(self.profile)),
              patch.object(plugin.broker_integration,'schedule_case_observation',side_effect=schedule) as capture):
            response = plugin.recall(session_id='approved-chat',platform='desktop',
                                     turn_id='shell-fixture-case-turn',user_message='現在呢？')
            self.assertEqual(response['action'],'block')
            self.assertIn('等待對方回覆',response['message'])
            self.assertNotIn('測試完成',response['message'])
            self.assertTrue(capture.called)
        self.assertEqual(len(scheduled),1)
        scheduled[0].result(timeout=5)
        task = self.broker.calls[0][1]
        self.assertEqual(task['requirements']['features'],['case_state'])
        self.assertNotIn('PRIVATE_',str(task))
        self.assertNotIn('private-thread',str(task))
        readback = CaseStore.read_session(self.store.db,'approved-chat')
        self.assertEqual(readback['lifecycle_state'],'WAITING_EXTERNAL')
        self.assertEqual(readback['model_advice']['code'],'wait_scheduled_check')
        self.assertEqual(readback['model_advice']['case_version'],readback['version'])
        from wisp_test_core.case_context import describe
        self.assertIn('本機模型建議',describe(readback))

    def test_real_hermes_execution_chain_normalizes_tools_and_a_second_model_round(self):
        from agent.transports.codex import ResponsesApiTransport
        from hermes_cli.middleware import run_llm_execution_middleware
        from hermes_cli import plugins

        class Manager:
            _middleware = {'llm_execution':[integration.execution]}

            def _report_hook_failure(self, *_args, **_kwargs):
                raise AssertionError('Hermes must not fall through to cloud.')

        next_call = Mock(side_effect=AssertionError('native provider must not run'))
        context = {'session_id':'approved-chat','turn_id':'real-hermes-fixture-turn','platform':'desktop',
                   'api_mode':'codex_responses','provider':'openai-codex',
                   'base_url':'https://chatgpt.com/backend-api/codex','model':'gpt-6.2-sol'}
        self.broker.answer['result'] = {'tool_calls':[{'id':'call_fixture','type':'function',
                                'function':{'name':'lookup_fixture','arguments':'{"id":"fixture"}'}}]}
        normalized = ResponsesApiTransport()
        with (patch.object(plugins,'_delivery_manager',return_value=Manager()),
              patch.object(integration,'_profile',return_value=self.profile),
              patch.object(integration.runtime,'get_service',return_value=SimpleNamespace(store=self.store))):
            first = run_llm_execution_middleware(tools_request(),next_call,**context,api_request_id='api-1')
            action = normalized.normalize_response(first).tool_calls[0]
            self.assertEqual((action.name,action.id),('lookup_fixture','call_fixture'))
            request = tools_request()
            request['tool_choice'] = 'auto'
            request['input'] = [{'role':'user','content':'look up fixture'},
                {'type':'function_call','call_id':action.id,'name':action.name,'arguments':action.arguments},
                {'type':'function_call_output','call_id':action.id,'output':'result from approved fixture tool'}]
            self.broker.answer['result'] = {'text':'確認完成'}
            second = run_llm_execution_middleware(request,next_call,**context,api_request_id='api-2',api_call_count=2)
            self.assertEqual(normalized.normalize_response(second).content,'確認完成')
        self.assertEqual(self.broker.calls[-1][1]['input']['messages'][-1],
                         {'role':'tool','content':'result from approved fixture tool','tool_call_id':'call_fixture'})
        self.assertEqual(model_ledger.summary(self.store,'approved-chat')['current_session']['local_requests'],2)
        next_call.assert_not_called()

    def draft_case(self, task='draft-fixture', session='private-case-chat'):
        from wisp_test_core.case_lifecycle import CaseStore
        self.store.create({'objective_id':task,'session_id':session,'status':'APPLIED'})
        cases = CaseStore(self.store)
        case = cases.start(task,session,'repair@example.invalid','CASE_PRIVATE','BODY_PRIVATE')
        return cases,case

    def test_new_draft_version_hides_stale_model_advice(self):
        cases,case = self.draft_case()
        self.broker.answer['result'] = {'text':'2'}
        old = integration.observe_case(self.profile,self.store,case,'maintenance')
        self.assertEqual(cases.get(case['task_id'],case['session_id'])['model_advice']['code'],'review_draft')
        draft = case['draft']
        current = cases.edit_draft(case['task_id'],case['session_id'],draft['id'],1,'Modified fixture')
        self.assertNotIn('model_advice',cases.for_session(case['session_id']))
        self.assertNotEqual(current['version'],case['version'])
        self.assertFalse(cases.save_model_advice(case['task_id'],case['session_id'],case['version'],
                                                case_advice.facts(case),'review_draft',old))

    def test_other_case_cannot_attach_another_sessions_result(self):
        first,one = self.draft_case()
        second,two = self.draft_case(task='other-fixture',session='another-case-chat')
        self.broker.answer['result'] = {'text':'1'}
        receipt = integration.observe_case(self.profile,self.store,one,'maintenance')
        self.assertEqual(first.for_session(one['session_id'])['model_advice']['code'],'review_recipient')
        self.assertFalse(second.save_model_advice(two['task_id'],two['session_id'],two['version'],
                                                 case_advice.facts(two),'review_recipient',receipt))
        self.assertNotIn('model_advice',second.for_session(two['session_id']))

    def test_changed_check_facts_hide_advice_even_when_case_version_is_unchanged(self):
        cases,case = self.draft_case()
        task,session,draft = case['task_id'],case['session_id'],case['draft']
        cases.claim_send(task,session,draft['id'],1)
        waiting = cases.finish_send(task,session,draft['id'],1,account='owner@example.invalid',
                                    thread_id='thread-fixture',message_id='sent-fixture')
        self.broker.answer['result'] = {'text':'1'}
        integration.observe_case(self.profile,self.store,waiting,'maintenance')
        self.assertEqual(cases.for_session(session)['model_advice']['code'],'wait_scheduled_check')
        claim = cases.claim_check(task,session,force=True)
        updated = cases.finish_check(task,session,claim,error='GMAIL_REQUEST_FAILED')
        self.assertEqual(updated['version'],waiting['version'])
        self.assertNotIn('model_advice',cases.for_session(session))
        integration.observe_case(self.profile,self.store,updated,'maintenance')
        self.assertEqual(cases.for_session(session)['model_advice']['code'],'check_local_gmail')

    def test_model_cannot_override_state_or_add_fields_via_advice(self):
        cases,case = self.draft_case()
        self.broker.answer['result'] = {'text':'1','next_action':'SEND_NOW','state':'SENT'}
        result = integration.observe_case(self.profile,self.store,case,'maintenance')
        self.assertEqual(result['status'],'completed')
        current = cases.for_session(case['session_id'])
        self.assertNotIn('model_advice',current)
        self.assertEqual((current['lifecycle_state'],current['next_action']),
                         ('ACTION_REQUIRED_USER','CONFIRM_DRAFT'))

    def test_case_advice_reuses_one_operation_across_status_turns_and_maintenance(self):
        cases,case = self.draft_case()
        self.broker.answer['result'] = {'text':'1'}
        first = integration.observe_case(self.profile,self.store,case,'status-question','turn-a')
        later = integration.observe_case(self.profile,self.store,case,'status-question','turn-b')
        maintenance = integration.observe_case(self.profile,self.store,case,'maintenance')
        current = cases.for_session(case['session_id'])
        self.assertEqual(first['key'],later['key'])
        self.assertEqual(first['key'],maintenance['key'])
        self.assertEqual(current['model_advice']['request_key'],first['key'])
        self.assertEqual([method for method,_ in self.broker.calls],['run'])

    def test_case_advice_unknown_reconciles_the_original_operation_and_can_publish(self):
        cases,case = self.draft_case()
        self.broker.answer = {'status':'unknown','attempted':True,'code':'wait_timeout'}
        first = integration.observe_case(self.profile,self.store,case,'status-question','turn-a')
        self.assertNotIn('model_advice',cases.for_session(case['session_id']))
        self.broker.answer = {**FakeBroker().answer,'result':{'text':'2'}}
        second = integration.observe_case(self.profile,self.store,case,'maintenance')
        self.assertEqual(second['key'],first['key'])
        self.assertEqual([method for method,_ in self.broker.calls],['run','read'])
        self.assertEqual(self.broker.calls[-1][1],{'request_key':first['key']})
        self.assertEqual(cases.for_session(case['session_id'])['model_advice']['code'],'review_draft')
        self.assertEqual(model_ledger.summary(self.store,case['session_id'])['current_session']['local_requests'],1)

    def test_legacy_maintenance_unknown_is_recovered_using_its_original_key(self):
        cases,case = self.draft_case()
        session = case['session_id']
        legacy = f"case:{case['task_id']}:{case['version']}:maintenance:False"
        router = Router(self.store,self.config.scope,self.broker)
        self.broker.answer = {'status':'unknown','code':'wait_timeout'}
        prior = router.local(session,legacy,legacy,broker_payload.case_task(case))
        self.broker.answer = {**FakeBroker().answer,'result':{'text':'1'}}
        settled = integration.observe_case(self.profile,self.store,case)
        self.assertEqual(settled['key'],prior['key'])
        self.assertEqual(cases.for_session(session)['model_advice']['code'],'review_recipient')
        self.assertEqual([method for method,_ in self.broker.calls],['run','read'])

    def test_legacy_status_receipt_without_fact_binding_is_read_only(self):
        cases,case = self.draft_case()
        session = case['session_id']
        router = Router(self.store,self.config.scope,self.broker)
        route_id = f"case:{case['task_id']}:{case['version']}:status-question:False"
        self.broker.answer = {'status':'unknown','code':'wait_timeout'}
        prior = router.local(session,'prior-turn',route_id,broker_payload.case_task(case))
        self.broker.answer = {**FakeBroker().answer,'result':{'text':'1'}}
        settled = integration.observe_case(self.profile,self.store,case)
        self.assertEqual(settled['key'],prior['key'])
        self.assertNotIn('result',settled)
        self.assertNotIn('model_advice',cases.for_session(session))
        self.assertEqual([method for method,_ in self.broker.calls],['run','read'])

    def test_new_case_facts_can_run_once_while_old_unknown_remains_held(self):
        cases,case = self.draft_case()
        task,session,draft = case['task_id'],case['session_id'],case['draft']
        cases.claim_send(task,session,draft['id'],1)
        waiting = cases.finish_send(task,session,draft['id'],1,account='owner@example.invalid',
                                    thread_id='thread-fixture',message_id='sent-fixture')
        self.broker.answer = {'status':'unknown','code':'wait_timeout'}
        prior = integration.observe_case(self.profile,self.store,waiting)
        claim = cases.claim_check(task,session,force=True)
        latest = cases.finish_check(task,session,claim,error='GMAIL_REQUEST_FAILED')
        self.assertEqual(latest['version'],waiting['version'])
        self.broker.answer = {**FakeBroker().answer,'result':{'text':'1'}}
        current = integration.observe_case(self.profile,self.store,latest)
        self.assertNotEqual(current['key'],prior['key'])
        self.assertEqual(cases.for_session(session)['model_advice']['code'],'check_local_gmail')
        receipts = Router.receipts(self.store,session)
        self.assertEqual({row['key']:row['status'] for row in receipts},
                         {prior['key']:'unknown',current['key']:'completed'})
        self.assertEqual([method for method,_ in self.broker.calls],['run','run'])
