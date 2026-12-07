"""Route normal Wisp conversation execution while retaining Hermes tool approvals."""

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
from threading import BoundedSemaphore, Lock

from . import broker_codex, broker_payload, broker_routing, case_advice, model_ledger, runtime
from .provider import CODEX_BASE_URL


_SURFACES = {'desktop','webapp','tui','cli'}
_PLANS = OrderedDict()
_PLAN_LOCK = Lock()
_TOOL_ASK = re.compile(r'\b(use|call|run) (?:the )?(?:tool|function)\b|(?:執行|呼叫|使用)(?:這個|這項)?工具', re.I)
_CASE_WORKERS = ThreadPoolExecutor(max_workers=2,thread_name_prefix='wisp-case-route')
_CASE_PENDING = BoundedSemaphore(4)
_MESSAGES = {
    'config':'Wisp 的本機模型路由設定目前無法使用。請核對此 profile 的 Broker 設定。',
    'pending':'這次模型請求結果待確認。請查詢原操作收據。',
    'unavailable':'目前沒有可用的本機模型路由，請查看原操作收據。',
    'refused':'這次模型請求未完成。請查看原操作收據。',
    'scope':'這次請求超出目前本機模型可處理的格式或大小。',
    'budget':'這回合的模型嘗試已達上限。請查看使用量與原操作收據。',
}


def _profile():
    from hermes_constants import get_hermes_home
    return get_hermes_home()


def _key(profile, session_id, turn_id):
    return (str(profile),session_id,turn_id)


def start_turn(session_id='', turn_id='', platform='', parent_session_id='', user_message=None, **_ignored):
    if platform not in _SURFACES or parent_session_id or not session_id or not turn_id:
        return
    profile = _profile()
    if not broker_routing.opted_in(profile):
        return
    light = user_message if broker_payload.classify(user_message) else None
    # The raw input is retained in memory only for the short classifier ask.
    heavy = (not isinstance(user_message,str) or len(user_message.encode('utf-8','replace')) > 1500
             or bool(_TOOL_ASK.search(user_message)))
    with _PLAN_LOCK:
        _PLANS[_key(profile,session_id,turn_id)] = (light,heavy)
        if len(_PLANS) > 256:
            _PLANS.popitem(last=False)


def end_turn(session_id='', turn_id='', **_ignored):
    if not session_id:
        return
    profile = str(_profile())
    with _PLAN_LOCK:
        for key in list(_PLANS):
            if key[0] == profile and key[1] == session_id and (not turn_id or key[2] == turn_id):
                del _PLANS[key]


def _plan(session_id, turn_id, platform):
    if platform not in _SURFACES or not session_id or not turn_id:
        return None
    with _PLAN_LOCK:
        return _PLANS.get(_key(_profile(),session_id,turn_id))


def _managed(session_id, turn_id, platform):
    return bool(platform in _SURFACES and session_id and turn_id and broker_routing.opted_in(_profile()))


def begin_request(**kwargs):
    context = (kwargs.get('session_id'),kwargs.get('turn_id'),kwargs.get('platform'))
    if _plan(*context) is None and not _managed(*context):
        model_ledger.begin_chat_request(**kwargs)


def _router(profile, store=None):
    config = broker_routing.Config.read(profile)
    if store is None:
        store = runtime.get_service().store
    return config, broker_routing.Router(store,config.scope,config.call,budget=config.max_attempts)


def _has_tool_round(task):
    return any(row['role'] == 'tool' or 'tool_calls' in row for row in task['input']['messages'])


def _private_session(profile, session, trace):
    # Cases, Gmail and injected private preference context always stay local.
    if any(isinstance(row,dict) and row.get('reason') == 'user-preferences' for row in (trace or [])):
        return True
    from .case_lifecycle import CaseStore
    db = profile / broker_routing.ROUTE_ROOT / 'tasks.sqlite3'
    if CaseStore.read_session(db,session):
        return True
    from .gmail import GmailService
    return GmailService(profile).is_mail_session(session)


def _notice(kind, api_mode, *, key=None, partial=None):
    content = _MESSAGES[kind]
    if key:
        content += f'\n\n操作識別碼 `{key}`'
    if partial:
        content = partial[:4000] + '\n\n' + content
    return broker_payload.hermes_response(content,[],api_mode,key=key)


def _can_use_cloud(config, router, profile, task, session, provider, base_url, api_mode, trace, heavy):
    if (session not in config.cloud_sessions or provider != 'openai-codex' or api_mode != 'codex_responses'
            or not isinstance(base_url,str) or base_url.rstrip('/') != CODEX_BASE_URL or heavy):
        return False
    if (task['capability'] != 'text_generation' or 'case_classify' in task['requirements']['features']
            or task.get('options',{}).get('tool_choice') == 'required' or _has_tool_round(task)):
        return False
    return not (router.cloud_recently_slow(config.cloud_slow_seconds,config.cloud_cooldown_seconds)
                or _private_session(profile,session,trace))


def execute_turn(profile, request, *, session_id, turn_id, api_request_id, api_mode,
                 provider='', base_url='', model='', api_call_count=1, middleware_trace=None,
                 plan=(None,False), store=None):
    """Dispatch a managed user turn exactly once per route and logical round."""
    key = None
    try:
        profile = Path(profile)
        config, router = _router(profile,store)
    except Exception:
        # Hermes execution middleware skips a callback that throws before calling
        # next_call. After opt-in, represent errors as a terminal model-shaped
        # response so a configuration or state failure cannot send data outward.
        return _notice('config',api_mode)
    try:
        light,heavy = plan
        task = broker_payload.task_for(request,light_message=light if api_call_count in (0,1) else None,
                                       allowed_tools=config.local_tools)
        if _can_use_cloud(config,router,profile,task,session_id,provider,base_url,api_mode,middleware_trace,heavy):
            receipt,claimed = router.reserve(session_id,turn_id,api_request_id,model_ledger.SUBSCRIPTION,'text_generation')
            key = receipt['key']
            if claimed:
                outcome = broker_codex.attempt(request,model)
                router.finish(session_id,key,outcome)
                if outcome['status'] == 'completed':
                    return outcome['response']
                if not outcome.get('fallback'):
                    return _notice('pending' if outcome['status'] == 'unknown' else 'refused',api_mode,key=key,
                                   partial=outcome.get('partial'))
            elif receipt['code'] not in ('codex_overloaded','codex_not_dispatched'):
                return _notice('pending',api_mode,key=key)
        receipt = router.local(session_id,turn_id,api_request_id,task)
        key = receipt['key']
        if receipt['status'] == 'completed' and receipt.get('result') is not None:
            text,calls = broker_payload.model_output(receipt['result'],task)
            return broker_payload.hermes_response(text,calls,api_mode,key=key)
        kind = {'not_dispatched':'unavailable','failed':'refused'}.get(receipt['status'],'pending')
        return _notice(kind,api_mode,key=key)
    except broker_routing.OperationHeld as error:
        return _notice('pending',api_mode,key=error.key)
    except ValueError as error:
        kind = 'budget' if str(error) == 'BROKER_TURN_BUDGET_EXHAUSTED' else 'refused' if key else 'scope'
        return _notice(kind,api_mode,key=key)
    except Exception:
        # Also suppress malformed or partial response retries from Hermes.
        return _notice('pending',api_mode,key=key)


def execution(request, next_call, session_id='', turn_id='', api_request_id='', platform='', api_mode='',
              provider='', base_url='', model='', api_call_count=1, middleware_trace=None, **_ignored):
    plan = _plan(session_id,turn_id,platform)
    if plan is None and not _managed(session_id,turn_id,platform):
        return next_call(request)
    if not api_request_id:
        return _notice('scope',api_mode)
    return execute_turn(_profile(),request,session_id=session_id,turn_id=turn_id,
                        api_request_id=api_request_id,api_mode=api_mode,provider=provider,base_url=base_url,
                        model=model,api_call_count=api_call_count,middleware_trace=middleware_trace,plan=plan or (None,True))


def observe_case(profile, store, case, trigger=None, turn_id=None):
    """Ask for an advisory classification using task state facts only."""
    if not broker_routing.opted_in(profile):
        return None
    try:
        _,router = _router(profile,store)
        from .case_lifecycle import CaseStore
        task_id, session, version = case['task_id'], case['session_id'], case['version']
        known = case_advice.facts(case)
        current = CaseStore.read_session(store.db,session)
        if (not current or current['task_id'] != task_id or current['version'] != version
                or case_advice.facts(current) != known):
            return None
        if advice := current.get('model_advice'):
            return router.receipt(session,advice['request_key'])

        # The triggering turn or poll never participates in the operation identity.
        operation = 'case-snapshot:' + json.dumps([task_id,version,known],sort_keys=True,separators=(',',':'))
        key = router.key(session,operation,operation,broker_routing.LOCAL_ROUTE)
        outcome = router.receipt(session,key)
        if outcome is None:
            legacy = f"case:{task_id}:{version}:maintenance:{known['check_failed']}"
            legacy_key = router.key(session,legacy,legacy,broker_routing.LOCAL_ROUTE)
            outcome = router.receipt(session,legacy_key)
            if outcome is None and (ambiguous := router.legacy_case_receipt(session,current['updated_at'])):
                # An earlier status-question key cannot establish its exact case facts.
                # Query it in place, and keep advice tied to verifiable snapshots.
                return router.reconcile(session,ambiguous['key'])
        if outcome is None:
            outcome = router.local(session,operation,operation,broker_payload.case_task(case),case_snapshot=True)
        elif outcome['status'] in ('unknown','completed'):
            outcome = router.reconcile(session,outcome['key'],include_result=True)
        if outcome['status'] == 'completed':
            recommendation = case_advice.selected(outcome.get('result'),known)
            if recommendation:
                CaseStore(store).save_model_advice(task_id,session,version,known,recommendation,outcome)
        return {key:value for key,value in outcome.items() if key != 'result'}
    except Exception:
        # Classification never gates or changes the authoritative case record.
        return None

def schedule_case_observation(profile, store, case):
    # The status answer is authoritative and should never await the advisory
    # route, which could outlast Hermes' bounded pre_llm_call hook.
    if case.get('model_advice') or not _CASE_PENDING.acquire(blocking=False):
        return None
    facts = {key:case.get(key) for key in ('task_id','session_id','version','lifecycle_state','next_action')}
    facts['latest_inbound'] = {} if case.get('latest_inbound') is not None else None
    facts['last_check_error'] = bool(case.get('last_check_error'))
    try:
        pending = _CASE_WORKERS.submit(observe_case,profile,store,facts)
    except RuntimeError:
        _CASE_PENDING.release()
        return None
    pending.add_done_callback(lambda _future:_CASE_PENDING.release())
    return pending
