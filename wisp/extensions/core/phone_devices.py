"""Device-bound Wisp login. Enrollment approval and revocation are local operations."""
import base64
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import secrets
import sqlite3
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec


class Denied(ValueError):
    pass


def digest(value):
    return hashlib.sha256(value.encode('ascii')).hexdigest()


def encode(value):
    return base64.urlsafe_b64encode(value).decode().rstrip('=')


def decode(value, limit):
    if not isinstance(value, str) or not 0 < len(value) <= limit:
        raise Denied()
    try:
        raw = base64.b64decode(value + '=' * (-len(value) % 4), altchars=b'-_', validate=True)
    except (ValueError, UnicodeError):
        raise Denied() from None
    if encode(raw) != value:
        raise Denied()
    return raw


@contextmanager
def transaction(path, *, write=True):
    path = Path(path)
    if not path.is_absolute() or path.parent.stat().st_uid != os.geteuid() or path.parent.stat().st_mode & 0o077:
        raise PermissionError('Private Wisp phone directory required')
    if path.is_symlink():
        raise PermissionError('Unexpected phone database symlink')
    flags = os.O_CREAT | os.O_RDWR if write else os.O_RDONLY
    fd = os.open(path, flags | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise PermissionError('Private Wisp phone database required')
    finally:
        os.close(fd)
    database = path if write else path.as_uri() + '?mode=ro'
    con = sqlite3.connect(database, uri=not write, timeout=5, isolation_level=None)
    con.row_factory = sqlite3.Row
    try:
        con.execute('PRAGMA foreign_keys=ON')
        con.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        yield con
        con.commit()
    finally:
        con.close()


class Devices:
    def __init__(self, path, clock=time.time):
        self.path = path
        self.clock = clock

    def initialize(self):
        with transaction(self.path) as con:
            con.execute("""CREATE TABLE IF NOT EXISTS device
                (id TEXT PRIMARY KEY, spki BLOB NOT NULL, code TEXT UNIQUE, expires INTEGER, approved INTEGER)""")
            con.execute("""CREATE TABLE IF NOT EXISTS proof
                (nonce TEXT PRIMARY KEY, device TEXT NOT NULL REFERENCES device(id) ON DELETE CASCADE,
                 expires INTEGER NOT NULL)""")
            con.execute("""CREATE TABLE IF NOT EXISTS ticket
                (hash TEXT PRIMARY KEY, kind TEXT NOT NULL, device TEXT NOT NULL REFERENCES device(id) ON DELETE CASCADE,
                 expires INTEGER NOT NULL)""")
            con.execute('CREATE INDEX IF NOT EXISTS ticket_expiry ON ticket(expires)')

    def begin(self, public):
        raw = decode(public, 160)
        try:
            key = serialization.load_der_public_key(raw)
        except ValueError:
            raise Denied() from None
        if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
            raise Denied()
        if raw != key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo):
            raise Denied()
        device = hashlib.sha256(raw).hexdigest()
        now = int(self.clock())
        with transaction(self.path) as con:
            con.execute('DELETE FROM device WHERE approved IS NULL AND expires<=?', (now,))
            con.execute('DELETE FROM proof WHERE expires<=?', (now,))
            con.execute('DELETE FROM ticket WHERE expires<=?', (now,))
            row = con.execute('SELECT * FROM device WHERE id=?', (device,)).fetchone()
            if row is None:
                if con.execute('SELECT count(*) FROM device WHERE approved IS NULL').fetchone()[0] >= 64:
                    raise Denied()
                code = secrets.token_hex(5).upper()
                con.execute('INSERT INTO device VALUES (?,?,?,?,NULL)', (device, raw, code, now + 600))
                return {'code': code, 'device': device}
            if row['approved'] is None:
                return {'code': row['code'], 'device': device}
            # Multiple opens may overlap. An unauthenticated request must not invalidate another challenge.
            count = con.execute('SELECT count(*) FROM proof WHERE device=?', (device,)).fetchone()[0]
            if count >= 32:
                raise Denied()
            nonce = secrets.token_urlsafe(32)
            con.execute('INSERT INTO proof VALUES (?,?,?)', (nonce, device, now + 90))
            return {'challenge': nonce, 'device': device}

    def approve(self, code):
        now = int(self.clock())
        with transaction(self.path) as con:
            row = con.execute('SELECT id FROM device WHERE code=? AND expires>? AND approved IS NULL',
                              (code.strip().upper(), now)).fetchone()
            if row is None:
                raise Denied()
            con.execute('UPDATE device SET code=NULL, expires=NULL, approved=? WHERE id=?', (now, row['id']))
            return row['id']

    def revoke(self, device):
        with transaction(self.path) as con:
            if not con.execute('DELETE FROM device WHERE id=?', (device,)).rowcount:
                raise Denied()

    def list_approved(self):
        with transaction(self.path) as con:
            return [dict(row) for row in con.execute('SELECT id,approved FROM device WHERE approved IS NOT NULL')]

    @staticmethod
    def signed_message(nonce, device):
        return ('Wisp Android login v1\nhttps://momonong.me/wisp/\nmorris\n' + device + '\n' + nonce).encode('ascii')

    def issue(self, nonce, signature):
        sig = decode(signature, 112)
        now = int(self.clock())
        if not isinstance(nonce, str) or len(nonce) != 43:
            raise Denied()
        with transaction(self.path) as con:
            row = con.execute("""SELECT device.id,device.spki FROM device JOIN proof ON device.id=proof.device
                WHERE proof.nonce=? AND proof.expires>? AND device.approved IS NOT NULL""", (nonce, now)).fetchone()
            if not row:
                raise Denied()
            try:
                serialization.load_der_public_key(row['spki']).verify(sig, self.signed_message(nonce, row['id']),
                                                                     ec.ECDSA(hashes.SHA256()))
            except (InvalidSignature, ValueError):
                raise Denied() from None
            con.execute('DELETE FROM proof WHERE nonce=?', (nonce,))
            # The edge and the Hermes provider each validate only their own kind of credential.
            return {kind: self._issue(con, kind, row['id'], now + seconds)
                    for kind, seconds in [('edge', 3600), ('login', 30)]}

    @staticmethod
    def _issue(con, kind, device, expires):
        token = ('wisp-phone-v1.' if kind == 'workspace' else '') + secrets.token_urlsafe(32)
        con.execute('INSERT INTO ticket VALUES (?,?,?,?)', (digest(token), kind, device, expires))
        return token

    def _find(self, con, kind, token):
        expected = 43 + (len('wisp-phone-v1.') if kind == 'workspace' else 0)
        if not isinstance(token, str) or len(token) != expected or not token.isascii():
            return None
        return con.execute("""SELECT device, expires FROM ticket WHERE hash=? AND kind=? AND expires>?""",
                           (digest(token), kind, int(self.clock()))).fetchone()

    def verify(self, kind, token):
        with transaction(self.path, write=False) as con:
            row = self._find(con, kind, token)
            return dict(row) if row else None

    def login(self, grant):
        with transaction(self.path) as con:
            row = self._find(con, 'login', grant)
            if not row:
                raise Denied()
            con.execute('DELETE FROM ticket WHERE hash=?', (digest(grant),))
            expires = int(self.clock()) + 3600
            return self._issue(con, 'workspace', row['device'], expires), expires
