"""Wisp profile-scoped Gmail OAuth. Run this file with 'login --hermes-home PATH' on the host."""
import argparse
import base64
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import stat
from ssl import SSLCertVerificationError
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request
import webbrowser


SCOPES = ('https://www.googleapis.com/auth/gmail.readonly', 'https://www.googleapis.com/auth/gmail.send')
TOKEN_URL = 'https://oauth2.googleapis.com/token'
GMAIL_URL = 'https://gmail.googleapis.com/gmail/v1'
READ_PATH = re.compile(r'/users/me/(?:profile|threads(?:/[A-Za-z0-9_-]+)?|messages/[A-Za-z0-9_-]+(?:/attachments/[A-Za-z0-9_-]+)?)')


class GmailRequestError(ValueError):
    def __init__(self, message, *, status_code=None, dispatched=False, reauthorize=False, retryable=False):
        super().__init__(message)
        self.status_code = status_code
        self.dispatched = dispatched
        self.reauthorize = reauthorize
        self.retryable = retryable


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def private_file(path):
    if any(p.is_symlink() for p in (path, *path.parents)):
        return 'unsafe'
    try:
        info = path.lstat()
    except FileNotFoundError:
        return 'missing'
    except OSError:
        return 'unsafe'
    if not stat.S_ISREG(info.st_mode) or (os.name == 'posix' and
            (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600)):
        return 'unsafe'
    return 'private'


def desktop_info(value):
    app = value.get('installed') if isinstance(value, dict) else None
    if not isinstance(app, dict) or not all(isinstance(app.get(k), str) and app[k].strip()
                                            for k in ('client_id','client_secret')):
        raise ValueError('請選擇從 Google Cloud 下載的桌面 OAuth 用戶端 JSON。')
    return app


def read_json(path, *, desktop_export=False):
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('請使用一般檔案。')
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    with os.fdopen(os.open(path, flags), 'rb') as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > 65536:
            raise ValueError('設定檔格式或大小異常。')
        if os.name == 'posix' and (info.st_uid != os.geteuid() or
                                   (not desktop_export and stat.S_IMODE(info.st_mode) != 0o600)):
            raise ValueError('Gmail 憑證須為目前使用者所有，權限為 0600。')
        raw = file.read(65537)
        if len(raw) > 65536:
            raise ValueError('設定檔過大。')
        try:
            value = json.loads(raw)
        except (UnicodeError, ValueError):
            raise ValueError('無法解析 Gmail 設定檔。') from None
        if not isinstance(value, dict):
            raise ValueError('設定檔需要 JSON 物件。')
        if desktop_export:
            desktop_info(value)
            if os.name == 'posix' and stat.S_IMODE(info.st_mode) != 0o600:
                os.fchmod(file.fileno(), 0o600)
        return value


def save_token(path, data):
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('請使用 Wisp profile 內的一般授權檔。')
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as tmp:
        name = Path(tmp.name)
        try:
            json.dump(data, tmp)
            tmp.flush()
            os.fsync(tmp.fileno())
        except BaseException:
            tmp.close()
            name.unlink(missing_ok=True)
            raise
    try:
        os.replace(name, path)
    finally:
        name.unlink(missing_ok=True)


@contextmanager
def token_lock(path):
    lock_path = path.parent/'token.lock'
    if any(p.is_symlink() for p in (lock_path, path, *path.parents)):
        raise ValueError('請使用 Wisp profile 內的一般授權檔。')
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with lock_path.open('a+b') as lock:
        if os.name == 'nt':
            import msvcrt
            if not lock.tell():
                lock.write(b'0')
                lock.flush()
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == 'nt':
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock, fcntl.LOCK_UN)


def expiry(seconds):
    if type(seconds) is not int or seconds <= 0:
        raise ValueError('Google 回傳的授權有效期無效。')
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()


def consent_url(client_id, redirect, state, verifier):
    digest = hashlib.sha256(verifier.encode('ascii')).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b'=').decode('ascii')
    return 'https://accounts.google.com/o/oauth2/v2/auth?' + urlencode({
        'client_id':client_id, 'redirect_uri':redirect, 'response_type':'code',
        'scope':' '.join(SCOPES), 'state':state, 'code_challenge':challenge,
        'code_challenge_method':'S256', 'access_type':'offline', 'prompt':'consent',
    })


class GmailClient:
    def __init__(self, profile_home, opener=None):
        self.home = Path(profile_home).resolve()
        self.client_path = self.home/'google_client_secret.json'
        self.token_path = self.home/'plugin-data/wisp-core/gmail/token.json'
        self.opener = opener or build_opener(NoRedirect())
        self._token = None

    def client_info(self):
        return desktop_info(read_json(self.client_path))

    def configure(self, source):
        document = read_json(Path(source).expanduser(), desktop_export=True)
        app = desktop_info(document)
        with token_lock(self.token_path):
            existing = private_file(self.client_path)
            if existing == 'missing':
                save_token(self.client_path, {'installed':app})
            elif existing == 'unsafe' or self.client_info() != app:
                raise ValueError('現有 Gmail 用戶端設定不同或權限異常，已保留既有設定。')

    def status(self):
        state, ready, message = self._state()
        return {'state':state, 'ready':ready, 'message':message, 'client_path':str(self.client_path),
                'token_path':str(self.token_path), 'login_command':shlex.join([
                    'python3',str(Path(__file__).resolve()),'login','--hermes-home',str(self.home)])}

    def _state(self):
        client_file = private_file(self.client_path)
        token_file = private_file(self.token_path)
        if client_file == 'unsafe':
            return 'unsafe_client', False, '請核對 Gmail 用戶端檔案擁有者、路徑與 0600 權限。'
        if token_file == 'unsafe':
            return 'unsafe_token', False, '請核對 Gmail 授權檔案擁有者、路徑與 0600 權限。'
        if client_file == 'missing':
            return 'missing_client', False, '缺少 Gmail OAuth 用戶端。請將 Google 桌面用戶端 JSON 放到下列路徑，再執行登入指令。'
        try:
            app = self.client_info()
        except (ValueError, OSError):
            return 'invalid_client', False, '無法讀取桌面 OAuth 用戶端。請檢查下列路徑的檔案與格式。'
        if token_file == 'missing':
            return 'missing_token', False, 'Gmail 尚未授權。請在後端終端執行登入指令。'
        try:
            token = read_json(self.token_path)
            if token.get('client_id') != app['client_id'] or token.get('reauthorization_required'):
                return 'reauthorize', False, 'Gmail 授權已撤銷或 OAuth 用戶端變更。請重新登入。'
            scopes = token.get('scopes')
            if not isinstance(scopes, list) or not set(SCOPES).issubset(scopes):
                return 'missing_scope', False, '缺少讀取 Gmail 或寄信權限。請重新登入授權。'
            end = datetime.fromisoformat(token['expiry'].replace('Z', '+00:00'))
            if end.tzinfo is None:
                end = end.replace(tzinfo=timezone.utc)
            if end <= datetime.now(timezone.utc) + timedelta(seconds=30):
                if token.get('refresh_token'):
                    return 'expired_refreshable', True, 'Gmail 存取權杖已過期。下次操作會更新授權，如更新失敗請重新登入。'
                return 'expired', False, 'Gmail 授權已過期，請在後端終端重新登入。'
            if not isinstance(token.get('token'), str) or not token['token'].strip():
                raise ValueError()
        except (ValueError, OSError, KeyError, AttributeError, TypeError):
            return 'invalid_token', False, '無法讀取 Gmail 授權資料。請檢查授權檔路徑並重新登入。'
        return 'ready', True, '已設定 Gmail 讀取與寄信授權。'

    def _exchange(self, fields):
        request = Request(TOKEN_URL, data=urlencode(fields).encode(), method='POST',
                          headers={'Content-Type':'application/x-www-form-urlencoded','Accept':'application/json'})
        try:
            with self.opener.open(request, timeout=20) as response:
                data = json.loads(response.read(65536))
            if (not isinstance(data, dict) or not isinstance(data.get('access_token'), str)
                    or not data['access_token'].strip()):
                raise ValueError()
            return data
        except HTTPError as error:
            with error:
                try:
                    reason = json.loads(error.read(8192)).get('error')
                except (ValueError, AttributeError):
                    reason = None
            raise GmailRequestError('Gmail 授權已撤銷，請重新登入。' if reason == 'invalid_grant'
                                    else 'Google OAuth 拒絕授權更新，請檢查 OAuth 設定。',
                                    status_code=error.code, reauthorize=reason in ('invalid_grant','invalid_client')) from None
        except (URLError, OSError, ValueError, HTTPException):
            raise GmailRequestError('無法完成 Google OAuth 連線，請檢查網路及授權狀態。') from None

    def access_token(self):
        if self._token is not None:
            return self._token
        state, ready, message = self._state()
        if not ready:
            raise GmailRequestError(message)
        with token_lock(self.token_path):
            state, ready, message = self._state()
            if not ready:
                raise GmailRequestError(message)
            token = read_json(self.token_path)
            if state == 'expired_refreshable':
                info = self.client_info()
                try:
                    data = self._exchange({'client_id':info['client_id'],'client_secret':info['client_secret'],
                        'refresh_token':token['refresh_token'],'grant_type':'refresh_token'})
                except GmailRequestError as error:
                    if error.reauthorize:
                        save_token(self.token_path, {**token,'reauthorization_required':True})
                    raise
                token.update(token=data['access_token'], expiry=expiry(data.get('expires_in')),
                             refresh_token=data.get('refresh_token') or token['refresh_token'])
                if 'scope' in data:
                    token['scopes'] = data['scope'].split()
                save_token(self.token_path, token)
                if not set(SCOPES).issubset(token['scopes']):
                    raise GmailRequestError('Google 回傳的 Gmail 權限不足，請重新登入。')
            # A single service action uses one credential for account verification and delivery.
            self._token = token['token']
        return self._token

    def request(self, method, relative, body=None):
        target = urlsplit(relative)
        read = method == 'GET' and READ_PATH.fullmatch(target.path) and body is None
        send = method == 'POST' and relative == '/users/me/messages/send' and isinstance(body, dict)
        if (not (read or send) or target.scheme or target.netloc or target.fragment
                or any(char.isspace() for char in relative)):
            raise GmailRequestError('Gmail 請求路徑不在已支援的操作範圍。')
        try:
            token = self.access_token()
        except GmailRequestError:
            raise
        except (ValueError, KeyError, OSError):
            raise GmailRequestError('無法讀取或更新 Wisp Gmail 授權檔。請檢查設定路徑與權限。') from None
        request = Request(GMAIL_URL + relative, method=method,
                          data=json.dumps(body).encode() if send else None,
                          headers={'Authorization':'Bearer '+token,'Content-Type':'application/json','Accept':'application/json'})
        # Only repeat idempotent Gmail reads with the same credential. A
        # timed-out or failed send can already be in Sent and is never repeated.
        attempts = 3 if read else 1
        for attempt in range(attempts):
            try:
                return self._request_once(request, token)
            except GmailRequestError as error:
                if (attempt + 1 == attempts or not error.retryable):
                    raise
                time.sleep(0.2 * (attempt + 1))

    def _request_once(self, request, token):
        try:
            with self.opener.open(request, timeout=25) as response:
                raw = response.read(12 * 1024 * 1024 + 1)
            if len(raw) > 12 * 1024 * 1024:
                raise GmailRequestError('Gmail 回應超過讀取上限，請縮小選取範圍。', dispatched=True)
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError()
            return data
        except HTTPError as error:
            with error:
                code = error.code
            if code == 401:
                # A concurrent OAuth login may have already replaced this grant.
                self._token = None
                try:
                    with token_lock(self.token_path):
                        current = read_json(self.token_path)
                        if current.get('token') == token:
                            save_token(self.token_path, {**current,'reauthorization_required':True})
                except (ValueError, OSError):
                    raise GmailRequestError('Gmail 拒絕這份授權。請檢查授權檔權限後重新登入。',
                                            status_code=code, dispatched=True) from None
            raise GmailRequestError(f'Gmail API 回應 HTTP {code}。', status_code=code, dispatched=True,
                                    retryable=code in (500, 502, 503, 504)) from None
        except GmailRequestError:
            raise
        except (OSError, HTTPException) as error:
            # Retrying an invalid certificate cannot succeed and risks hiding a
            # configuration error. The same rule also covers urllib wrapping it.
            reason = error.reason if isinstance(error, URLError) else error
            raise GmailRequestError('未能確認 Gmail API 回應。', dispatched=True,
                                    retryable=not isinstance(reason, SSLCertVerificationError)) from None
        except ValueError:
            raise GmailRequestError('未能確認 Gmail API 回應。', dispatched=True) from None


def login(client, *, launch_browser=True):
    info = client.client_info()
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    outcome = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass  # The callback URL contains the one-use authorization code.

        def do_GET(self):
            url = urlsplit(self.path)
            if self.headers.get('Host') != f'127.0.0.1:{self.server.server_port}':
                self.send_error(400)
                return
            if url.path == '/start':
                self.send_response(302)
                self.send_header('Location', consent_url(info['client_id'], redirect, state, verifier))
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                return
            fields = parse_qs(url.query)
            if url.path != '/callback' or fields.get('state') != [state]:
                self.send_error(400)
                return
            codes = fields.get('code', [])
            if 'error' in fields or len(codes) != 1 or not codes[0]:
                outcome['denied'] = True
            else:
                outcome['code'] = codes[0]
            self.send_response(200)
            self.send_header('Content-Type', 'text/plain; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write('請回到 Wisp 終端查看 Gmail 登入結果。'.encode())

    with HTTPServer(('127.0.0.1', 0), Callback) as server:
        redirect = f'http://127.0.0.1:{server.server_port}/callback'
        start = f'http://127.0.0.1:{server.server_port}/start'
        print('請在這台主機的瀏覽器開啟 ' + start, flush=True)
        if launch_browser:
            webbrowser.open(start)
        server.timeout = 1
        deadline = time.monotonic() + 240
        while not outcome and time.monotonic() < deadline:
            server.handle_request()
    if 'code' not in outcome:
        raise ValueError('Gmail 登入取消或逾時。可重新執行登入指令。')
    data = client._exchange({'client_id':info['client_id'], 'client_secret':info['client_secret'],
        'code':outcome['code'], 'code_verifier':verifier, 'redirect_uri':redirect, 'grant_type':'authorization_code'})
    scopes = data.get('scope', ' '.join(SCOPES)).split()
    if not set(SCOPES).issubset(scopes) or not data.get('refresh_token'):
        raise ValueError('Google 未授予必要的 Gmail 權限或離線更新權，請重新登入並核對同意畫面。')
    with token_lock(client.token_path):
        save_token(client.token_path, {'client_id':info['client_id'], 'token':data['access_token'],
            'refresh_token':data['refresh_token'], 'expiry':expiry(data.get('expires_in')), 'scopes':scopes})
    print('Gmail OAuth 已保存於 Wisp profile。')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('configure','login','status'))
    parser.add_argument('--hermes-home', type=Path, required=True)
    parser.add_argument('--no-browser', action='store_true')
    parser.add_argument('--client-file', type=Path, help='Google Cloud 下載的桌面用戶端 JSON')
    args = parser.parse_args()
    if (args.action == 'configure') != bool(args.client_file):
        parser.error('configure 需要 --client-file，其他動作不讀取匯入檔。')
    if not (args.hermes_home.expanduser()/'config.yaml').is_file():
        parser.error('請指定已安裝的 Wisp Hermes profile。')
    client = GmailClient(args.hermes_home.expanduser())
    try:
        if args.action == 'configure':
            client.configure(args.client_file)
            print('已匯入 Gmail 桌面用戶端。')
        elif args.action == 'login':
            login(client, launch_browser=not args.no_browser)
        else:
            print(json.dumps(client.status(), ensure_ascii=False, indent=2))
    except (ValueError, OSError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
