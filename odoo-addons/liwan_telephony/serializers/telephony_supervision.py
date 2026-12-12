# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Strict projection of cell snapshots onto company-local labels; no caller or PBX identifier is serialized."""
import math
from datetime import datetime, timezone

STATES = frozenset({'ready', 'warming', 'stale', 'unavailable'})
FRESH_SECONDS = 30
MAX_MEMBERS = 1000


def _invalid(message):
    raise ValueError(message)


def _seconds(value):
    if type(value) is not int or not 0 <= value <= 2**53 - 1:
        _invalid('invalid duration')
    return value


def _measurement(value, now):
    if value is None:
        return None
    if type(value) not in (float, int) or not math.isfinite(value) or not 0 < value <= now + 5:
        _invalid('invalid measurement')
    return datetime.fromtimestamp(value, tz=timezone.utc).isoformat().replace('+00:00', 'Z')


def unknown_supervision(queues, state='unavailable'):
    return [{
        'queue': {'id': queue.id, 'name': queue.name}, 'state': state, 'measuredAt': None,
        'waitingSeconds': None, 'activeCalls': None,
    } for queue in queues]


def dump_supervision(queues, extensions, answer, *, now):
    """Only IDs selected by Odoo may appear; a partial or malformed answer is never an empty queue."""
    rows = answer.get('queues')
    if answer.get('cell_state') not in ('ready', 'unknown', 'unavailable') or not isinstance(rows, list):
        _invalid('invalid snapshot')
    by_id = {}
    for row in rows:
        if not isinstance(row, dict) or type(row.get('queue_id')) is not int or row['queue_id'] in by_id:
            _invalid('invalid queue ID')
        by_id[row['queue_id']] = row
    if set(by_id) != {queue.id for queue in queues}:
        _invalid('unexpected queue IDs')
    result = []
    for queue in queues:
        row = by_id[queue.id]
        state = row.get('state')
        if not isinstance(state, str) or state not in STATES:
            _invalid('invalid state')
        measured = row.get('measured_at')
        stamp = _measurement(measured, now)
        waiting, active = row.get('waiting_seconds'), row.get('active')
        calls = None
        if state in ('ready', 'stale'):
            if stamp is None or not isinstance(waiting, list) or not isinstance(active, list):
                _invalid('missing measurement')
            if len(waiting) > MAX_MEMBERS or len(active) > MAX_MEMBERS:
                _invalid('oversized measurement')
            waiting = [_seconds(value) for value in waiting]
            calls = []
            for member in active:
                if not isinstance(member, dict):
                    _invalid('invalid member')
                seconds = member.get('seconds')
                extension_number = member.get('extension')
                extension = extensions.get(extension_number) if isinstance(extension_number, str) else None
                user = extension.user_id if extension else None
                calls.append({
                    'agent': {'id': extension.id, 'name': user.name} if user else None,
                    'connectedSeconds': None if seconds is None else _seconds(seconds),
                })
            if not 0 <= now - measured <= FRESH_SECONDS:
                state = 'stale'
        elif waiting is not None or active is not None:
            _invalid('unavailable statistics must be null')
        result.append({
            'queue': {'id': queue.id, 'name': queue.name}, 'state': state, 'measuredAt': stamp,
            'waitingSeconds': waiting, 'activeCalls': calls,
        })
    return result
