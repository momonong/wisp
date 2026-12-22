"""Normalize subscription quotas and select a provider before the first send."""
from datetime import datetime
import re


LOW_WATERMARK = 0.10
_CODEX_WINDOWS = ('primary_window', 'secondary_window')
_GEMINI_BUCKETS = {'gemini-weekly': ('weekly', 604800), 'gemini-5h': ('5h', 18000)}
_PROVIDERS = ('codex', 'gemini')
_ORDER = {'implementation': _PROVIDERS, 'review': _PROVIDERS,
          'test': _PROVIDERS[::-1], 'documentation': _PROVIDERS[::-1]}


def _positive(value):
    return type(value) is int and value > 0


def _bounded(value, maximum):
    return type(value) in (int, float) and 0 <= value <= maximum


def _minimum(windows, now):
    """Validate every window, distinguishing invalid data from a confirmed zero."""
    if type(windows) is not list or not windows:
        return None
    seen = set()
    minimum = 1
    for window in windows:
        if type(window) is not dict or window.keys() != {'seconds', 'remaining', 'reset_at'}:
            return None
        seconds, remaining, reset = window['seconds'], window['remaining'], window['reset_at']
        if (not _positive(seconds) or seconds in seen or not _bounded(remaining, 1)
                or not _positive(reset) or reset <= now):
            return None
        seen.add(seconds)
        minimum = min(minimum, remaining)
    return minimum


def _unknown(now):
    return {'state': 'unknown', 'checked_at': now, 'windows': []}


def _snapshot(windows, now, blocked=False):
    minimum = _minimum(windows, now)
    if minimum is None:
        return _unknown(now)
    state = 'exhausted' if blocked or minimum == 0 else 'ready'
    return {'state': state, 'checked_at': now, 'windows': windows}


def codex(rate_limit, now):
    """Extract the reported Codex windows without retaining account metadata."""
    if (not _positive(now) or type(rate_limit) is not dict
            or type(rate_limit.get('allowed')) is not bool
            or type(rate_limit.get('limit_reached')) is not bool):
        return _unknown(now)
    windows = []
    for key, raw in rate_limit.items():
        if type(key) is not str:
            return _unknown(now)
        if raw is None:
            continue
        if key not in _CODEX_WINDOWS:
            if key.endswith(('_window', '_windows', '_rate_limits')):
                return _unknown(now)
            continue
        if type(raw) is not dict or not _bounded(raw.get('used_percent'), 100):
            return _unknown(now)
        windows.append({'seconds': raw.get('limit_window_seconds'),
                        'remaining': (100 - raw['used_percent']) / 100,
                        'reset_at': raw.get('reset_at')})
    return _snapshot(windows, now, not rate_limit['allowed'] or rate_limit['limit_reached'])


def _reset_time(value):
    # Keep whole seconds, including for fractional timestamps on Python 3.10.
    if type(value) is not str:
        return None
    match = re.fullmatch(r'(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:[.,]\d+)?'
                         r'(Z|[+-]\d{2}:?\d{2})', value, re.ASCII)
    if not match:
        return None
    try:
        instant = datetime.strptime(match[1] + match[2], '%Y-%m-%dT%H:%M:%S%z')
        return int(instant.timestamp())
    except (ValueError, OverflowError):
        return None


def gemini(groups, now):
    """Use only the unique Gemini Models group, preserving bucket order."""
    if not _positive(now) or type(groups) is not list:
        return _unknown(now)
    selected = None
    for group in groups:
        if type(group) is not dict or type(group.get('name')) is not str:
            return _unknown(now)
        if group['name'] == 'Gemini Models':
            if selected is not None:
                return _unknown(now)
            selected = group
    buckets = selected.get('buckets') if selected else None
    if type(buckets) is not list or len(buckets) != len(_GEMINI_BUCKETS):
        return _unknown(now)

    windows = []
    for bucket in buckets:
        if type(bucket) is not dict or type(bucket.get('id')) is not str:
            return _unknown(now)
        spec = _GEMINI_BUCKETS.get(bucket['id'])
        if spec is None or bucket.get('window') != spec[0]:
            return _unknown(now)
        windows.append({'seconds': spec[1], 'remaining': bucket.get('remaining_fraction'),
                        'reset_at': _reset_time(bucket.get('reset_time'))})
    return _snapshot(windows, now)


def _available(snapshot, now):
    if (type(snapshot) is not dict or snapshot.keys() != {'state', 'checked_at', 'windows'}
            or snapshot['state'] != 'ready' or not _positive(snapshot['checked_at'])
            or not 0 <= now - snapshot['checked_at'] <= 120):
        return 0
    return _minimum(snapshot['windows'], now) or 0


def preferred(work):
    return _ORDER[work][0]


def choose(work, snapshots, *, permitted, now, requested=None):
    """Return one authorized route. A manual selection never falls back."""
    if type(work) is not str or work not in _ORDER or not _positive(now):
        raise ValueError('invalid_work_or_time')
    if (type(permitted) is not list or not permitted
            or any(type(p) is not str or p not in _PROVIDERS for p in permitted)
            or len(set(permitted)) != len(permitted)):
        raise ValueError('invalid_permissions')
    if (type(snapshots) is not dict
            or any(type(p) is not str or p not in _PROVIDERS for p in snapshots)):
        raise ValueError('invalid_snapshots')
    if requested is not None:
        if type(requested) is not str or requested not in permitted:
            raise ValueError('invalid_request')
        if not _available(snapshots.get(requested), now):
            raise ValueError('requested_unavailable')
        return requested

    primary, other = _ORDER[work]
    first = _available(snapshots.get(primary), now) if primary in permitted else 0
    second = _available(snapshots.get(other), now) if other in permitted else 0
    if second and (not first or first <= LOW_WATERMARK < second):
        return other
    if first:
        return primary
    raise ValueError('no_ready_provider')
