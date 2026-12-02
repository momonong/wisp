#!/usr/bin/env python3
"""Check the running Wisp Web Access sign-in before starting a private Tailscale Serve route."""
import argparse
import hashlib
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlsplit


def address(value, *, paths=('', '/')):
    if not value or not value.isascii() or any(char.isspace() for char in value) or '\\' in value:
        raise ValueError('請輸入完整、無空格的位址。')
    parts = urlsplit(value)
    if (not parts.hostname or parts.username is not None or parts.password is not None
            or parts.path not in paths or '?' in value or '#' in value or parts.port == 0):
        raise ValueError('位址含不支援的路徑、憑證、查詢或片段。')
    return parts


def origin_url(value):
    return https_origin(address(value))


def public_url(value):
    parts = address(value, paths=('', '/', '/wisp', '/wisp/'))
    return https_origin(parts) + parts.path.rstrip('/')


def https_origin(parts):
    host = parts.hostname
    label = r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
    if (parts.scheme != 'https' or len(host) > 253 or not re.fullmatch(rf'{label}(?:\.{label})+', host)
            or host.rsplit('.', 1)[1].isdigit() or host.endswith('.localhost')):
        raise ValueError('外部 origin 需要確切的 HTTPS DNS 名稱。')
    port = '' if parts.port in (None, 443) else ':' + str(parts.port)
    return 'https://' + host + port


def backend_url(value):
    parts = address(value)
    ip = ipaddress.ip_address(parts.hostname)
    if parts.scheme != 'http' or not ip.is_loopback or not parts.port:
        raise ValueError('Wisp 上游必須為包含連接埠的 HTTP loopback IP。')
    host = f'[{ip}]' if ip.version == 6 else str(ip)
    return f'http://{host}:{parts.port}'


def command(argv):
    result = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, encoding='utf-8',
                            errors='replace', timeout=30)
    if result.returncode:
        # Some clients print login links or detailed network/account data in their error output.
        raise ValueError(f'{Path(argv[0]).name} 退出碼 {result.returncode}。請查本機服務狀態與登入。')
    return result.stdout.strip()


def verify_gateway(origin, backend, status, listeners, gated, launch, protected):
    if status.splitlines() != ['Serving at ' + backend]:
        raise ValueError('Wisp profile 正在服務的位址與指定上游不一致。')
    port = urlsplit(backend).port
    binds = [row.split()[3] for row in listeners.splitlines() if row.startswith('LISTEN ') and len(row.split()) >= 4]
    bound = [backend_url('http://' + value) for value in binds]
    if backend not in bound or any(urlsplit(value).port != port for value in bound):
        raise ValueError('找不到此連接埠的專用 loopback listener。')
    if gated is not True or protected not in (401, 403):
        raise ValueError('須先在 Wisp 的 Web Access 設定自有 HTTPS URL、登入方式，並讓 gateway 載入設定。')
    prefix = 'Open the Webapp and sign in with your dashboard account: '
    links = [line[len(prefix):] for line in launch.splitlines() if line.startswith(prefix)]
    if len(links) != 1 or public_url(links[0]) != origin:
        raise ValueError('運行中 Wisp 的登入網址與指定的 HTTPS 網址不符。')


def http_probe(backend, path, *, health=False):
    parts = urlsplit(backend)
    conn = http.client.HTTPConnection(parts.hostname, parts.port, timeout=5)
    try:
        conn.request('GET', path, headers={'Accept':'application/json'})
        response = conn.getresponse()
        if health:
            if response.status != 200:
                raise ValueError('本機上游未回應 Wisp Webapp 健康檢查。')
            data = json.loads(response.read(16384))
            return isinstance(data, dict) and data.get('ok') is True and data.get('auth_required') is True
        return response.status
    finally:
        conn.close()


def check(origin, backend, wisp, ss):
    status = command([*wisp, 'status'])
    port = urlsplit(backend).port
    listeners = command([*ss, '-H', '-ltn', f'sport = :{port}'])
    gated = http_probe(backend, '/api/health', health=True)
    if not gated:
        raise ValueError('Wisp 仍在本機模式。請在桌面的 Web Access 登記此 HTTPS origin、完成登入並套用設定。')
    protected = http_probe(backend, '/api/plugins/wisp-core/tasks?session_id=wisp-private-access-check')
    launch = command([*wisp, 'webapp', '--no-open'])
    verify_gateway(origin, backend, status, listeners, gated, launch, protected)


def route_present(origin, backend, state, config):
    host = urlsplit(origin).hostname
    if config is None:
        config = {}
    if not isinstance(state, dict) or not isinstance(config, dict) or not isinstance(state.get('Self'), dict):
        raise ValueError('無法確認 Tailscale 裝置與 Serve 狀態。')
    if (state.get('BackendState') != 'Running' or not host.endswith('.ts.net')
            or origin != 'https://' + host or state.get('Self', {}).get('DNSName', '').rstrip('.').lower() != host):
        raise ValueError('請登入此機 Tailscale，並使用這台裝置的 HTTPS MagicDNS 名稱與預設 443 埠。')
    key = host + ':443'
    for view in [config, *(config.get('Foreground') or {}).values()]:
        if (view.get('AllowFunnel') or {}).get(key):
            raise ValueError('此位址已啟用 Funnel，無法提供私人 Serve；請先由管理者檢查。')
        if view is not config and ('443' in (view.get('TCP') or {}) or key in (view.get('Web') or {})):
            raise ValueError('443 已由前景 Serve 工作使用。')
    tcp = (config.get('TCP') or {}).get('443')
    web = {k:v for k,v in (config.get('Web') or {}).items() if k.endswith(':443')}
    if tcp is None and not web:
        return False
    if tcp == {'HTTPS':True} and web == {key:{'Handlers':{'/':{'Proxy':backend}}}}:
        return True
    raise ValueError('443 已有其他 Serve 設定；請保留原設定並檢查路由。')


def configure_profile(origin, backend, home):
    """Runs in the active Hermes installation, using its profile-specific Web Access registration."""
    from gateway.webapp_listener import webapp_settings
    from hermes_cli import webapp_access

    if webapp_access.gateway_home().resolve() != home.resolve():
        raise ValueError('Web Access 指向不同的 gateway profile。')
    settings = webapp_settings(home)
    local = urlsplit(backend)
    if (not settings.enabled or settings.host != local.hostname or settings.port != local.port
            or settings.public_url and public_url(settings.public_url) != origin):
        raise ValueError('Wisp profile 的綁定或既有 HTTPS 網址與要求不同。')
    if not webapp_access.nous_signed_in():
        raise ValueError('請先在此 Wisp profile 的 Providers 完成 Nous 帳號登入，再執行 configure。')
    host, port, pinned, callback = webapp_access.plan('public', origin)
    if host != local.hostname or (port or settings.port) != local.port or pinned != origin or callback != origin + '/auth/callback':
        raise ValueError('Hermes 的 Web Access 規劃與指定 origin 或監聽位址不符。')
    webapp_access.register(callback)
    webapp_access.serve(host, pinned, port)
    unit = 'hermes-gateway-' + hashlib.sha256(os.fsencode(home.resolve())).hexdigest()[:8] + '.service'
    print(f'已登記登入回呼及 HTTPS origin。確認此 Wisp 沒有執行中任務後，執行 systemctl --user restart {unit}')


def configure(origin, backend, interpreter):
    from launcher import config_path, engine_env, load_config

    config = load_config(config_path())
    home = Path(config['hermes_home'])
    if not interpreter:
        sites = sorted(home.glob('installs/*/environments/*/venv/lib/python*/site-packages/fastapi/__init__.py'))
        if len(sites) != 1:
            raise ValueError('請以 --hermes-python 指定此 Wisp 使用的 Hermes 環境內的 Python。')
        interpreter = sites[0].parents[4] / 'bin/python'
    env = engine_env(config)
    result = subprocess.run([interpreter, '-IB', str(Path(__file__).resolve()), '_configure', origin, backend, str(home)],
                            env=env, timeout=90)
    return result.returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('plan', 'configure', 'check', 'serve', 'stop'))
    parser.add_argument('--origin', required=True, help='Private HTTPS address configured in Hermes Web Access')
    parser.add_argument('--upstream', default='http://127.0.0.1:18769')
    parser.add_argument('--wsl', metavar='DISTRO', help='Check this WSL backend from native Windows')
    parser.add_argument('--wisp', help='Wisp launcher in the backend OS')
    parser.add_argument('--tailscale', default='tailscale', help='Tailscale CLI on the same host as this command')
    parser.add_argument('--hermes-python', type=Path, help='Installed Hermes interpreter for configure')
    args = parser.parse_args()
    try:
        parse_url = origin_url if args.action in ('serve', 'stop') else public_url
        origin, backend = parse_url(args.origin), backend_url(args.upstream)
        if args.action == 'plan':
            print(f'Web Access → Use your own URL → {origin}\n'
                  f'回呼 {origin}/auth/callback\n本機 listener {backend}，啟用帳號登入後執行 check。')
            return 0
        if args.action == 'configure':
            if args.wsl or os.name == 'nt':
                raise ValueError('請在 Wisp 後端的 Ubuntu 終端執行 configure。')
            return configure(origin, backend, args.hermes_python)
        if os.name == 'nt' and not args.wsl:
            raise ValueError('Windows 上請用 --wsl 指定 Wisp 後端的發行版。')
        if args.wsl and not re.fullmatch(r'[\w. -]+', args.wsl):
            raise ValueError('無效的 WSL 發行版名稱。')
        prefix = ['wsl.exe', '-d', args.wsl, '--cd', '~', '--exec'] if args.wsl else []
        wisp = args.wisp or ('.local/bin/wisp' if args.wsl else str(Path.home()/'.local/bin/wisp'))
        if args.action != 'stop':
            check(origin, backend, [*prefix, wisp], [*prefix, 'ss'])
            print(f'已驗證 {backend} 的 loopback 綁定、Webapp 登入及 {origin}。')
        if args.action == 'check':
            return 0
        cli = args.tailscale
        state = json.loads(command([cli, 'status', '--json']))
        def present():
            return route_present(origin, backend, state, json.loads(command([cli, 'serve', 'status', '--json'])))
        already = present()
        wanted = args.action == 'serve'
        if wanted != already:
            flags = ['--bg', '--https=443', backend] if wanted else ['--https=443', 'off']
            command([cli, 'serve', *flags])
            if present() != wanted:
                raise ValueError('Serve 回報與要求不符，請在本機檢查路由。')
        print(('私人 Serve 已連至 ' + origin) if wanted else '此 Wisp Serve 路由已停用。')
        return 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired, http.client.HTTPException) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    if len(sys.argv) == 5 and sys.argv[1] == '_configure':
        try:
            configure_profile(public_url(sys.argv[2]), backend_url(sys.argv[3]), Path(sys.argv[4]))
        except (ValueError, OSError, RuntimeError) as exc:
            # Portal errors can include provider response text. Print only known local guidance.
            print(str(exc) if isinstance(exc, ValueError) else 'Hermes 未能登記此登入回呼，請在本機核對登入與設定。', file=sys.stderr)
            sys.exit(1)
    else:
        sys.exit(main())
