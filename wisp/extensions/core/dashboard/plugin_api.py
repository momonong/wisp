"""Mounted behind Hermes authentication and its profile-scoped plugin namespace."""
import hashlib
import importlib.util
from pathlib import Path
import re
import sqlite3
import sys
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

# Dashboard and agent loaders use different module names. State is in SQLite,
# workers are separately owned processes: neither depends on an in-process cache.
root = Path(__file__).resolve().parent.parent
name = '_wisp_api_' + hashlib.sha256(str(root).encode()).hexdigest()[:12]
if name not in sys.modules:
    spec = importlib.util.spec_from_file_location(name, root/'__init__.py', submodule_search_locations=[str(root)])
    package = importlib.util.module_from_spec(spec); sys.modules[name] = package; spec.loader.exec_module(package)
runtime = importlib.import_module(name + '.runtime')
runtime.seed_chat_layout(root)
model_ledger = importlib.import_module(name + '.model_ledger')
goal_alignment = importlib.import_module(name + '.goal_alignment')
broker_routing = importlib.import_module(name + '.broker_routing')
broker_integration = importlib.import_module(name + '.broker_integration')
get_service = runtime.get_service
memory_api = importlib.import_module(name + '.memory_api')
memory_context = importlib.import_module(name + '.memory_context')
workspace_picker_api = importlib.import_module(name + '.workspace_picker_api')


def private_response(response: Response):
    response.headers['Cache-Control'] = 'private, no-store'


case_push_api = importlib.import_module(name + '.case_push_api')
router = APIRouter(dependencies=[Depends(private_response)], lifespan=case_push_api.lifespan(root))
memory_api.mount(router, lambda: get_service())
workspace_picker_api.mount(router, lambda: get_service())
importlib.import_module(name + '.local_secretary_api').mount(router)
importlib.import_module(name + '.case_api').mount(router, lambda: get_service())
case_push_api.mount(router, lambda: get_service().store, plugin_root=root)


@router.get('/overview')
def overview(session_id: str = Query(min_length=1,max_length=256)):
    try:
        service = get_service()
        return {**runtime.overview(service, session_id), 'ledger': model_ledger.summary(service.store, session_id),
                'broker_routing':{'enabled':broker_routing.opted_in(broker_integration._profile())}}
    except (ValueError,OSError) as error:
        raise HTTPException(status_code=409,detail=str(error)) from None


@router.get('/broker-routing/receipts')
def broker_receipts(session_id: str = Query(min_length=1,max_length=256)):
    try:
        profile = broker_integration._profile()
        return {'enabled':broker_routing.opted_in(profile),
                'receipts':broker_routing.Router.receipts(get_service().store,session_id)}
    except (OSError, ValueError, sqlite3.Error):
        raise HTTPException(status_code=503,detail='BROKER_RECEIPTS_UNAVAILABLE') from None


class BrokerRecovery(BaseModel):
    model_config = ConfigDict(extra='forbid',strict=True)
    session_id: str = Field(min_length=1,max_length=256)
    request_key: str = Field(pattern='^wisp-[a-f0-9]{64}$')


@router.post('/broker-routing/reconcile')
def reconcile_broker(body: BrokerRecovery):
    try:
        _, routes = broker_integration._router(broker_integration._profile(),get_service().store)
        return {'receipt':routes.reconcile(body.session_id,body.request_key)}
    except ValueError as error:
        code = str(error)
        if code == 'BROKER_OPERATION_NOT_FOUND':
            raise HTTPException(status_code=404,detail=code) from None
        if code in ('BROKER_SCOPE_CHANGED','BROKER_LOCAL_OPERATION_REQUIRED'):
            raise HTTPException(status_code=409,detail=code) from None
        raise HTTPException(status_code=503,detail='BROKER_RECOVERY_UNAVAILABLE') from None
    except (OSError, sqlite3.Error):
        raise HTTPException(status_code=503,detail='BROKER_RECOVERY_UNAVAILABLE') from None


class ModelSelection(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    provider: Literal['hermes-openai-api', 'hermes-openai-codex']
    model: Literal['gpt-6.2-sol', 'gpt-6.2-astra']
    reasoning_effort: Literal['low', 'medium', 'high', 'xhigh', 'max']


@router.put('/model-selection')
def set_model_selection(body: ModelSelection):
    try:
        return runtime.save_model_selection(body.provider, body.model, body.reasoning_effort)
    except ValueError as error:
        code = str(error)
        safe = ('MODEL_SOURCE_CHANGED', 'MODEL_SELECTION_INVALID', 'MODEL_CONFIG_INVALID',
                'MODEL_CONFIG_WRITE_FAILED', 'MODEL_SELECTION_NOT_EFFECTIVE', 'OFFICIAL_MODEL_ENDPOINT_REQUIRED')
        raise HTTPException(status_code=409, detail=code if code in safe else 'MODEL_CONFIG_UNAVAILABLE') from None


class ScopeCommand(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    id: str
    argv: list[str]


class RevisionScope(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    read_paths: list[str] = Field(default_factory=list)
    allowed_paths: list[str] = Field(default_factory=list)
    allowed_commands: list[ScopeCommand] = Field(default_factory=list)
    additional_requests: int = Field(default=0, ge=0)
    reason: str = Field(default='', max_length=2000)


class GoalPreferenceEdit(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    id: str = Field(min_length=1, max_length=64)
    text: str = Field(min_length=1, max_length=1000)
    scope: Literal['personal', 'project']
    mode: Literal['once', 'future']


class GoalDeliveryAction(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    kind: Literal['preview', 'merge', 'push', 'deploy']
    target: dict[str, str] = Field(max_length=4)
    authorized: StrictBool


class GoalDeliveryCheck(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    session_id: str = Field(min_length=1, max_length=256)
    task_id: str = Field(pattern='^[a-f0-9]{32}$')
    version: int = Field(ge=1)
    kind: Literal['preview', 'merge', 'push', 'deploy']
    target: dict[str, str] = Field(max_length=4)


class Action(BaseModel):
    model_config = ConfigDict(extra='forbid')
    session_id: str = Field(min_length=1, max_length=256)
    task_id: str = Field(pattern='^[a-f0-9]{32}$')
    version: int = Field(ge=1, strict=True)
    action: Literal['approve','reject','revise','approve_scope','reject_scope','checkpoint','manual_review','revise_manual','revise_saved_document','cancel','accept','check','preview_apply','apply','rollback','project_context','share_project','preview_verify','verify','record_note','update_note','lock_goal','discuss','switch_mode','select_subscription','set_goal_preference','set_goal_actions']
    mode: Literal['daily','quick_fix','focused_goal','full_goal'] | None = None
    feedback: str = Field(default='', max_length=8000)
    scope: RevisionScope | None = None
    request_id: str = Field(default='', max_length=64)
    decision: Literal['next','adjust','hold'] | None = None
    review_id: str = Field(default='', max_length=64)
    review_token: str = Field(default='', max_length=64)
    verdict: Literal['passed','changes_requested'] | None = None
    comment: str = Field(default='', max_length=2000)
    allow: StrictBool = False
    preview_token: str = Field(default='', max_length=64, pattern='^([a-f0-9]{64})?$')
    apply_id: str = Field(default='', max_length=32, pattern='^([a-f0-9]{32})?$')
    note_id: str = Field(default='', max_length=32, pattern='^([a-f0-9]{32})?$')
    note_kind: Literal['decision','todo'] = 'todo'
    note_text: str = Field(default='', max_length=1000)
    note_revision: int = Field(default=1, ge=1, strict=True)
    note_status: Literal['open','done','withdrawn'] = 'open'
    goal_preference: GoalPreferenceEdit | None = None
    goal_actions: list[GoalDeliveryAction] | None = Field(default=None, max_length=4)
    goal_action_revision: int | None = Field(default=None, ge=0, strict=True)

    @model_validator(mode='after')
    def validate_review_action(self):
        base = {'session_id','task_id','version','action'}
        goal_inputs = {'set_goal_preference': 'goal_preference', 'set_goal_actions': 'goal_actions'}
        if key := goal_inputs.get(self.action):
            fields = self.model_fields_set
            if self.action == 'set_goal_actions':
                fields = fields - {'goal_action_revision'}
            if fields != base | {key} or getattr(self, key) is None:
                raise ValueError('A Goal action accepts only its own versioned edit.')
        elif self.model_fields_set & (set(goal_inputs.values()) | {'goal_action_revision'}):
            raise ValueError('Goal review fields require the matching action.')
        if self.action == 'select_subscription' and self.model_fields_set != {'session_id', 'task_id', 'version', 'action'}:
            raise ValueError('A subscription change uses the current profile route.')
        if self.scope is not None and self.action != 'revise':
            raise ValueError('Scope proposals are only accepted when requesting a revision.')
        if self.action in ('approve_scope', 'reject_scope'):
            if self.model_fields_set - {'session_id', 'task_id', 'version', 'action', 'request_id'}:
                raise ValueError('A scope decision accepts only its request ID.')
            if not re.fullmatch('[a-f0-9]{32}', self.request_id):
                raise ValueError('A scope decision requires a valid request ID.')
        if self.action == 'checkpoint':
            if self.model_fields_set - {'session_id', 'task_id', 'version', 'action', 'request_id', 'decision', 'feedback'}:
                raise ValueError('A checkpoint decision accepts only its request ID, decision, and adjustment feedback.')
            if not re.fullmatch('[a-f0-9]{32}', self.request_id) or self.decision is None:
                raise ValueError('A checkpoint decision requires a valid request ID and decision.')
            if self.decision == 'adjust' and not self.feedback.strip():
                raise ValueError('Adjusting the current stage requires feedback.')
            if self.decision != 'adjust' and 'feedback' in self.model_fields_set:
                raise ValueError('Checkpoint feedback is accepted only for adjustment.')
        elif self.decision is not None:
            raise ValueError('Checkpoint decisions require the checkpoint action.')
        review_fields = {'review_id', 'review_token', 'verdict', 'comment'}
        if self.action in ('manual_review', 'revise_manual', 'revise_saved_document'):
            allowed = {'action', 'session_id', 'task_id', 'version', 'review_id', 'review_token'}
            if self.action == 'revise_saved_document':
                allowed.add('comment')
            if self.action == 'manual_review':
                allowed |= {'verdict', 'comment'}
                if self.verdict is None:
                    raise ValueError('A manual review decision requires a verdict.')
            if self.model_fields_set - allowed:
                raise ValueError('Unexpected fields for this manual review action.')
            if not self.review_id.strip() or not re.fullmatch('[a-f0-9]{64}', self.review_token):
                raise ValueError('A manual review action requires a review ID and token.')
        elif self.model_fields_set & review_fields:
            raise ValueError('Manual review fields require a manual review action.')
        return self


class ReviewInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    session_id: str = Field(min_length=1, max_length=256)
    text: str = Field(min_length=1, max_length=8000)


class MailVersion(BaseModel):
    model_config = ConfigDict(extra='forbid')
    session_id: str = Field(min_length=1, max_length=256)
    version: int = Field(ge=1, strict=True)


class MailEdit(MailVersion):
    body: str = Field(min_length=1, max_length=32000)


def mail_call(operation, *args):
    try:
        return operation(*args)
    except ValueError as error:
        code = 404 if str(error) == 'GMAIL_DRAFT_NOT_FOUND' else 409
        raise HTTPException(status_code=code, detail=str(error)) from None
    except (sqlite3.Error, OSError):
        raise HTTPException(status_code=503, detail='無法讀寫 Wisp Gmail 草稿，請檢查 profile 路徑與權限。') from None


@router.get('/gmail/status')
def gmail_status():
    return mail_call(runtime.get_gmail_service().status)


@router.get('/gmail/drafts')
def gmail_drafts(session_id: str = Query(min_length=1, max_length=256)):
    return {'drafts':mail_call(runtime.get_gmail_service().list_drafts, session_id)}


@router.get('/gmail/drafts/{draft_id}')
def gmail_draft(draft_id: str, session_id: str = Query(min_length=1, max_length=256)):
    return mail_call(runtime.get_gmail_service().get_draft, session_id, draft_id)


@router.post('/gmail/drafts/{draft_id}/edit')
def gmail_edit(draft_id: str, body: MailEdit):
    return mail_call(runtime.get_gmail_service().edit_draft, body.session_id, draft_id, body.version, body.body)


@router.post('/gmail/drafts/{draft_id}/send')
def gmail_approve_send(draft_id: str, body: MailVersion):
    return mail_call(runtime.get_gmail_service().approve_send, body.session_id, draft_id, body.version)


@router.post('/review-input')
def review_input(body: ReviewInput):
    try:
        return get_service().review_input(body.session_id, body.text)
    except (ValueError, OSError) as error:
        raise HTTPException(status_code=409,detail=str(error)) from None


class GeneralDeliverable(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    title: str = Field(min_length=1, max_length=120)
    format: Literal['markdown', 'html']
    expected: str = Field(min_length=1, max_length=2000)


class GeneralGoalDraft(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    session_id: str = Field(min_length=1, max_length=256)
    mode: Literal['focused_goal', 'full_goal']
    objective: str = Field(min_length=1, max_length=8000)
    deliverables: list[GeneralDeliverable] = Field(min_length=1, max_length=16)
    alignment: bool = False


@router.post('/general-goals')
def general_goal(body: GeneralGoalDraft):
    try:
        provider, model, effort = runtime.current_development_route()
        service = get_service()
        selected = runtime.current_workspace(body.session_id, service=service)
        draft = service.propose_general(body.session_id, body.mode, body.objective,
            [item.model_dump() for item in body.deliverables], provider=provider, model=model, reasoning_effort=effort,
            workspace_selection={**selected, 'primary': None}, alignment=body.alignment or provider == goal_alignment.CODEX,
            form_pending=True)
        return memory_context.for_card(service.store, draft)
    except (ValueError, OSError, sqlite3.Error) as error:
        raise HTTPException(status_code=409, detail=str(error)) from None


@router.get('/tasks')
def tasks(session_id: str = Query(min_length=1,max_length=256)):
    service = get_service()
    return {'tasks':[memory_context.for_card(service.store, row) for row in runtime.snapshots(service, session_id)]}


@router.get('/tasks/{task_id}')
def task(task_id: str, session_id: str = Query(min_length=1,max_length=256)):
    try:
        service = get_service()
        return memory_context.for_card(service.store, runtime.snapshots(service, session_id, task_id))
    except ValueError as error:
        raise HTTPException(status_code=409,detail=str(error)) from None


@router.get('/artifacts')
def artifact(session_id: str = Query(min_length=1, max_length=256),
             task_id: str = Query(pattern='^[a-f0-9]{32}$'),
             version: int = Query(ge=1),
             path: str = Query(min_length=1, max_length=4096),
             sha256: str = Query(pattern='^[a-f0-9]{64}$')):
    try:
        return get_service().open_artifact(session_id, task_id, version, path, sha256)
    except (ValueError, OSError) as error:
        raise HTTPException(status_code=409, detail=str(error)) from None


@router.post('/goal-delivery/check')
def goal_delivery_check(body: GoalDeliveryCheck):
    """Read the live consent check without triggering the external effect."""
    try:
        return get_service().check_goal_action(body.session_id, body.task_id, body.version, body.kind, body.target)
    except (ValueError, OSError) as error:
        raise HTTPException(status_code=409, detail=str(error)) from None


@router.post('/action')
def action(body: Action):
    service=get_service()
    try:
        args=(body.session_id,body.task_id,body.version)
        if body.action=='set_goal_preference':
            return service.set_goal_preference(*args, body.goal_preference.model_dump())
        if body.action=='set_goal_actions':
            return service.set_goal_actions(*args, [row.model_dump() for row in body.goal_actions],
                                            delivery_revision=body.goal_action_revision)
        if body.action=='select_subscription':
            return service.select_subscription(*args, runtime.current_development_route())
        if body.action=='switch_mode':
            return service.switch_mode(*args, body.mode)
        if body.action=='record_note':
            return service.record_note(*args,body.note_id,body.note_kind,body.note_text)
        if body.action=='update_note':
            return service.update_note(*args,body.note_id,body.note_revision,body.note_status)
        if body.action=='check':
            return service.decide_check(*args,body.request_id,body.allow)
        if body.action in ('approve_scope', 'reject_scope'):
            return service.decide_scope(*args,body.request_id,body.action=='approve_scope')
        if body.action=='checkpoint':
            return service.decide_checkpoint(*args,body.request_id,body.decision,body.feedback)
        if body.action=='manual_review':
            return service.decide_manual(*args,body.review_id,body.review_token,body.verdict,body.comment)
        if body.action=='revise_manual':
            return service.revise_manual(*args,body.review_id,body.review_token)
        if body.action=='revise_saved_document':
            return service.revise_saved_document(*args,body.review_id,body.review_token,body.comment)
        if body.action=='revise':
            if body.scope is None:
                return service.revise(*args,body.feedback)
            return service.revise(*args,body.feedback,scope=body.scope.model_dump(exclude_unset=True))
        if body.action=='preview_apply':
            return service.preview_apply(*args)
        if body.action=='preview_verify':
            return service.preview_verify(*args)
        if body.action=='verify':
            return service.verify(*args,body.preview_token)
        if body.action=='apply':
            return service.apply(*args,body.preview_token)
        if body.action=='rollback':
            return service.rollback(*args,body.apply_id)
        if body.action=='share_project':
            return service.set_project_sharing(*args,body.allow)
        if body.action=='project_context':
            task=service.store.load(body.task_id,body.session_id)
            if task['approval_version']!=body.version:
                raise ValueError('VERSION_CONFLICT')
            return service.project_context(body.session_id,task['repo'])
        return getattr(service,body.action)(*args)
    except (ValueError,OSError) as error:
        raise HTTPException(status_code=409,detail=str(error)) from None
