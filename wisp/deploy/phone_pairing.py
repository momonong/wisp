#!/usr/bin/env python3
"""Local operator controls and loopback-only Android proof verification."""
from collections import OrderedDict
import argparse
import time
import json
from pathlib import Path
import sys
import subprocess

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'extensions/core'))
from phone_devices import Denied, Devices

EDGE_COOKIE = '__Secure-wisp_phone'


def app(devices):
    import anyio
    from fastapi import FastAPI, Request
    from starlette.responses import JSONResponse, Response
    # Resolve the type for FastAPI without importing web dependencies in the CLI.
    api = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    api.router.redirect_slashes = False

    # Only Caddy supplies this value, overwriting any caller-provided field.
    # Keep pre-auth work bounded even if the database is full.
    buckets = OrderedDict()
    # A single normal page can open hundreds of concurrent asset streams. Bound
    # the actual verification work and let waiting streams keep their place.
    verification_slots = anyio.CapacityLimiter(12)

    @api.middleware('http')
    async def private(request: Request, call_next):
        if request.url.path in ('/begin', '/prove'):
            address = request.headers.get('x-wisp-client') or 'local'
            minute = int(time.monotonic() // 60)
            while buckets and next(iter(buckets.values()))[0] < minute:
                buckets.popitem(last=False)
            prior, count = buckets.get(address, (minute, 0))
            if count >= 16 or (address not in buckets and len(buckets) >= 1024):
                return Response(status_code=429, headers={'Cache-Control':'no-store', 'Retry-After':'60'})
            buckets[address] = (minute, count + 1)
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store, private'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response

    async def body(request):
        if request.headers.get('content-type', '').split(';')[0] != 'application/json':
            raise Denied()
        chunks = bytearray()
        async for chunk in request.stream():
            if len(chunks) + len(chunk) > 2048:
                raise Denied()
            chunks.extend(chunk)
        value = json.loads(chunks)
        if not isinstance(value, dict):
            raise Denied()
        return value

    @api.post('/begin')
    async def begin(request: Request):
        try:
            data = await body(request)
            return devices.begin(data['public'])
        except (ValueError, KeyError, TypeError, RecursionError):
            return Response(status_code=403)

    @api.post('/prove')
    async def prove(request: Request):
        try:
            data = await body(request)
            return JSONResponse(devices.issue(data['challenge'], data['signature']))
        except (ValueError, KeyError, TypeError, RecursionError):
            return Response(status_code=403)

    # Only the existing ingress may call this internal endpoint, never mount it on the public site.
    @api.get('/check')
    async def check(request: Request):
        valid = await anyio.to_thread.run_sync(
            devices.verify, 'edge', request.cookies.get(EDGE_COOKIE), limiter=verification_slots)
        return Response(status_code=204 if valid else 403)

    return api


def main():
    parser = argparse.ArgumentParser(description='管理這台 4090 核准的 Wisp 手機')
    parser.add_argument('--database', type=Path, required=True)
    subs = parser.add_subparsers(dest='action', required=True)
    subs.add_parser('init')
    subs.add_parser('list')
    subs.add_parser('approve-ui')
    approve = subs.add_parser('approve', help='輸入自己手機畫面上的一次性代碼')
    approve.add_argument('code')
    revoke = subs.add_parser('revoke')
    revoke.add_argument('device')
    subs.add_parser('serve')
    args = parser.parse_args()
    devices = Devices(args.database)
    try:
        if args.action == 'init':
            args.database.parent.mkdir(mode=0o700, exist_ok=True)
            devices.initialize()
        elif args.action == 'list':
            for row in devices.list_approved():
                print(row['id'])
        elif args.action == 'approve-ui':
            entered = subprocess.run(['zenity', '--entry', '--title=Wisp 手機配對',
                                      '--text=請看自己的手機，輸入 Wisp 顯示的十碼配對碼。'],
                                     capture_output=True, text=True)
            if entered.returncode == 0:
                try:
                    devices.approve(entered.stdout)
                except Denied:
                    subprocess.run(['zenity','--error','--text=配對碼已過期或不相符。請在手機查看目前的配對碼。'])
                    return
                subprocess.run(['zenity','--info','--text=已核准。請回手機按「已核准，進入工作區」。'])
        elif args.action == 'approve':
            print('已核准手機', devices.approve(args.code))
        elif args.action == 'revoke':
            devices.revoke(args.device)
            print('已撤銷手機')
        else:
            import uvicorn
            uvicorn.run(app(devices), host='127.0.0.1', port=19874, access_log=False,
                        proxy_headers=False, backlog=256, timeout_keep_alive=3)
    except Denied:
        parser.exit(1, '找不到有效的配對代碼或裝置。\n')


if __name__ == '__main__':
    main()
