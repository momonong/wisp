"""Request accounting for host-owned Wisp worker receipts."""
from datetime import datetime, timezone
import json
import math

TOKEN_FIELDS = ('input_tokens', 'output_tokens', 'total_tokens')
API = 'hermes-openai-api'
SUBSCRIPTION = 'hermes-openai-codex'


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
    return {'requests': 0, 'openai_api_requests': 0, 'subscription_requests': 0,
            'worker_requests': 0, 'legacy_unattributed_slots': 0,
            'requests_with_total_tokens': 0, 'tokens': dict.fromkeys(TOKEN_FIELDS)}


def _add(bucket, provider, usage):
    bucket['requests'] += 1
    bucket['openai_api_requests'] += provider == API
    bucket['subscription_requests'] += provider == SUBSCRIPTION
    bucket['worker_requests'] += 1
    bucket['requests_with_total_tokens'] += usage is not None and 'total_tokens' in usage
    for field, value in (usage or {}).items():
        bucket['tokens'][field] = (bucket['tokens'][field] or 0) + value


def _date(value):
    if type(value) in (int, float) and 0 <= value < 253402300799 and math.isfinite(value):
        return datetime.fromtimestamp(value, tz=timezone.utc).date().isoformat()
    return None


def summary(store, session):
    """Profile-level aggregates and a task breakdown for the focused chat only."""
    totals, current, dates, tasks = _counters(), _counters(), {}, {}

    def record(owner, provider, timestamp, usage, task_id):
        date = _date(timestamp)
        date_bucket = dates.setdefault(date, _counters())
        for bucket in (totals, date_bucket):
            _add(bucket, provider, usage)
        if owner == session:
            _add(current, provider, usage)
            _add(tasks.setdefault(task_id, _counters()), provider, usage)

    with store.connection(immediate=False) as db:
        cards = db.execute("SELECT id, session, json_extract(body,'$.provider'), "
                           "json_extract(body,'$.requests_used'), json_extract(body,'$.requests') "
                           "FROM tasks ORDER BY rowid").fetchall()
    for task_id, owner, provider, used, raw in cards:
        records = json.loads(raw or '[]')
        missing = max(0, (used or 0) - len(records))
        totals['legacy_unattributed_slots'] += missing
        if owner == session:
            current['legacy_unattributed_slots'] += missing
        for entry in records:
            if 'committed_at' in entry:
                record(owner, provider, entry['committed_at'], token_usage(entry.get('usage')), task_id)
    return {'totals': totals, 'current_session': current, 'date_timezone': 'UTC',
            'by_date': [{'date': date, **dates[date]} for date in sorted(dates, key=lambda key: key or '', reverse=True)],
            'by_task': [{'task_id': ident, **counts} for ident, counts in reversed(list(tasks.items()))]}
