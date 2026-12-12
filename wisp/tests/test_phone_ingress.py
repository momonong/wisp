import sys, tempfile, threading, socket, subprocess, http.client, os, time, secrets
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
repo=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(repo/'wisp/deploy'))
from phone_pairing import app
from phone_devices import Devices,encode
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import ec
import uvicorn
import json
import unittest
import shutil
from base64 import b64encode
def port():
    with socket.socket() as s:
        s.bind(('127.0.0.1',0))
        return s.getsockname()[1]
class Web(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'isolated workspace upstream')
    def log_message(self,*args): pass

@unittest.skipUnless(shutil.which('caddy'), 'Caddy unavailable')
class PhoneIngressTest(unittest.TestCase):
    def test_browser_mobile_and_workspace_upgrade(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);db=Devices(root/'phone.db');db.initialize()
            userpass=secrets.token_urlsafe(24)
            hashed=subprocess.run(['caddy','hash-password','--algorithm','bcrypt','--bcrypt-cost','4'],input=userpass,text=True,capture_output=True,check=True).stdout.strip()
            (root/'users').write_text('website '+hashed+'\n')
            upstream=ThreadingHTTPServer(('127.0.0.1',0), Web)
            threading.Thread(target=upstream.serve_forever,daemon=True).start()
            api_port, test_port=port(),port()
            server=uvicorn.Server(uvicorn.Config(app(db),host='127.0.0.1',port=api_port,access_log=False,log_level='error'))
            verifier = threading.Thread(target=server.run, daemon=True)
            verifier.start()
            body=(repo/'wisp/deploy/wisp-path.caddy').read_text().replace('/etc/caddy/secrets/wisp.users',str(root/'users')).replace(':18767',':'+str(upstream.server_port)).replace(':19874',':'+str(api_port))
            (root/'Caddyfile').write_text('{\n admin off\n auto_https off\n}\nhttp://:'+str(test_port)+' {\n bind 127.0.0.1\n'+body+'\n}\n')
            env=dict(os.environ,XDG_CONFIG_HOME=td,XDG_DATA_HOME=td)
            validate=subprocess.run(['caddy','validate','--config',str(root/'Caddyfile')],capture_output=True,env=env)
            if validate.returncode: raise ValueError(validate.stderr.decode()[-700:])
            proc=subprocess.Popen(['caddy','run','--config',str(root/'Caddyfile')],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=env)
            def request(path, code, *, data=None, headers=None):
                c=http.client.HTTPConnection('127.0.0.1',test_port,timeout=4)
                try:
                    c.request('POST' if data is not None else 'GET',path,json.dumps(data) if data is not None else None,
                              {'Host':'momonong.me','Origin':'https://momonong.me','X-Forwarded-Proto':'https','Content-Type':'application/json',**(headers or {})})
                    r=c.getresponse(); b=r.read()
                    if r.status!=code: raise AssertionError((path,code,r.status))
                    if path=="/wisp/" and code==200: assert b==b"isolated workspace upstream"
                    if code==401: assert "Basic" in r.getheader("WWW-Authenticate", "")
                    return b
                finally: c.close()
            try:
                for i in range(100):
                    try: request('/wisp/',401);break
                    except OSError: time.sleep(.03)
                else: raise RuntimeError('caddy failed to start')
                request('/wisp/',200,headers={'Authorization':'Basic '+b64encode(('website:'+userpass).encode()).decode()})
                request('/wisp/',403,headers={'Cookie':'__Secure-wisp_phone=expired'})
                request('/wisp-phone/check',404)
                request('/wisp-phone/approve',404,data={})
                key=ec.generate_private_key(ec.SECP256R1()); public=encode(key.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo))
                pending=json.loads(request('/wisp-phone/begin',200,data={'public':public}))
                db.approve(pending['code'])
                challenge=json.loads(request('/wisp-phone/begin',200,data={'public':public}))['challenge']
                sig=key.sign(db.signed_message(challenge,pending['device']),ec.ECDSA(hashes.SHA256()))
                ticket=json.loads(request('/wisp-phone/prove',200,data={'signature':encode(sig),'challenge':challenge}))
                mobile={'Cookie':'__Secure-wisp_phone='+ticket['edge']}
                request('/wisp/',200,headers=mobile)
                socket_headers = {'Upgrade':'websocket','Connection':'Upgrade','Sec-WebSocket-Version':'13',
                                  'Sec-WebSocket-Key':b64encode(secrets.token_bytes(16)).decode()}
                request('/wisp/socket-fixture', 200, headers={**socket_headers,**mobile})
                db.revoke(pending['device'])
                request('/wisp/',403,headers=mobile)
                request('/wisp/',401)
                self.assertIsNone(proc.poll())
            finally:
                proc.terminate()
                proc.wait(timeout=5)
                server.should_exit = True
                verifier.join(timeout=5)
                upstream.shutdown()
                upstream.server_close()

if __name__ == '__main__':
    unittest.main()
