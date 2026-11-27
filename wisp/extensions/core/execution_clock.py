"""Persist a running segment only while development or its checks are executing."""
import time


def used(task, now=None):
    saved = task['seconds_used']
    since = task.get('active_since', task.get('started_at'))
    if since is None or task['status'] not in ('RUNNING', 'CANCEL_REQUESTED'):
        return saved
    now = time.time() if now is None else now
    limit = task['limits']['max_seconds']
    deadline = task.get('deadline')
    if deadline is not None and now >= deadline:
        return limit
    return min(limit, saved + max(0, now - since))


def freeze(task, now=None):
    task.update(seconds_used=used(task, now), active_since=None, deadline=None)


def resume(task, now=None):
    remaining = task['limits']['max_seconds'] - task['seconds_used']
    if remaining <= 0:
        raise ValueError('BUDGET_EXHAUSTED')
    now = time.time() if now is None else now
    task.update(active_since=now, started_at=now, deadline=now + remaining)
