"""Private memory mutations. Their error responses never include request text."""
import json
import sqlite3

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool

from . import memories

_MAX_BODY = 8192
_ERRORS = {
    'MEMORY_INVALID': 422, 'MEMORY_SENSITIVE_CONTENT': 422, 'MEMORY_PROJECT_REQUIRED': 422,
    'MEMORY_SOURCE_UNAVAILABLE': 404, 'MEMORY_NOT_FOUND': 404, 'MEMORY_VERSION_CONFLICT': 409,
}


async def _body(request):
    try:
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > _MAX_BODY:
                raise ValueError
            body.extend(chunk)
        return json.loads(body)
    except (ValueError, UnicodeError, RecursionError):
        raise HTTPException(status_code=422, detail='MEMORY_INVALID') from None


def mount(router, get_service):
    def use(operation, *args):
        try:
            return operation(get_service().store, *args)
        except ValueError as error:
            code = str(error)
            if code in _ERRORS:
                raise HTTPException(status_code=_ERRORS[code], detail=code) from None
            raise HTTPException(status_code=503, detail='MEMORIES_UNAVAILABLE') from None
        except (OSError, sqlite3.Error):
            raise HTTPException(status_code=503, detail='MEMORIES_UNAVAILABLE') from None

    @router.get('/memories')
    def memory_list():
        return {'memories': use(memories.list_all)}

    @router.post('/memories', status_code=201)
    async def memory_create(request: Request):
        return await run_in_threadpool(use, memories.create, await _body(request))

    @router.patch('/memories')
    async def memory_update(request: Request):
        return await run_in_threadpool(use, memories.update, await _body(request))

    @router.delete('/memories')
    async def memory_delete(request: Request):
        await run_in_threadpool(use, memories.delete, await _body(request))
        return {'deleted': True}
