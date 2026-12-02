"""Authenticated device preferences and the installed dashboard delivery loop."""
import asyncio
from contextlib import asynccontextmanager, suppress
import json
import logging
import os
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit

from fastapi import HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from .store import Store


LOG = logging.getLogger(__name__)
POLL_SECONDS = 10
BODY_LIMIT = 4096


def _service(store):
    from .case_lifecycle import CaseStore
    from .case_push import CasePush
    # The notice table also exists when notifications are enabled before a case.
    CaseStore(store)
    subject = os.environ.get('WISP_PUBLIC_ORIGIN', '')
    if not subject.startswith('https://') or not urlsplit(subject).hostname:
        subject = None
    return CasePush(store, subject=subject)


def installed_state(plugin_root):
    root = Path(plugin_root)
    if root.name == 'wisp-core' and root.parent.name == 'plugins':
        return root.parent.parent / 'plugin-data' / 'wisp-core'
    return None


def lifespan(plugin_root):
    @asynccontextmanager
    async def installed_worker(_app):
        state = installed_state(plugin_root)
        task = None if state is None else asyncio.create_task(_delivery_loop(state))
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
    return installed_worker


async def _delivery_loop(state):
    push = None
    unavailable = False
    while True:
        try:
            if push is None and (state / 'case-push.sqlite3').exists():
                push = await asyncio.to_thread(lambda: _service(Store(state)))
            if push is not None:
                await asyncio.to_thread(push.poll)
            unavailable = False
        except (ImportError, OSError, ValueError, sqlite3.Error):
            if not unavailable:
                LOG.warning('Wisp case push temporarily unavailable.')
            unavailable = True
        await asyncio.sleep(POLL_SECONDS)


async def _json(request):
    fetch_site = request.headers.get('sec-fetch-site')
    origin = request.headers.get('origin')
    host = request.headers.get('host')
    if (fetch_site and fetch_site != 'same-origin') or (origin and origin not in {f'https://{host}', f'http://{host}'}):
        raise HTTPException(403, detail='PUSH_ORIGIN_FORBIDDEN')
    if request.headers.get('content-type', '').split(';', 1)[0].strip() != 'application/json':
        raise HTTPException(415, detail='PUSH_JSON_REQUIRED')
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > BODY_LIMIT:
            raise HTTPException(413, detail='PUSH_SUBSCRIPTION_TOO_LARGE')
        raw.extend(chunk)
    try:
        body = json.loads(raw)
        if isinstance(body, dict):
            return body
    except (ValueError, RecursionError):
        pass
    raise HTTPException(400, detail='PUSH_SUBSCRIPTION_INVALID')


def mount(router, store_factory, *, plugin_root=None):
    state = installed_state(plugin_root) if plugin_root is not None else None

    def invoke(operation):
        try:
            store = store_factory()
            if state is not None and state.resolve() != store.root.resolve():
                raise ValueError('PUSH_STORAGE_UNAVAILABLE')
            return operation(_service(store))
        except ValueError as error:
            code = str(error)
            if code in {'PUSH_ENDPOINT_INVALID', 'PUSH_KEYS_INVALID', 'PUSH_SUBSCRIPTION_INVALID'}:
                raise HTTPException(400, detail=code) from None
            if code == 'PUSH_DEVICE_LIMIT':
                raise HTTPException(409, detail=code) from None
            raise HTTPException(503, detail='PUSH_STORAGE_UNAVAILABLE') from None
        except (ImportError, OSError, sqlite3.Error):
            raise HTTPException(503, detail='PUSH_STORAGE_UNAVAILABLE') from None

    @router.get('/case-push')
    def public_key(response: Response):
        response.headers['Cache-Control'] = 'private, no-store'
        return {'public_key': invoke(lambda push: push.public_key())}

    @router.api_route('/case-push/subscription', methods=['POST', 'PUT', 'DELETE'])
    async def subscription(request: Request, response: Response):
        response.headers['Cache-Control'] = 'private, no-store'
        body = await _json(request)

        def modify(push):
            if request.method == 'PUT':
                push.subscribe(body)
                return True
            if request.method == 'DELETE':
                push.unsubscribe(body.get('endpoint'))
                return False
            return push.subscribed(body.get('endpoint'))

        return {'enabled': await run_in_threadpool(invoke, modify)}
