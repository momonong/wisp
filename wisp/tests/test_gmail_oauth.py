import importlib.util
import io
import json
from contextlib import closing, redirect_stdout
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from pathlib import Path
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit


module = Path(__file__).resolve().parents[1] / 'extensions/core/gmail_oauth.py'
spec = importlib.util.spec_from_file_location('wisp_test_oauth', module)
oauth = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oauth)


class Boundary:
    def __init__(self):
        self.calls = []
        self.refuse_refresh = False

    def open(self, request, timeout):
        self.calls.append(request)
        if request.full_url == oauth.TOKEN_URL:
            if self.refuse_refresh:
                raise HTTPError(request.full_url, 400, 'denied', {}, io.BytesIO(b'{"error":"invalid_grant"}'))
            if parse_qs(request.data.decode()).get('grant_type') == ['authorization_code']:
                return io.BytesIO(json.dumps({'access_token':'fresh-fixture','refresh_token':'new-grant',
                    'scope':' '.join(oauth.SCOPES),'expires_in':3600}).encode())
            return io.BytesIO(b'{"access_token":"fresh-fixture","expires_in":3600}')
        return io.BytesIO(b'{"id":"response","threadId":"fixture"}')


class GmailOAuthTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.http = Boundary()
        self.client = oauth.GmailClient(self.home, opener=self.http)

    def client_file(self):
        self.client.client_path.write_text(json.dumps({'installed':{'client_id':'fixture', 'client_secret':'synthetic'}}))

    def token(self, minutes):
        self.client.token_path.parent.mkdir(parents=True, exist_ok=True)
        self.client.token_path.write_text(json.dumps({'client_id':'fixture','token':'old-fixture',
            'refresh_token':'refresh-fixture', 'scopes':list(oauth.SCOPES),
            'expiry':(datetime.now(timezone.utc)+timedelta(minutes=minutes)).isoformat()}))

    def test_state_shows_exact_profile_paths_and_status_never_uses_network(self):
        missing = self.client.status()
        self.assertEqual(missing['state'],'missing_client')
        self.assertEqual(Path(missing['client_path']), self.home/'google_client_secret.json')
        self.assertIn('gmail_oauth.py',missing['login_command'])
        self.client_file()
        self.assertEqual(self.client.status()['state'],'missing_token')
        self.token(-4)
        self.assertEqual(self.client.status()['state'],'expired_refreshable')
        self.assertEqual(self.http.calls,[])

    def test_refresh_persists_once_and_account_and_send_share_the_same_token(self):
        self.client_file()
        self.token(-3)
        self.client.request('GET','/users/me/profile')
        self.client.request('POST','/users/me/messages/send',{'threadId':'fixture','raw':'encoded'})
        self.assertEqual([request.get_method() for request in self.http.calls],['POST','GET','POST'])
        self.assertEqual([r.get_header('Authorization') for r in self.http.calls[1:]],['Bearer fresh-fixture']*2)
        self.assertIsNone(self.http.calls[0].get_header('Authorization'))
        self.assertEqual(json.loads(self.client.token_path.read_text())['token'],'fresh-fixture')
        self.assertEqual(oauth.GmailClient(self.home).status()['state'],'ready')

    def test_revoked_and_wrong_client_or_insufficient_scope_never_reach_gmail(self):
        self.client_file()
        self.token(-5)
        self.http.refuse_refresh = True
        with self.assertRaises(oauth.GmailRequestError) as attempted:
            self.client.request('GET','/users/me/profile')
        self.assertFalse(attempted.exception.dispatched)
        self.assertFalse(self.client.status()['ready'])
        self.assertEqual(len(self.http.calls),1)
        self.token(5)
        data=json.loads(self.client.token_path.read_text())
        for other in ({**data,'client_id':'other'}, {**data,'scopes':[oauth.SCOPES[0]]}):
            self.client.token_path.write_text(json.dumps(other))
            self.assertFalse(self.client.status()['ready'])
            with self.assertRaises(oauth.GmailRequestError):
                self.client.request('GET','/users/me/profile')
        self.assertEqual(len(self.http.calls),1)

    def test_only_google_endpoints_receive_credentials_and_no_send_retry(self):
        self.client_file()
        self.token(10)
        for path in ('https://example.invalid/users/me/profile','//example.invalid/path','/users/me/../other',
                     '/users/me/messages/send?access_token=other'):
            with self.assertRaises(ValueError):
                self.client.request('POST',path,{'raw':'x'})
        self.assertEqual(self.http.calls,[])
        def timeout(request, **kw):
            self.http.calls.append(request)
            raise TimeoutError('synthetic timeout')
        self.http.open = timeout
        with self.assertRaises(oauth.GmailRequestError) as attempted:
            self.client.request('POST','/users/me/messages/send',{'threadId':'fixture','raw':'encoded'})
        self.assertTrue(attempted.exception.dispatched)
        self.assertEqual(len(self.http.calls),1)
        self.assertEqual(urlsplit(self.http.calls[0].full_url).hostname,'gmail.googleapis.com')

    def test_consent_uses_loopback_state_pkce_and_only_the_requested_scopes(self):
        url = oauth.consent_url('fixture','http://127.0.0.1:31876/callback','private-state','v'*64)
        fields = parse_qs(urlsplit(url).query)
        self.assertEqual(urlsplit(url).hostname,'accounts.google.com')
        self.assertEqual(fields['state'],['private-state'])
        self.assertEqual(fields['code_challenge_method'],['S256'])
        self.assertNotIn('v'*64,url)
        self.assertEqual(set(fields['scope'][0].split()),set(oauth.SCOPES))
        self.assertEqual(fields['access_type'],['offline'])

    def test_browser_callback_rejects_wrong_state_then_exchanges_once(self):
        self.client_file()
        responses = []
        def visit(start):
            parsed = urlsplit(start)
            def get(path):
                with closing(HTTPConnection(parsed.hostname, parsed.port, timeout=5)) as conn:
                    conn.request('GET', path)
                    response = conn.getresponse()
                    response.read()
                    responses.append(response.status)
                    return response.getheader('Location')
            consent = urlsplit(get(parsed.path))
            fields = parse_qs(consent.query)
            self.assertEqual(consent.hostname,'accounts.google.com')
            callback = urlsplit(fields['redirect_uri'][0])
            get(callback.path + '?code=untrusted&state=wrong')
            get(callback.path + '?code=fixture-accepted&state=' + fields['state'][0])
        threads = []
        def launch(url):
            worker = Thread(target=visit, args=(url,), daemon=True)
            threads.append(worker)
            worker.start()
        with patch.object(oauth.webbrowser, 'open', side_effect=launch), redirect_stdout(io.StringIO()):
            oauth.login(self.client)
        threads[0].join(5)
        self.assertEqual(responses, [302,400,200])
        self.assertEqual(len(self.http.calls), 1)
        fields = parse_qs(self.http.calls[0].data.decode())
        self.assertEqual(fields['code'], ['fixture-accepted'])
        self.assertGreaterEqual(len(fields['code_verifier'][0]), 43)
        self.assertEqual(self.client.status()['state'], 'ready')

    def test_gmail_401_marks_only_the_rejected_access_grant_and_never_retries(self):
        self.client_file()
        self.token(10)
        def refused(request, timeout):
            self.http.calls.append(request)
            raise HTTPError(request.full_url, 401, 'denied', {}, io.BytesIO(b'{}'))
        self.http.open = refused
        with self.assertRaises(oauth.GmailRequestError):
            self.client.request('GET','/users/me/profile')
        self.assertEqual(self.client.status()['state'], 'reauthorize')
        self.assertEqual(len(self.http.calls), 1)
