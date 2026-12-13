# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Public schedules never expose an address, an attempt payload or another owner's configuration."""


def _instant(value):
    return value.isoformat(timespec='seconds') + 'Z' if value else None


def dump_schedule(row):
    return {
        'id': row.id, 'name': row.name, 'frequency': row.frequency, 'time': row.time,
        'timezone': row.timezone, 'active': row.active,
        'queue': {'id': row.queue_id.id, 'name': row.queue_id.name} if row.queue_id else None,
        'recipients': [{'id': user.id, 'name': user.name} for user in row.recipient_ids],
        'nextRunAt': _instant(row.next_run_at), 'lastRunAt': _instant(row.last_run_at),
        'lastStatus': row.last_status,
    }
