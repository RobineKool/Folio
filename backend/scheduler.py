from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from .models import Schedule


def next_run(schedule: Schedule, after: datetime):
    if schedule.mode == 'off':
        return None
    if schedule.mode == 'interval':
        return after + timedelta(minutes=schedule.minutes)
    local = after.astimezone(ZoneInfo(schedule.timezone))
    candidates = []
    for offset in range(3):
        day = local.date() + timedelta(days=offset)
        for time in schedule.times:
            hour, minute = map(int, time.split(':'))
            candidate = datetime(day.year, day.month, day.day, hour, minute, tzinfo=local.tzinfo)
            if candidate > local:
                candidates.append(candidate.astimezone(timezone.utc))
    return min(candidates)
