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
        return Daily(day, state, attempts)
    except (KeyError, TypeError, ValueError) as error:
        raise BackupError('invalid daily state') from error


def write(path: Path, state: Daily) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(path, {'day': state.day.isoformat(), 'state': state.state, 'attempts': state.attempts})


def latest_due_date(now: datetime) -> date:
    return now.date() - timedelta(days=int(now.time() < DUE_AT_UTC))


def obligation(now: datetime, old: Daily | None, latest_daily: datetime | None) -> Daily | None:
    today = now.date()
    due = latest_due_date(now)
    if old:
        require(old.day <= today, 'daily state is ahead of the UTC calendar')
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
