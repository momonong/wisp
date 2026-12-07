"""Authenticated, draft-only secretary endpoints for the Wisp workbench."""

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool

from . import local_secretary


def mount(router):
    @router.get('/secretary/engines')
    def secretary_engines():
        from hermes_constants import get_hermes_home
        return local_secretary.catalog(get_hermes_home())

    @router.post('/secretary/review')
    async def secretary_review(request: Request):
        from hermes_constants import get_hermes_home

        if request.headers.get('content-type', '').split(';', 1)[0].lower() != 'application/json':
            raise HTTPException(status_code=415, detail='SECRETARY_INPUT_INVALID')
        body = bytearray()
        # Allow JSON escaping without increasing the decoded character budget.
        async for chunk in request.stream():
            if len(body) + len(chunk) > 6 * local_secretary.MAX_INPUT + 2048:
                raise HTTPException(status_code=413, detail='SECRETARY_INPUT_LIMIT')
            body.extend(chunk)
        try:
            payload = local_secretary._json(body)
            if not isinstance(payload, dict) or payload.keys() != {'engine', 'messages'}:
                raise ValueError
        except (ValueError, RecursionError):
            # Framework validation diagnostics can echo a rejected message.
            raise HTTPException(status_code=422, detail='SECRETARY_INPUT_INVALID') from None
        try:
            result = await run_in_threadpool(
                local_secretary.review, get_hermes_home(), payload['engine'], payload['messages'],
            )
            from .constraint_guard import inspect_constraints
            return {**result, 'constraint_check': inspect_constraints(payload['messages'], result['review']['draft'])}
        except local_secretary.SecretaryError as error:
            code = str(error)
            raise HTTPException(status_code=local_secretary.ERROR_STATUS[code], detail=code) from None
