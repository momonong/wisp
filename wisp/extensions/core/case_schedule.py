"""Twice-daily Wisp mailbox checks in Taipei (UTC+08:00)."""

from datetime import datetime, time, timedelta, timezone

TAIPEI = timezone(timedelta(hours=8), 'Asia/Taipei')
CHECK_TIMES = (time(10), time(16))


def next_check(now):
    local = datetime.fromtimestamp(now, TAIPEI)
    for clock in CHECK_TIMES:
        slot = datetime.combine(local.date(), clock, TAIPEI)
        if slot > local:
            return slot.timestamp()
    return datetime.combine(local.date() + timedelta(days=1), CHECK_TIMES[0], TAIPEI).timestamp()
