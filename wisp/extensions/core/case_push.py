"""Private per-device delivery state backed by committed case notice events."""
from contextlib import closing, contextmanager
from email.utils import parsedate_to_datetime
import hashlib
import http.client
import json
import os
import sqlite3
import stat
import time
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric import ec

from . import web_push


DB_NAME = 'case-push.sqlite3'
LEASE_SECONDS = 60
MAX_AGE = 86400
MAX_ATTEMPTS = 6
RETAIN_SECONDS = 30 * 86400
MAX_SUBSCRIPTIONS = 32


def _subscription_id(endpoint):
    web_push.endpoint_url(endpoint)
    return hashlib.sha256(endpoint.encode('ascii')).hexdigest()


def _private_file(path):
    if path.is_symlink():
        raise ValueError('PUSH_STORAGE_UNAVAILABLE')
    flags = os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    fd = os.open(path, flags, 0o600)
    try:
        mode = os.fstat(fd)
        if (not stat.S_ISREG(mode.st_mode) or (os.name == 'posix'
                and (mode.st_uid != os.getuid() or mode.st_mode & 0o077))):
            raise ValueError('PUSH_STORAGE_UNAVAILABLE')
    finally:
        os.close(fd)


def _backoff(attempts, supplied, now):
    delay = 30 * 2 ** (attempts - 1)
    if supplied:
        try:
            requested = int(supplied) if supplied.isascii() and supplied.isdecimal() else (
                parsedate_to_datetime(supplied).timestamp() - now)
            delay = max(delay, min(requested, MAX_AGE))
        except (ValueError, OverflowError, OSError):
            pass
    return now + delay


class CasePush:
    def __init__(self, store, *, clock=time.time, send=web_push.send, subject=None):
        self.source = store.db
        self.db = store.root / DB_NAME
        self.clock = clock
        self.send = send
        self.subject = subject
        self._authorizations = {}
        _private_file(self.db)
        with self._connection() as conn:
            conn.execute('''CREATE TABLE IF NOT EXISTS vapid_key (
                id INTEGER PRIMARY KEY CHECK(id=1), secret BLOB NOT NULL)''')
            conn.execute('''CREATE TABLE IF NOT EXISTS subscriptions (
                id TEXT PRIMARY KEY, endpoint TEXT NOT NULL, public_key BLOB NOT NULL,
                auth BLOB NOT NULL, after_event INTEGER NOT NULL)''')
            conn.execute('''CREATE TABLE IF NOT EXISTS deliveries (
                device TEXT NOT NULL, task_id TEXT NOT NULL, case_version INTEGER NOT NULL,
                occurred_at REAL NOT NULL, status TEXT NOT NULL DEFAULT 'PENDING', attempts INTEGER NOT NULL DEFAULT 0,
                next_at REAL NOT NULL DEFAULT 0, claim TEXT, http_status INTEGER, attempted_at REAL,
                PRIMARY KEY(device, task_id, case_version))''')

    @contextmanager
    def _connection(self, *, events=False):
        with closing(sqlite3.connect(self.db.as_uri() + '?mode=rw', uri=True,
                                     timeout=5, isolation_level=None)) as conn:
            if events:
                conn.execute('ATTACH DATABASE ? AS cases', (self.source.as_uri() + '?mode=ro',))
            conn.execute('BEGIN IMMEDIATE')
            with conn:
                yield conn

    def _key(self):
        with self._connection() as conn:
            row = conn.execute('SELECT secret FROM vapid_key').fetchone()
            if row:
                return ec.derive_private_key(int.from_bytes(row[0]), ec.SECP256R1())
            key = ec.generate_private_key(ec.SECP256R1())
            secret = key.private_numbers().private_value.to_bytes(32, 'big')
            conn.execute('INSERT INTO vapid_key(id,secret) VALUES (1,?)', (secret,))
            return key

    def public_key(self):
        return web_push.encode(web_push.coordinates(self._key().public_key()))

    def subscribe(self, subscription):
        if not isinstance(subscription, dict) or not isinstance(subscription.get('keys'), dict):
            raise ValueError('PUSH_SUBSCRIPTION_INVALID')
        endpoint, keys = subscription.get('endpoint'), subscription['keys']
        ident = _subscription_id(endpoint)
        point = web_push.decode(keys.get('p256dh'), 65)
        auth = web_push.decode(keys.get('auth'), 16)
        web_push.public_point(point)
        with self._connection(events=True) as conn:
            if not conn.execute('SELECT 1 FROM subscriptions WHERE id=?', (ident,)).fetchone():
                if conn.execute('SELECT count(*) FROM subscriptions').fetchone()[0] >= MAX_SUBSCRIPTIONS:
                    raise ValueError('PUSH_DEVICE_LIMIT')
            conn.execute('''INSERT INTO subscriptions(id,endpoint,public_key,auth,after_event)
                SELECT ?,?,?,?,coalesce(max(rowid),0) FROM cases.case_notice_events WHERE true
                ON CONFLICT(id) DO UPDATE SET public_key=excluded.public_key,auth=excluded.auth''',
                         (ident, endpoint, point, auth))

    def subscribed(self, endpoint):
        with self._connection() as conn:
            return bool(conn.execute('SELECT 1 FROM subscriptions WHERE id=?', (_subscription_id(endpoint),)).fetchone())

    @staticmethod
    def _remove(conn, ident):
        conn.execute('DELETE FROM subscriptions WHERE id=?', (ident,))
        conn.execute("UPDATE deliveries SET status='GONE', claim=NULL WHERE device=? AND status='PENDING'", (ident,))

    def unsubscribe(self, endpoint):
        with self._connection() as conn:
            self._remove(conn, _subscription_id(endpoint))

    def _enqueue(self, now):
        with self._connection(events=True) as conn:
            conn.execute('''INSERT OR IGNORE INTO deliveries(device,task_id,case_version,occurred_at)
                SELECT s.id, n.task_id, n.case_version, n.occurred_at
                FROM cases.case_notice_events n JOIN subscriptions s ON n.rowid>s.after_event
                JOIN cases.case_lifecycles c ON n.task_id=c.task_id
                WHERE n.occurred_at>? AND json_extract(c.body,'$.lifecycle_state')='ACTION_REQUIRED_USER'
                  AND n.case_version=(SELECT max(v.case_version) FROM cases.case_notice_events v WHERE v.task_id=n.task_id)''',
                         (now - MAX_AGE,))
            conn.execute("DELETE FROM deliveries WHERE occurred_at<=?", (now - RETAIN_SECONDS,))
            conn.execute('''UPDATE deliveries SET status='SKIPPED', claim=NULL WHERE status='PENDING' AND next_at<=?
                AND (occurred_at<=? OR NOT EXISTS(
                    SELECT 1 FROM cases.case_lifecycles c WHERE c.task_id=deliveries.task_id
                    AND json_extract(c.body,'$.lifecycle_state')='ACTION_REQUIRED_USER'
                    AND deliveries.case_version=(SELECT max(n.case_version) FROM cases.case_notice_events n
                                                 WHERE n.task_id=c.task_id)))''', (now, now - MAX_AGE))
            conn.execute("UPDATE deliveries SET status='FAILED',claim=NULL "
                         "WHERE status='PENDING' AND attempts>=? AND next_at<=?", (MAX_ATTEMPTS, now))

    def _claim(self, now):
        with self._connection(events=True) as conn:
            row = conn.execute('''SELECT d.device,d.task_id,d.case_version,d.attempts,d.occurred_at,
                s.endpoint,s.public_key,s.auth FROM deliveries d JOIN subscriptions s ON s.id=d.device
                JOIN cases.case_lifecycles c ON c.task_id=d.task_id
                WHERE d.status='PENDING' AND d.next_at<=? AND d.attempts<? AND d.occurred_at>?
                  AND json_extract(c.body,'$.lifecycle_state')='ACTION_REQUIRED_USER'
                  AND d.case_version=(SELECT max(n.case_version) FROM cases.case_notice_events n WHERE n.task_id=c.task_id)
                ORDER BY d.next_at,d.occurred_at,d.task_id,d.device LIMIT 1''', (now, MAX_ATTEMPTS, now - MAX_AGE)).fetchone()
            if not row:
                return None
            claim = uuid4().hex
            conn.execute('''UPDATE deliveries SET claim=?,attempts=attempts+1,next_at=?,attempted_at=?
                WHERE device=? AND task_id=? AND case_version=?''', (claim, now + LEASE_SECONDS, now, *row[:3]))
            return claim, row

    def _finish(self, row, claim, status, retry_after):
        ident, task, version, attempts, _, _, point, auth = row
        now = self.clock()
        next_at = now
        if status is not None and 200 <= status < 300:
            state = 'ACCEPTED'
        elif status in (404, 410):
            state = 'GONE'
        elif attempts + 1 < MAX_ATTEMPTS and (status is None or status in (408, 429) or status >= 500):
            state = 'PENDING'
            next_at = _backoff(attempts + 1, retry_after, now)
        else:
            state = 'FAILED'
        with self._connection() as conn:
            changed = conn.execute('''UPDATE deliveries SET status=?, next_at=?, claim=NULL,http_status=?
                WHERE device=? AND task_id=? AND case_version=? AND claim=?''',
                                   (state, next_at, status, ident, task, version, claim)).rowcount
            if changed and state == 'GONE' and conn.execute('SELECT 1 FROM subscriptions '
                    'WHERE id=? AND public_key=? AND auth=?', (ident, point, auth)).fetchone():
                self._remove(conn, ident)

    def _authorization(self, key, endpoint, now):
        audience = web_push.endpoint_url(endpoint).netloc
        header, refresh_at = self._authorizations.get(audience, (None, 0))
        if header is None or now >= refresh_at:
            header = web_push.authorization(key, endpoint, now, self.subject)
            self._authorizations[audience] = header, now + 4 * 3600
        return header

    def poll(self, limit=8):
        with self._connection() as conn:
            if not conn.execute('SELECT 1 FROM subscriptions LIMIT 1').fetchone():
                return 0
        self._enqueue(self.clock())
        vapid = self._key()
        for count in range(limit):
            now = self.clock()
            item = self._claim(now)
            if item is None:
                return count
            claim, row = item
            _, task, version, _, timestamp, endpoint, point, auth = row
            topic = web_push.encode(hashlib.sha256(f'{task}:{version}'.encode()).digest()[:24])
            data = json.dumps({'id': topic}, separators=(',', ':')).encode()
            headers = {'Authorization': self._authorization(vapid, endpoint, now),
                       'Content-Encoding': 'aes128gcm', 'Content-Type': 'application/octet-stream',
                       'Topic': topic, 'TTL': str(max(0, int(timestamp + MAX_AGE - now)))}
            try:
                status, retry_after = self.send(endpoint, headers, web_push.encrypt(data, point, auth))
            except (OSError, http.client.HTTPException):
                status, retry_after = None, None
            self._finish(row, claim, status, retry_after)
        return limit
