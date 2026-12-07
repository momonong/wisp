"""Request accounting for host-owned worker receipts and Hermes chat attempts."""
from datetime import datetime, timezone
import hashlib
import json
import math

from .provider import CODEX_BASE_URL, HERMES_PROVIDERS, OPENAI_API_BASE_URL

TOKEN_FIELDS = ('input_tokens', 'output_tokens', 'total_tokens')
API = 'hermes-openai-api'
SUBSCRIPTION = 'hermes-openai-codex'
LOCAL = 'quota-local-only'


def token_usage(value):
    """Persist only reported token buckets. In particular, bool is not a count."""
    if not isinstance(value, dict):
        return None
    usage = {field: value[field] for field in TOKEN_FIELDS
             if type(value.get(field)) is int and 0 <= value[field] <= 2**53 - 1}
    return usage or None


def response_terminal(result):
    """Read a Responses SSE terminal event without retaining content or IDs."""
    body = result.get('body')
    if not isinstance(body, str):
        return 'unknown', None
    # The transports return SSE. Each block may contain multiple data lines.
    events = body.replace('\r\n', '\n').split('\n\n')
    for block in reversed(events):
        payload = [line[5:].lstrip(' ') for line in block.splitlines() if line.startswith('data:')]
        if not payload:
            continue
        try:
            event = json.loads('\n'.join(payload))
        except (ValueError, RecursionError):
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get('type')
        if kind in ('response.completed', 'response.incomplete', 'response.failed', 'error'):
            response = event.get('response')
            usage = token_usage(response.get('usage')) if isinstance(response, dict) else None
            return ('completed' if kind == 'response.completed' else 'failed'), usage
    return 'unknown', None


def _counters():
    return {'requests': 0, 'openai_api_requests': 0, 'subscription_requests': 0, 'local_requests': 0,
            'worker_requests': 0, 'chat_requests': 0, 'legacy_unattributed_slots': 0,
            'requests_with_total_tokens': 0, 'tokens': dict.fromkeys(TOKEN_FIELDS)}


def _add(bucket, provider, usage, *, worker):
    bucket['requests'] += 1
    bucket['openai_api_requests'] += provider == API
    bucket['subscription_requests'] += provider == SUBSCRIPTION
    bucket['local_requests'] += provider == LOCAL
    bucket['worker_requests' if worker else 'chat_requests'] += 1
    bucket['requests_with_total_tokens'] += usage is not None and 'total_tokens' in usage
    for field, value in (usage or {}).items():
        bucket['tokens'][field] = (bucket['tokens'][field] or 0) + value


def _date(value):
    if type(value) in (int, float) and 0 <= value < 253402300799 and math.isfinite(value):
        return datetime.fromtimestamp(value, tz=timezone.utc).date().isoformat()
    return None


def _chat_receipt(session_id, api_request_id, provider, base_url):
    if not (isinstance(session_id, str) and 0 < len(session_id) <= 256 and
            isinstance(api_request_id, str) and 0 < len(api_request_id) <= 1024):
        return None
    official = {'openai-api': OPENAI_API_BASE_URL, 'openai-codex': CODEX_BASE_URL}
    if not isinstance(provider, str) or provider not in official or not isinstance(base_url, str):
        return None
    if base_url.rstrip('/') != official[provider]:
        return None
    # Hermes request IDs may embed auxiliary identifiers. Keep only a correlation digest.
    key = hashlib.sha256(json.dumps([session_id, api_request_id, provider]).encode()).hexdigest()
    return key, HERMES_PROVIDERS[provider]


def begin_chat_request(*, session_id=None, api_request_id=None, provider=None, base_url=None,
                       started_at=None, **_ignored):
    receipt = _chat_receipt(session_id, api_request_id, provider, base_url)
    if receipt is None:
        return
    from .runtime import get_service
    request_key, source = receipt
    with get_service().store.connection() as db:
        db.execute("INSERT INTO chat_model_requests(request_key,session,provider,committed_at,status) "
                   "VALUES(?,?,?,?, 'inflight') ON CONFLICT(request_key) WHERE status='inflight' DO NOTHING",
                   (request_key, session_id, source, started_at if _date(started_at) is not None else None))


def _finish_chat_request(session_id, api_request_id, provider, base_url, status, usage):
    receipt = _chat_receipt(session_id, api_request_id, provider, base_url)
    if receipt is None:
        return
    from .runtime import get_service
    with get_service().store.connection() as db:
        db.execute("UPDATE chat_model_requests SET status=?, usage=? WHERE request_key=? AND status='inflight'",
                   (status, json.dumps(usage) if usage is not None else None, receipt[0]))


def finish_chat_request(*, session_id=None, api_request_id=None, provider=None, base_url=None,
                        usage=None, **_ignored):
    # Hermes emits its canonical usage summary only for a response with usage.
    # Its prompt_tokens already include any cached input.
    measured = token_usage({**usage, 'input_tokens': usage.get('prompt_tokens')}
                           if isinstance(usage, dict) else None)
    _finish_chat_request(session_id, api_request_id, provider, base_url, 'completed', measured)


def error_chat_request(*, session_id=None, api_request_id=None, provider=None, base_url=None,
                       status_code=None, **_ignored):
    status = 'failed' if type(status_code) is int else 'unknown'
    _finish_chat_request(session_id, api_request_id, provider, base_url, status, None)


def summary(store, session):
    """Profile-level aggregates and a task breakdown for the focused chat only."""
    totals, current, dates, tasks = _counters(), _counters(), {}, {}

    def record(owner, provider, timestamp, usage, task_id=None):
        date = _date(timestamp)
        date_bucket = dates.setdefault(date, _counters())
        for bucket in (totals, date_bucket):
            _add(bucket, provider, usage, worker=task_id is not None)
        if owner == session:
            _add(current, provider, usage, worker=task_id is not None)
            if task_id is not None:
                _add(tasks.setdefault(task_id, _counters()), provider, usage, worker=True)

    with store.connection(immediate=False) as db:
        cards = db.execute("SELECT id, session, json_extract(body,'$.provider'), "
                           "json_extract(body,'$.requests_used'), json_extract(body,'$.requests') "
                           "FROM tasks ORDER BY rowid").fetchall()
        chat = db.execute('SELECT session, provider, committed_at, usage FROM chat_model_requests').fetchall()
        if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='wisp_model_routes'").fetchone():
            chat.extend(db.execute("SELECT session,provider,started_at,usage FROM wisp_model_routes WHERE attempted=1"))
    for task_id, owner, provider, used, raw in cards:
        records = json.loads(raw or '[]')
        missing = max(0, (used or 0) - len(records))
        totals['legacy_unattributed_slots'] += missing
        if owner == session:
            current['legacy_unattributed_slots'] += missing
        for entry in records:
            if 'committed_at' in entry:
                record(owner, provider, entry['committed_at'], token_usage(entry.get('usage')), task_id)
    for owner, provider, committed_at, usage in chat:
        record(owner, provider, committed_at, token_usage(json.loads(usage)) if usage is not None else None)

    return {'totals': totals, 'current_session': current, 'date_timezone': 'UTC',
            'by_date': [{'date': date, **dates[date]} for date in sorted(dates, key=lambda key: key or '', reverse=True)],
            'by_task': [{'task_id': ident, **counts} for ident, counts in reversed(list(tasks.items()))]}
