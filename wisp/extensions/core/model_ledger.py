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


def _subscriptions():
    return {key: {'worker_requests': 0, 'assignments': 0, 'unconfirmed': 0,
                  'with_total_tokens': 0, 'total_tokens': None} for key in ('codex', 'gemini')}


def _subscription_entry(bucket, row, kind):
    bucket[kind] += 1
    bucket['unconfirmed'] += row.get('status') in ('inflight', 'unknown')
    tokens = token_usage(row.get('usage')) or {}
    if 'total_tokens' in tokens:
        bucket['total_tokens'] = (bucket['total_tokens'] or 0) + tokens['total_tokens']
        bucket['with_total_tokens'] += 1


def summary(store, session, *, current_only=False):
    """Profile-level aggregates and a task breakdown for the focused chat only."""
    totals, current, dates, tasks = _counters(), _counters(), {}, {}

    subscriptions = {'profile': _subscriptions(), 'current_session': _subscriptions()}

    def track(owner, provider, row, kind):
        _subscription_entry(subscriptions['profile'][provider], row, kind)
        if owner == session:
            _subscription_entry(subscriptions['current_session'][provider], row, kind)

    def record(owner, provider, timestamp, usage, task_id):
        date = _date(timestamp)
        date_bucket = dates.setdefault(date, _counters())
        for bucket in (totals, date_bucket):
            _add(bucket, provider, usage)
        if owner == session:
            _add(current, provider, usage)
            _add(tasks.setdefault(task_id, _counters()), provider, usage)

    with store.connection(immediate=False) as db:
        query = ("SELECT id, session, json_extract(body,'$.provider'), "
                 "json_extract(body,'$.requests_used'), json_extract(body,'$.requests'), "
                 "json_extract(body,'$.agy_reviews') FROM tasks")
        if current_only:
            query += " WHERE session=?"
        cards = db.execute(query + " ORDER BY rowid", (session,) if current_only else ()).fetchall()
    for task_id, owner, provider, used, raw, reviews in cards:
        for review in json.loads(reviews or '[]'):
            if not isinstance(review, dict) or review.get('status') not in ('completed', 'unknown'):
                continue
            # Legacy machine slots only ever represented agy.
            key = 'gemini' if review.get('slot') in ('4090', '5090') else review.get('provider')
            if key in ('codex', 'gemini'):
                track(owner, key, review, 'assignments')
        records = json.loads(raw or '[]')
        missing = max(0, (used or 0) - len(records))
        totals['legacy_unattributed_slots'] += missing
        if owner == session:
            current['legacy_unattributed_slots'] += missing
        for entry in records:
            if 'committed_at' in entry:
                if provider == SUBSCRIPTION:
                    key = 'gemini' if entry.get('service') == 'gemini' else 'codex'
                    track(owner, key, entry, 'worker_requests')
                record(owner, provider, entry['committed_at'], token_usage(entry.get('usage')), task_id)
    return {'subscriptions': subscriptions, 'totals': totals, 'current_session': current, 'date_timezone': 'UTC',
            'by_date': [{'date': date, **dates[date]} for date in sorted(dates, key=lambda key: key or '', reverse=True)],
            'by_task': [{'task_id': ident, **counts} for ident, counts in reversed(list(tasks.items()))]}
