# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.serializers.common import iso
from odoo.addons.liwan_queue.serializers.queue_config import dump_operator
from odoo.addons.liwan_queue.serializers.queue_ticket import (
    dump_service_ref,
    dump_ticket,
    dump_tickets,
)


def dump_board(board, capabilities):
    """The board for a caller who holds CAPABILITIES in the branch."""
    return {
        'day': board['day'].isoformat(),
        'server_time': iso(board['server_time']),
        'cursor': board['cursor'],
        'my_point_id': board['my_point'].id or None,
        'queues': [_dump_queue(row, capabilities) for row in board['queues']],
        'points': [_dump_point(row, capabilities) for row in board['points']],
    }


def _dump_queue(row, capabilities):
    queue = row['queue']
    return {
        'queue': dump_service_ref(queue),
        'call_order': queue.call_order,
        'issuing_open': row['issuing_open'],
        'waiting': row['waiting'],
        'longest_wait_seconds': row['longest_wait_seconds'],
        'next': dump_tickets(row['next'], capabilities),
    }


def _dump_point(row, capabilities):
    point, current = row['point'], row['current']
    return {
        'id': point.id,
        'label': point.label,
        'queue_ids': point.queue_ids.ids,
        'operator': dump_operator(point),
        'opened_at': iso(point.opened_at),
        'current': dump_ticket(current, capabilities) if current else None,
    }
