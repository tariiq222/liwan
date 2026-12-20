# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Per-source UTC daily obligation; in-flight captures never silently become retries."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path

from deploy.backup.errors import BackupError, require
from deploy.backup.reports import atomic_json

DAILY_CAPTURE_HOUR_UTC = 2
DUE_AT_UTC = time(DAILY_CAPTURE_HOUR_UTC, 15)
DAILY_DIRECTORY = 'daily'
STATES = ('owed', 'attempting', 'retry', 'failed', 'ok')


@dataclass(frozen=True)
class Daily:
    day: date
    state: str
    attempts: int = 0
    missed_day: date | None = None
    pending_missed_days: tuple[date, ...] = ()

    @property
    def report_state(self) -> str:
        return 'failed' if self.state in ('attempting', 'retry', 'failed') else self.state


def read(path: Path) -> Daily | None:
    try:
        raw = path.read_text(encoding='utf-8')
    except FileNotFoundError:
        return None
    try:
        payload = json.loads(raw)
        day = date.fromisoformat(payload['day'])
        state, attempts = payload['state'], payload['attempts']
        require(state in STATES and type(attempts) is int and 0 <= attempts <= 2, 'invalid daily state')
        missed = date.fromisoformat(payload['missed_day']) if 'missed_day' in payload else None
        require(missed is None or missed <= day, 'invalid missed daily date')
        # An older marker recorded detection without confirming delivery.
        pending_raw = payload.get('pending_missed_days', [missed.isoformat()] if missed is not None else [])
        require(isinstance(pending_raw, list), 'invalid missed daily notifications')
        pending = tuple(date.fromisoformat(value) for value in pending_raw)
        require(tuple(sorted(set(pending))) == pending and (not pending or (missed is not None and pending[-1] <= missed)),
                'invalid missed daily notifications')
        return Daily(day, state, attempts, missed, pending)
    except (KeyError, TypeError, ValueError) as error:
        raise BackupError('invalid daily state') from error


def write(path: Path, state: Daily) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {'day': state.day.isoformat(), 'state': state.state, 'attempts': state.attempts}
    if state.missed_day is not None:
        data['missed_day'] = state.missed_day.isoformat()
        data['pending_missed_days'] = [day.isoformat() for day in state.pending_missed_days]
    atomic_json(path, data)


def latest_due_date(now: datetime) -> date:
    return now.date() - timedelta(days=int(now.time() < DUE_AT_UTC))


def missed_day(now: datetime, old: Daily | None, latest_daily: datetime | None) -> date | None:
    """The most recent closed UTC date, if evidence proves an unreported gap."""
    closed = now.date() - timedelta(days=1)
    if old and old.missed_day is not None and old.missed_day >= closed:
        return None
    if latest_daily is not None:
        if latest_daily.date() <= closed:
            return closed if latest_daily.date() < closed else None
    if old and old.day <= closed and (old.day < closed or old.state != 'ok'):
        return closed
    return None


def obligation(now: datetime, old: Daily | None, latest_daily: datetime | None) -> Daily | None:
    today = now.date()
    due = latest_due_date(now)
    if old:
        require(old.day <= today and (old.missed_day is None or old.missed_day < today),
                'daily state is ahead of the UTC calendar')
    if latest_daily and latest_daily.date() in (today, due):
        return Daily(latest_daily.date(), 'ok')
    if due != today:
        if old and old.day == due and old.state == 'ok':
            return old
        if latest_daily is not None or (old and old.day < today):
            return Daily(due, 'failed')
        return None
    if old and old.day == today:
        return Daily(today, 'failed', old.attempts) if old.state == 'attempting' else old
    return Daily(today, 'owed')
