"""Native Linux app window and freedesktop.org shortcut for the Wisp gateway."""
from __future__ import annotations

import ctypes
import fcntl
import hashlib
import html
import http.client
import json
import os
from pathlib import Path
import re
import select
import shutil
import socket
import stat
import struct
import subprocess
import tempfile
import time

if __package__:
    from .profile_migration import directory_lock, read_small, sync_directory
else:
    from profile_migration import directory_lock, read_small, sync_directory


GATEWAY_HOST = '127.0.0.1'
GATEWAY_PORT = 18766
GATEWAY_ORIGIN = f'http://{GATEWAY_HOST}:{GATEWAY_PORT}'
GATEWAY_UNIT = 'wisp-gateway.service'
WM_CLASS = 'wisp'
START_TIMEOUT = 30
CONTROL_TIMEOUT = 2
BOOTSTRAP_TIMEOUT = 15
BOOTSTRAP_MAX_AGE = 60
IN_CLOSE_NOWRITE = 0x00000010
LAUNCH_LINK = re.compile(re.escape(GATEWAY_ORIGIN) + r'/webapp/launch#ticket=[A-Za-z0-9_-]{43}')
# Only these exact Wisp assets may be replaced without touching a custom icon.
PREVIOUS_DESKTOP_ICON_SHA256 = 'f1ae13d0f0f682eec3239db551fac340c5cb9c5029ac8f53d3a3fa504d224e53'
PORTRAIT_ICON_SHA256 = '43b46cffc819baa3df098d2234139e56b40ada540150d4d541bec99d64cd0493'
RIBBON_ICON_SHA256 = '667ff6ce2591c7bbe143d1f4fcea9cdb6a4d434ba4a8e32f404af3dbc6409822'


def systemctl(*args):
    try:
        result = subprocess.run(['systemctl', '--user', *args, GATEWAY_UNIT],
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError('無法連上使用者層 systemd。請從 Ubuntu 桌面登入後再試。') from None
    if result.returncode:
        raise ValueError(f'無法操作 {GATEWAY_UNIT}。請檢查使用者層 systemd 服務狀態。')
    return result.stdout


def gateway_unit_state():
    values = dict(line.split('=', 1) for line in
                  systemctl('show', '--property=LoadState,ActiveState,MainPID').splitlines() if '=' in line)
    if values.get('LoadState') != 'loaded':
        raise ValueError(f'找不到已設定的 {GATEWAY_UNIT}。可執行 wisp open 使用原入口。')
    pid = values.get('MainPID', '0')
    return values.get('ActiveState'), int(pid) if pid.isascii() and pid.isdecimal() else 0


def gateway_health():
    connection = http.client.HTTPConnection(GATEWAY_HOST, GATEWAY_PORT, timeout=2)
    try:
        connection.request('GET', '/api/health')
        response = connection.getresponse()
        if response.status == 200:
            result = json.loads(response.read(8192))
            return isinstance(result, dict) and result.get('ok') is True
    except (OSError, ValueError, http.client.HTTPException):
        pass
    finally:
        connection.close()
    return False


def control_path(home):
    socket_path = home / 'gateway.sock'
    if os.path.lexists(socket_path):
        return socket_path
    # Hermes publishes a private pointer when the profile path cannot hold a Unix socket.
    target = Path(read_small(home / 'gateway.sock.path').decode('utf-8-sig').strip())
    profile_id = hashlib.sha256(os.fsencode(home)).hexdigest()[:16]
    if (not target.is_absolute() or target.name != 'control.sock'
            or target.parent.name != f'hermes-gw-{profile_id}'):
        raise ValueError('Wisp profile 的 Hermes 控制 socket 路徑無效。')
    return target


def gateway_control(home, pid, verb):
    # This is Hermes's local control protocol. Verify the actual peer against the
    # configured systemd unit before asking it for a one-use browser ticket.
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
        peer.settimeout(CONTROL_TIMEOUT)
        peer.connect(str(control_path(home)))
        credentials = peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('3i'))
        if struct.unpack('3i', credentials)[:2] != (pid, os.getuid()):
            raise ValueError('Wisp profile 的 Hermes 控制 socket 與 systemd 程序不符。')
        request = {'protocol': 1, 'id': 1, 'verb': verb, 'params': {}}
        peer.sendall(json.dumps(request).encode() + b'\n')
        with peer.makefile('rb') as stream:
            line = stream.readline(65537)
    try:
        if len(line) <= 65536 and line.endswith(b'\n'):
            response = json.loads(line)
            if (isinstance(response, dict) and response.get('protocol') == 1
                    and response.get('id') == 1 and response.get('ok') is True):
                if isinstance(response.get('result'), dict):
                    return response['result']
    except ValueError:
        pass
    raise ValueError('Hermes 拒絕 Wisp 的本機啟動要求。請檢查 gateway 與 Webapp 版本。')


def ready_gateway(home):
    state, pid = gateway_unit_state()
    if state not in ('active', 'activating', 'reloading'):
        systemctl('start')
    deadline = time.monotonic() + START_TIMEOUT
    while True:
        if state == 'active' and pid > 0 and gateway_health():
            try:
                status = gateway_control(home, pid, 'webapp-status')
            except OSError:
                pass  # The control socket may appear just after the HTTP listener.
            else:
                if status.get('state') == 'serving':
                    if status.get('url') != GATEWAY_ORIGIN:
                        raise ValueError(f'Wisp gateway 必須使用 {GATEWAY_ORIGIN}。')
                    return pid
                if status.get('state') not in ('starting', 'serving'):
                    raise ValueError('Hermes Webapp 未就緒。請檢查 gateway 設定與 Webapp 成品。')
        if time.monotonic() >= deadline:
            raise ValueError(f'{GATEWAY_UNIT} 未在 {GATEWAY_ORIGIN} 就緒。請檢查服務狀態。')
        time.sleep(.2)
        state, pid = gateway_unit_state()


def open_app(config, native_desktop, *, native_only=False):
    if not os.environ.get('DISPLAY'):
        raise ValueError('請從 Ubuntu 桌面工作階段開啟 Wisp。')
    home = Path(config['hermes_home']).resolve()
    pid = ready_gateway(home)
    if native_only or config.get('desktop'):
        return native_desktop(config)
    try:
        launch = gateway_control(home, pid, 'webapp-launch')
    except OSError:
        raise ValueError('無法從 Hermes 取得本機登入票券。請檢查 gateway 狀態後再開啟 Wisp。') from None
    if launch.get('sign_in') is True:
        raise ValueError('遠端 Webapp 已啟用登入。請先為此 Wisp profile 設定原生 Wisp 桌面。')
    url = launch.get('url')
    if launch.get('private') is not False or not isinstance(url, str) or not LAUNCH_LINK.fullmatch(url):
        raise ValueError('Hermes 未提供安全的本機登入連結。請檢查 Webapp 的本機驗證設定。')

    browser = next((path for name in ('google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser')
                    if (path := shutil.which(name))), None)
    if browser is None:
        raise ValueError('請安裝 Google Chrome 或 Chromium 後再開啟 Wisp。')
    profile_id = hashlib.sha256(os.fsencode(home)).hexdigest()[:16]
    snap = Path('/snap/bin/chromium')
    if browser in (str(snap), '/usr/bin/chromium-browser') and snap.exists():
        browser = str(snap)
        root = Path.home() / 'snap/chromium/common/wisp-app'
        private_directory(root)
    else:
        root = desktop_state_root(user_data_home())
    data = root / 'chromium-app' / profile_id
    private_directory(data)

    return launch_browser(browser, data, url)


def launch_browser(browser, data, url):
    handoffs = data / 'launches'
    private_directory(handoffs)
    cutoff = time.time() - BOOTSTRAP_MAX_AGE
    for expired in handoffs.glob('launch-*.html'):
        try:
            info = expired.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_mtime < cutoff:
            expired.unlink(missing_ok=True)

    fd, filename = tempfile.mkstemp(prefix='launch-', suffix='.html', dir=handoffs)
    page = Path(filename)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write('<!doctype html><meta charset="utf-8"><title>Wisp</title>'
                         '<meta name="referrer" content="no-referrer">'
                         '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'">'
                         f'<meta http-equiv="refresh" content="0;url={html.escape(url, quote=True)}">')
        wait_for_bootstrap(browser, data, page)
    finally:
        page.unlink(missing_ok=True)
    return 0


def wait_for_bootstrap(browser, data, page):
    # Watch before spawning so a fast cold read or warm singleton handoff
    # cannot outpace cleanup. Only the owner can open the ticket-bearing file.
    libc = ctypes.CDLL(None, use_errno=True)
    watcher = libc.inotify_init1(os.O_CLOEXEC)
    if watcher < 0:
        raise ValueError('無法監看 Wisp 私人登入頁。')
    try:
        if libc.inotify_add_watch(watcher, os.fsencode(page), IN_CLOSE_NOWRITE) < 0:
            raise ValueError('無法監看 Wisp 私人登入頁。')
        open_bootstrap(browser, data, page, watcher)
    finally:
        os.close(watcher)


def open_bootstrap(browser, data, page, watcher):
    # Chromium's native Wayland app_id is URL-derived. Ubuntu's XWayland
    # honors --class so GNOME can associate this window with wisp.desktop.
    env = dict(os.environ, CHROME_DESKTOP='wisp.desktop')
    process = subprocess.Popen(
        [browser, f'--app={page.as_uri()}', f'--class={WM_CLASS}', f'--user-data-dir={data}',
         '--ozone-platform=x11', '--no-first-run', '--no-default-browser-check',
         '--disable-background-mode', '--no-proxy-server'],
        env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    events = select.poll()
    events.register(watcher, select.POLLIN)
    deadline = time.monotonic() + BOOTSTRAP_TIMEOUT
    while time.monotonic() < deadline:
        if code := process.poll():
            raise ValueError(f'無法開啟 Wisp 應用程式視窗（{code}）。')
        if events.poll(100):
            return
    raise ValueError('瀏覽器未讀取 Wisp 私人登入頁。請從 Ubuntu 桌面重新開啟 Wisp。')


def desktop_exec(path):
    value = str(path)
    if any(ord(character) < 32 for character in value):
        raise ValueError('Wisp 命令路徑含有無法加入桌面捷徑的控制字元。')
    quoted = re.sub(r'(["`$\\])', r'\\\1', value.replace('%', '%%'))
    # Desktop-entry string escaping is decoded before Exec argument quoting.
    return '"' + quoted.replace('\\', '\\\\') + '"'


def private_directory(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError(f'Wisp 資料目錄必須是目前使用者專用的實體目錄：{path}')


def desktop_file(path):
    try:
        return read_small(path)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        raise ValueError(f'已保留同名捷徑或圖示：{path}') from None


def existing_desktop_file(path, expected):
    contents = desktop_file(path)
    if contents is None:
        return False
    if contents != expected:
        raise ValueError(f'已保留同名捷徑或圖示：{path}')
    return True


def publish_desktop_file(path, data, *, mode=0o644, replace_expected=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, staged = tempfile.mkstemp(prefix='.wisp-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as file:
            file.write(data)
            file.flush()
            os.fchmod(file.fileno(), mode)
            os.fsync(file.fileno())
        if replace_expected is not None:
            if not existing_desktop_file(path, replace_expected):
                raise ValueError(f'桌面捷徑已變動，已停止更新：{path}')
            os.replace(staged, path)
        else:
            try:
                os.link(staged, path)
            except FileExistsError:
                existing_desktop_file(path, data)
        sync_directory(path.parent)
    finally:
        Path(staged).unlink(missing_ok=True)


def legacy_desktop_entry(command):
    return ('[Desktop Entry]\nType=Application\nName=Wisp\nGenericName=Wisp via Hermes Desktop\n'
            'Comment=Open the existing Wisp profile in official Hermes Desktop\n'
            f'Exec={command} desktop\nTryExec={command}\n'
            f'Icon={Path.home() / ".local/share/icons/wisp-hermes.png"}\nTerminal=false\nCategories=Utility;\n'
            'StartupNotify=true\nStartupWMClass=hermes\n').encode()


def user_data_home():
    root = Path(os.environ.get('XDG_DATA_HOME', ''))
    return root if root.is_absolute() else Path.home() / '.local/share'


def desktop_state_root(data_home):
    root = data_home / 'wisp-desktop'
    private_directory(root)
    return root


def install_desktop():
    command = Path(os.environ.get('WISP_COMMAND', ''))
    if not command.is_absolute() or not os.access(command, os.X_OK) or not command.is_file():
        raise ValueError('請用安裝的 wisp 命令執行 install-desktop。')
    data_root = user_data_home()
    desktop = data_root / 'applications/wisp.desktop'
    icon = data_root / 'icons/hicolor/512x512/apps/wisp.png'
    asset_dir = Path(__file__).resolve().parent
    icon_source = asset_dir / 'wisp-icon-512.png'
    if not icon_source.exists():
        icon_source = asset_dir / 'pwa/wisp-icon-512.png'
    # GIO checks the first Exec word before expanding field codes. env keeps
    # an embedded percent in the actual command path out of that early check.
    def entry_for(argument):
        return ('[Desktop Entry]\nType=Application\nName=Wisp\n'
                f'Exec=/usr/bin/env {desktop_exec(command)}{argument}\nIcon=wisp\nStartupWMClass={WM_CLASS}\n'
                'Terminal=false\nCategories=Utility;\n').encode()

    entry = entry_for(' native-app')
    previous_entry = entry_for('')
    icon_data = icon_source.read_bytes()
    desktop.parent.mkdir(parents=True, exist_ok=True)
    with directory_lock(desktop.parent, fcntl.LOCK_EX):
        current_icon = desktop_file(icon)
        if (current_icon not in (None, icon_data)
                and hashlib.sha256(current_icon).hexdigest() not in (PREVIOUS_DESKTOP_ICON_SHA256, RIBBON_ICON_SHA256, PORTRAIT_ICON_SHA256)):
            raise ValueError(f'已保留同名捷徑或圖示：{icon}')
        # Reject a symlinked destination directory before publishing or syncing the icon.
        if current_icon != icon_data and icon.parent.is_symlink():
            raise ValueError(f'已保留同名捷徑或圖示：{icon.parent}')
        current = desktop_file(desktop)
        legacy = current is not None and current == legacy_desktop_entry(command)
        if current not in (None, entry, previous_entry) and not legacy:
            raise ValueError(f'已保留同名捷徑或圖示：{desktop}')
        if legacy:
            backup = desktop_state_root(data_root) / 'backups/wisp.desktop.hermes'
            private_directory(backup.parent)
            if not existing_desktop_file(backup, current):
                publish_desktop_file(backup, current, mode=0o600)
        if current_icon != icon_data:
            publish_desktop_file(icon, icon_data, replace_expected=current_icon)
        if current != entry:
            publish_desktop_file(desktop, entry, replace_expected=current)
    print(f'Wisp 桌面捷徑已安裝：{desktop}')
    return 0
