"""Session-scoped human actions for asynchronous daily cases."""
from base64 import b64encode
from contextlib import closing
import sqlite3
from typing import Any

from fastapi import HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from . import case_context, runtime
from .case_images import MAX_IMAGES
from .case_lifecycle import CaseStore


class SessionAction(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    session_id: str = Field(min_length=1, max_length=256)


class Letter(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    recipient: str = Field(min_length=1, max_length=320)
    subject: str = Field(min_length=1, max_length=240)
    body: str = Field(min_length=1, max_length=32000)
    objective: str | None = Field(default=None, max_length=8000)
    attachments: Any = None


class AttachLetter(Letter):
    session_id: str = Field(min_length=1, max_length=256)


class Resolve(SessionAction):
    version: int = Field(ge=1)


class DraftVersion(SessionAction):
    draft_id: str = Field(pattern='^[a-f0-9]{32}$')
    version: int = Field(ge=1)


class Edit(DraftVersion):
    body: str = Field(min_length=1, max_length=32000)
    # Validate the upload in the case layer so API errors never echo its Base64.
    attachments: Any = None


class ConfirmedFacts(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    item: str = Field(default='', max_length=80)
    months: str = Field(default='', max_length=16)
    no_pull: bool = False
    separation: bool = False
    other_faults: str = Field(default='', max_length=240)
    fee_limit_twd: int | None = Field(default=None, ge=0, le=100000000)


class ReviseAdvocacy(DraftVersion):
    facts: ConfirmedFacts


def call(operation, *args):
    try:
        return operation(*args)
    except ValueError as error:
        code = str(error)
        if not code.replace('_','').isalnum() or not code.isupper():
            code = 'CASE_ACTION_INVALID'
        raise HTTPException(404 if code in ('CASE_NOT_FOUND','SESSION_MISMATCH','TASK_NOT_FOUND') else 409,
                            detail=code) from None
    except (OSError, sqlite3.Error):
        raise HTTPException(503, detail='CASE_STORAGE_UNAVAILABLE') from None


def result(operation, *args):
    return {'case':call(operation, *args)}


def task_catalogue(db):
    """Titles and state for the current profile, without loading mailbox contents."""
    if not db.exists():
        return []
    with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True, timeout=5)) as conn:
        supports_cases = conn.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='case_lifecycles'").fetchone()
        join = 'LEFT JOIN case_lifecycles c ON c.task_id=t.id AND c.session_id=t.session' if supports_cases else ''
        lifecycle = "json_extract(c.body,'$.lifecycle_state')" if supports_cases else 'NULL'
        rows = conn.execute(f'''SELECT t.id, t.session, json_extract(t.body,'$.objective'),
            coalesce(json_extract(t.body,'$.integration.status'), json_extract(t.body,'$.status')),
            {lifecycle}
            FROM tasks t {join} ORDER BY t.rowid DESC''').fetchall()
    chat_db = db.parents[2] / 'state.db'
    chats = {}
    if chat_db.is_file():
        with closing(sqlite3.connect(chat_db.as_uri() + '?mode=ro', uri=True, timeout=5)) as conn:
            columns = {row[1] for row in conn.execute('PRAGMA table_info(sessions)')}
            if {'id', 'title'} <= columns:
                archived = 'archived' if 'archived' in columns else '0'
                for _, session, *_ in rows:
                    if session not in chats:
                        chats[session] = conn.execute(f'SELECT title,{archived} FROM sessions WHERE id=?',
                                                      (session,)).fetchone()
    cards = []
    for task_id, session, objective, status, state in rows:
        chat = chats.get(session)
        cards.append({'id':task_id, 'title':(chat and chat[0]) or (objective or '')[:100],
                      'session':session if chat else None, 'status':status, 'lifecycleState':state,
                      'archived':bool(chat and chat[1]), **({'objective':objective} if not chat else {})})
    return cards


def mount(router, service_factory):
    def current(session):
        return CaseStore.read_session(service_factory().store.db, session)

    def draft(session, arguments):
        service = service_factory()
        return case_context.propose_initial(service, runtime.get_case_store(service), session,
                                            arguments, runtime.current_development_route)

    @router.get('/case-notifications')
    def case_notifications():
        return call(lambda: runtime.get_case_store(service_factory()).notifications())

    @router.get('/workbench/tasks')
    def workbench_tasks():
        return {'tasks': call(lambda: task_catalogue(service_factory().store.db))}

    @router.get('/cases/{task_id}/review')
    def workbench_review(task_id: str, session_id: str = Query(min_length=1, max_length=256),
                         draft_id: str = Query(pattern='^[a-f0-9]{32}$'), version: int = Query(ge=1)):
        return {'review': call(lambda: CaseStore.read_review(service_factory().store.db,
                                                task_id, session_id, draft_id, version))}

    @router.get('/sessions/{session_id}/case')
    def session_case(session_id: str):
        return result(current, session_id)

    @router.get('/cases/{task_id}')
    def task_case(task_id: str, session_id: str = Query(min_length=1, max_length=256)):
        response = result(current, session_id)
        if response['case'] and response['case']['task_id'] != task_id:
            return {'case':None}
        return response

    @router.get('/cases/{task_id}/send-receipt')
    def send_receipt(task_id: str, session_id: str = Query(min_length=1, max_length=256),
                     draft_id: str | None = Query(None, pattern='^[a-f0-9]{32}$'),
                     version: int | None = Query(None, ge=1)):
        return {'receipt': call(lambda: runtime.get_case_mail_service(service_factory()).verify_send_receipt(
            task_id, session_id, draft_id, version))}

    @router.post('/sessions/{session_id}/case')
    def new_case(session_id: str, body: Letter):
        return result(draft, session_id, body.model_dump())

    @router.post('/cases/{task_id}/draft')
    def attach(task_id: str, body: AttachLetter):
        return result(draft, body.session_id, {**body.model_dump(), 'task_id':task_id})

    @router.post('/cases/{task_id}/edit')
    def edit(task_id: str, body: Edit):
        return result(lambda: runtime.get_case_mail_service(service_factory()).edit_draft(
            task_id, body.session_id, body.draft_id, body.version, body.body, attachments=body.attachments))

    @router.get('/cases/{task_id}/draft-image')
    def draft_image(task_id: str, session_id: str = Query(min_length=1, max_length=256),
                    draft_id: str = Query(pattern='^[a-f0-9]{32}$'), version: int = Query(ge=1),
                    position: int = Query(ge=0, lt=MAX_IMAGES)):
        images = call(lambda: runtime.get_case_store(service_factory()).draft_images(task_id, session_id, draft_id, version))
        if position >= len(images):
            raise HTTPException(404, detail='CASE_ATTACHMENT_NOT_FOUND')
        image = images[position]
        return JSONResponse({'mime_type': image.mime_type, 'data': b64encode(image.data).decode('ascii')},
                            headers={'Cache-Control': 'no-store'})

    @router.post('/cases/{task_id}/advocacy')
    def advocacy(task_id: str, body: ReviseAdvocacy):
        return result(lambda: runtime.get_case_store(service_factory()).revise_advocacy(
            task_id, body.session_id, body.draft_id, body.version, body.facts.model_dump()))

    @router.post('/cases/{task_id}/send')
    def send(task_id: str, body: DraftVersion):
        return result(lambda: runtime.get_case_mail_service(service_factory()).approve_send(
            task_id, body.session_id, body.draft_id, body.version))

    @router.post('/cases/{task_id}/check')
    def check(task_id: str, body: SessionAction):
        return result(lambda: runtime.get_case_mail_service(service_factory()).check_now(task_id, body.session_id))

    @router.post('/cases/{task_id}/resolve')
    def resolve(task_id: str, body: Resolve):
        return result(lambda: runtime.get_case_store(service_factory()).resolve(task_id, body.session_id, expected_version=body.version))
