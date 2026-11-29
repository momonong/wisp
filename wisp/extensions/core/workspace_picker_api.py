"""Authenticated desktop endpoints for the profile's workspace picker."""

import json
import sqlite3

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from .workspace_picker import MAX_PATH, MAX_REFERENCES, WorkspacePicker

_MAX_BODY = (MAX_REFERENCES + 1) * MAX_PATH * 6 + 8192
_ERRORS = {
    'WORKSPACE_SESSION_INVALID': 422, 'WORKSPACE_PATH_DENIED': 409, 'WORKSPACE_PATH_UNAVAILABLE': 409,
    'WORKSPACE_REFERENCES_INVALID': 422, 'WORKSPACE_REFERENCE_DUPLICATE': 409,
    'WORKSPACE_ROLES_OVERLAP': 409, 'WORKSPACE_SELECTION_UNAVAILABLE': 409,
    'WORKSPACE_BOOKMARK_INVALID': 422, 'WORKSPACE_BOOKMARK_LIMIT': 409,
    'WORKSPACE_MOUNT_REJECTED': 409, 'WORKSPACE_ISOLATION_UNAVAILABLE': 503,
}


class PickerInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    session_id: str = Field(min_length=1, max_length=256)


class SelectionInput(PickerInput):
    primary: str | None
    references: list[str] = Field(max_length=MAX_REFERENCES)


class BookmarkInput(PickerInput):
    path: str
    enabled: bool


async def _body(request, model):
    # FastAPI's default validation errors may echo rejected local path data.
    try:
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > _MAX_BODY:
                raise ValueError
            body.extend(chunk)
        return model.model_validate(json.loads(body))
    except (ValueError, RecursionError):
        raise HTTPException(status_code=422, detail='WORKSPACE_INPUT_INVALID') from None


def mount(router, get_service):
    def use(operation, *args):
        try:
            return operation(WorkspacePicker(get_service().store), *args)
        except ValueError as error:
            code = str(error)
            if code in _ERRORS:
                raise HTTPException(status_code=_ERRORS[code], detail=code) from None
            raise HTTPException(status_code=503, detail='WORKSPACES_UNAVAILABLE') from None
        except (sqlite3.Error, OSError):
            raise HTTPException(status_code=503, detail='WORKSPACES_UNAVAILABLE') from None

    @router.get('/workspaces')
    def workspace_state(request: Request):
        return use(WorkspacePicker.state, request.query_params.get('session_id'))

    @router.get('/workspaces/browse')
    def workspace_browse(request: Request):
        def browse(picker, session, path):
            picker.validate_session(session)
            return picker.browse(path)
        return use(browse, request.query_params.get('session_id'), request.query_params.get('path'))

    @router.put('/workspaces')
    async def workspace_select(request: Request):
        body = await _body(request, SelectionInput)

        def update(picker):
            picker.set_selection(body.session_id, body.primary, body.references)
            return picker.state(body.session_id)

        return await run_in_threadpool(use, update)

    @router.put('/workspaces/bookmarks')
    async def workspace_bookmark(request: Request):
        body = await _body(request, BookmarkInput)

        def update(picker):
            picker.validate_session(body.session_id)
            picker.set_bookmark(body.path, body.enabled)
            return picker.state(body.session_id)

        return await run_in_threadpool(use, update)
