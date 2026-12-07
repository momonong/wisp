"""Profile-local routing configuration, durable operation ownership, and the SDK bridge."""

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import time
from urllib.parse import urlsplit

from .model_ledger import LOCAL as LOCAL_ROUTE, SUBSCRIPTION, token_usage


CONFIG_NAME = 'broker-routing.json'
OPERATION_ID = re.compile(r'wisp-[a-f0-9]{64}')
SAFE_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/+~-]{0,159}')
SAFE_CODE = re.compile(r'[A-Za-z][A-Za-z0-9_-]{0,90}')
MAX_REPLY_BYTES = 384 * 1024
ROUTE_ROOT = 'plugin-data/wisp-core'
WISP_TOOLS = ('wisp_propose','wisp_status','wisp_gmail','wisp_agy_handoff','clarify')


def config_path(profile):
    return Path(profile) / ROUTE_ROOT / CONFIG_NAME


def opted_in(profile):
    return os.path.lexists(config_path(profile))


def _digest(*value):
    return hashlib.sha256(json.dumps(value, separators=(',', ':'), ensure_ascii=True).encode()).hexdigest()


def _private_file(path, max_bytes):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_size > max_bytes
            or (hasattr(os,'getuid') and info.st_uid != os.getuid())):
        raise ValueError('BROKER_PRIVATE_CONFIG_REQUIRED')


def _absolute(value):
    if not isinstance(value,str) or not Path(value).is_absolute() or any(ord(char) < 32 for char in value):
        raise ValueError('BROKER_CONFIG_INVALID')
    return Path(value)


@dataclass(frozen=True)
class Config:
    sdk_python: Path
    settings: dict
    scope: str
    cloud_sessions: tuple
    wait_timeout: int
    max_attempts: int
    cloud_slow_seconds: int
    cloud_cooldown_seconds: int
    local_tools: tuple

    @classmethod
    def read(cls, profile):
        path = config_path(profile)
        _private_file(path, 16384)
        data = json.loads(path.read_text(encoding='utf-8'))
        required = {'sdk_python','base_url','token_file','trust_profile','trust_state'}
        optional = {'ca_file','cloud_sessions','wait_timeout','max_attempts_per_turn',
                    'cloud_slow_seconds','cloud_cooldown_seconds','local_tools'}
        if not isinstance(data,dict) or not required <= data.keys() or data.keys() - required - optional:
            raise ValueError('BROKER_CONFIG_INVALID')
        if not isinstance(data['base_url'], str):
            raise ValueError('BROKER_CONFIG_INVALID')
        base = urlsplit(data['base_url'])
        if (base.scheme != 'https' or not base.hostname or base.username or base.password or base.query
                or base.fragment or base.path.rstrip('/') not in ('','/quota','/quota/api/v1')
                or (base.port is not None and not 1 <= base.port <= 65535)
                or any(ord(char) <= 32 for char in data['base_url'])):
            raise ValueError('BROKER_HTTPS_REQUIRED')
        settings = {'base_url':f'https://{base.netloc}/quota/api/v1'}
        for key in ('token_file','trust_profile','trust_state','ca_file'):
            if key in data:
                settings[key] = str(_absolute(data[key]))
        trust = Path(settings['trust_profile'])
        if trust.stat().st_size > 65536:
            raise ValueError('BROKER_CONFIG_INVALID')
        pinned = hashlib.sha256(trust.read_bytes()).hexdigest()
        sdk = _absolute(data['sdk_python'])
        if not sdk.is_file() or not os.access(sdk,os.X_OK):
            raise ValueError('BROKER_SDK_UNAVAILABLE')
        sessions = data.get('cloud_sessions',[])
        if (not isinstance(sessions,list) or len(sessions) > 100
                or any(not isinstance(entry,str) or not 1 <= len(entry) <= 256 for entry in sessions)):
            raise ValueError('BROKER_CONFIG_INVALID')
        tools = data.get('local_tools',list(WISP_TOOLS))
        if (not isinstance(tools,list) or len(tools) > 32
                or any(not isinstance(tool,str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]{0,127}',tool)
                       for tool in tools)):
            raise ValueError('BROKER_CONFIG_INVALID')

        def number(key, default, lower, upper):
            value = data.get(key,default)
            if type(value) is not int or not lower <= value <= upper:
                raise ValueError('BROKER_CONFIG_INVALID')
            return value

        return cls(sdk,settings,_digest(settings['base_url'],settings['trust_state'],pinned),tuple(sessions),
                   number('wait_timeout',45,1,650), number('max_attempts_per_turn',8,1,15),
                   number('cloud_slow_seconds',15,1,180), number('cloud_cooldown_seconds',120,1,1800),tuple(tools))

    def call(self, operation, task):
        bridge = Path(__file__).with_name('quota_sdk_bridge.py')
        request = {'settings':self.settings,'operation':operation,'task':task,'wait_timeout':self.wait_timeout}
        try:
            run = subprocess.run([str(self.sdk_python),'-IB',str(bridge)],
                                 input=json.dumps(request,ensure_ascii=False,allow_nan=False).encode(),
                                 stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,check=False,
                                 env={'PATH':os.defpath,'PYTHONUTF8':'1'},
                                 timeout=(self.wait_timeout if operation == 'run' else 0) + 34)
            if run.returncode == 0 and len(run.stdout) <= MAX_REPLY_BYTES:
                result = json.loads(run.stdout)
                if isinstance(result,dict):
                    return result
        except (ValueError,OSError,subprocess.SubprocessError):
            pass
        # A bridge lost after launch might already have dispatched the job.
        return {'status':'unknown','attempted':True,'code':'bridge_outcome_unknown'}


def _safe(value, pattern):
    return value if isinstance(value,str) and pattern.fullmatch(value) else None


def _public(row):
    return {'key':row['request_key'], 'source':row['provider'], 'feature':row['feature'],
            'status':'unknown' if row['status'] == 'inflight' else row['status'],
            'attempted':bool(row['attempted']), 'target':row['target'], 'model':row['model'],
            'code':row['code'], 'upstream_id':row['upstream_id'],
            'usage':json.loads(row['usage']) if row['usage'] else None}


class OperationHeld(ValueError):
    def __init__(self, key):
        super().__init__('BROKER_OPERATION_ALREADY_OWNED')
        self.key = key


class Router:
    def __init__(self, store, scope, client, *, budget=8, clock=time.time):
        self.store, self.scope, self.client, self.budget, self.clock = store, scope, client, budget, clock
        with store.connection() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS wisp_model_routes (
                request_key TEXT PRIMARY KEY, session TEXT NOT NULL, turn_key TEXT NOT NULL,
                provider TEXT NOT NULL, feature TEXT NOT NULL, scope TEXT NOT NULL,
                started_at REAL NOT NULL, finished_at REAL, status TEXT NOT NULL,
                attempted INTEGER NOT NULL, target TEXT, model TEXT, code TEXT, usage TEXT, upstream_id TEXT)""")
            if not any(column[1] == 'upstream_id' for column in db.execute('PRAGMA table_info(wisp_model_routes)')):
                db.execute('ALTER TABLE wisp_model_routes ADD COLUMN upstream_id TEXT')
            db.execute("CREATE INDEX IF NOT EXISTS wisp_routes_session ON wisp_model_routes(session,started_at)")
            db.execute("CREATE INDEX IF NOT EXISTS wisp_routes_turn ON wisp_model_routes(turn_key)")

    @staticmethod
    def key(session, turn, request_id, provider):
        return 'wisp-' + _digest(session, turn, request_id, provider)

    def reserve(self, session, turn, request_id, provider, feature, *, case_snapshot=False):
        key, turn_key = self.key(session,turn,request_id,provider), _digest(session,turn)
        if case_snapshot:
            turn_key = 'case-snapshot:' + turn_key
        scope = self.scope if provider == LOCAL_ROUTE else SUBSCRIPTION
        with self.store.connection() as db:
            db.row_factory = sqlite3.Row
            current = db.execute("SELECT * FROM wisp_model_routes WHERE request_key=?", (key,)).fetchone()
            if current:
                if current['scope'] != scope:
                    raise ValueError('BROKER_SCOPE_CHANGED')
                return _public(current), False
            opposing_provider = SUBSCRIPTION if provider == LOCAL_ROUTE else LOCAL_ROUTE
            opposing_key = self.key(session,turn,request_id,opposing_provider)
            opposing = db.execute("SELECT status,code FROM wisp_model_routes WHERE request_key=?",
                                  (opposing_key,)).fetchone()
            if opposing:
                fallback_approved = provider == LOCAL_ROUTE and (opposing['status'],opposing['code']) in (
                    ('failed','codex_overloaded'),('not_dispatched','codex_not_dispatched'))
                if not fallback_approved:
                    raise OperationHeld(opposing_key)
            count = db.execute("SELECT count(*) FROM wisp_model_routes WHERE turn_key=? AND attempted=1",
                               (turn_key,)).fetchone()[0]
            if count >= self.budget:
                raise ValueError('BROKER_TURN_BUDGET_EXHAUSTED')
            db.execute("""INSERT INTO wisp_model_routes
                (request_key,session,turn_key,provider,feature,scope,started_at,status,attempted)
                VALUES (?,?,?,?,?,?,?,'inflight',1)""",
                       (key,session,turn_key,provider,feature,scope,self.clock()))
            row = db.execute("SELECT * FROM wisp_model_routes WHERE request_key=?", (key,)).fetchone()
            return _public(row), True

    def _get(self, db, session, key):
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT * FROM wisp_model_routes WHERE request_key=? AND session=?", (key,session)).fetchone()
        if not row:
            raise ValueError('BROKER_OPERATION_NOT_FOUND')
        return row

    def finish(self, session, key, outcome, *, preserve_terminal=False):
        status = outcome.get('status')
        if status not in ('completed','failed','unknown','not_dispatched'):
            status = 'unknown'
        attempted = outcome.get('attempted') is not False
        usage = token_usage(outcome.get('usage')) if attempted else None
        target, model = (_safe(outcome.get(field),SAFE_ID) for field in ('target','model'))
        code = _safe(outcome.get('code'),SAFE_CODE)
        upstream_id = _safe(outcome.get('upstream_id'),SAFE_ID)
        with self.store.connection() as db:
            row = self._get(db,session,key)
            if preserve_terminal and row['status'] in ('completed','failed','not_dispatched'):
                return _public(row)
            db.execute("""UPDATE wisp_model_routes SET finished_at=?,status=?,attempted=?,target=?,model=?,code=?,usage=?,upstream_id=?
                WHERE request_key=? AND (status IN ('inflight','unknown') OR status=?)""",
                       (self.clock(),status,attempted,target,model,code,json.dumps(usage) if usage else None,
                        upstream_id,key,status))
            return _public(self._get(db,session,key))

    def cloud_recently_slow(self, slow_seconds, cooldown_seconds):
        with self.store.connection(immediate=False) as db:
            return db.execute("""SELECT 1 FROM wisp_model_routes WHERE provider=? AND
                finished_at>? AND (code='codex_overloaded' OR
                (status='completed' AND finished_at-started_at>=?)) LIMIT 1""",
                (SUBSCRIPTION,self.clock()-cooldown_seconds,slow_seconds)).fetchone() is not None

    def local(self, session, turn, request_id, task, *, case_snapshot=False):
        features = task['requirements']['features']
        feature = next((name for name in ('function_calling','case_classify','case_state') if name in features),
                       task['capability'])
        receipt, claimed = self.reserve(session,turn,request_id,LOCAL_ROUTE,feature,case_snapshot=case_snapshot)
        if not claimed:
            return receipt
        key = receipt['key']
        try:
            outcome = self.client('run',{**task,'request_key':key})
        except (ValueError,OSError,RuntimeError):
            outcome = {'status':'unknown','attempted':True,'code':'bridge_outcome_unknown'}
        if not isinstance(outcome,dict):
            outcome = {'status':'unknown','attempted':True,'code':'bridge_outcome_unknown'}
        settled = self.finish(session,key,outcome)
        if settled['status'] == 'completed' and 'result' in outcome:
            settled['result'] = outcome['result']
        return settled

    def receipt(self, session, key):
        with self.store.connection(immediate=False) as db:
            db.row_factory = sqlite3.Row
            row = db.execute('SELECT * FROM wisp_model_routes WHERE request_key=? AND session=?', (key,session)).fetchone()
            return _public(row) if row else None

    def legacy_case_receipt(self, session, since):
        with self.store.connection(immediate=False) as db:
            db.row_factory = sqlite3.Row
            row = db.execute('''SELECT * FROM wisp_model_routes WHERE session=? AND provider=? AND feature='case_state'
                AND attempted=1 AND status IN ('inflight','unknown','completed') AND started_at>=?
                AND turn_key NOT LIKE 'case-snapshot:%' ORDER BY started_at DESC,rowid DESC LIMIT 1''',
                             (session,LOCAL_ROUTE,since)).fetchone()
            return _public(row) if row else None

    def reconcile(self, session, key, *, include_result=False):
        if not isinstance(key,str) or not OPERATION_ID.fullmatch(key):
            raise ValueError('BROKER_OPERATION_NOT_FOUND')
        with self.store.connection(immediate=False) as db:
            row = self._get(db,session,key)
        if row['provider'] != LOCAL_ROUTE:
            raise ValueError('BROKER_LOCAL_OPERATION_REQUIRED')
        if row['scope'] != self.scope:
            raise ValueError('BROKER_SCOPE_CHANGED')
        if row['status'] in ('not_dispatched','failed'):
            return _public(row)
        outcome = self.client('read',{'request_key':key})
        if not isinstance(outcome,dict) or outcome.get('status') not in ('completed','failed'):
            return _public(row)
        settled = self.finish(session,key,outcome,preserve_terminal=True)
        if include_result and settled['status'] == outcome['status'] == 'completed' and 'result' in outcome:
            return {**settled,'result':outcome['result']}
        return settled

    @staticmethod
    def receipts(store, session):
        with store.connection(immediate=False) as db:
            if not db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='wisp_model_routes'").fetchone():
                return []
            db.row_factory = sqlite3.Row
            rows = db.execute("SELECT * FROM wisp_model_routes WHERE session=? ORDER BY started_at DESC,rowid DESC LIMIT 30",
                              (session,)).fetchall()
        return [_public(row) for row in rows]
