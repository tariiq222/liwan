# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What devices and visitors are answered without an account: no user, and no ticket id but the one a caller was issued."""
from odoo.addons.liwan_api.serializers.common import iso
from odoo.addons.liwan_queue.models.guest_service import MAX_RECORD_ID
from odoo.addons.liwan_queue.models.queue_calling import OCCUPYING_STATES
from odoo.addons.liwan_queue.serializers.payload import (
    parse_whole_number,
    require_fields,
)
from odoo.addons.liwan_queue.serializers.queue_ticket import (
    dump_access,
    dump_destination,
    dump_slip,
    parse_request_key,
)

ID_RANGE = (1, MAX_RECORD_ID)


def dump_display_board(board):
    return {
        'branch_name': board['branch_name'],
        'announcement_language': board['announcement_language'],
        'calls': [_dump_call(step, board['shows_label']) for step in board['calls']],
    }


def _dump_call(step, shows_label):
    return {
        'step_id': step.id,
        'call_count': step.call_count,
        'number': step.ticket_id.number,
        'label': _dump_label(step.ticket_id, shows_label),
        'queue_public_label': step.queue_id.public_label,
        'destination': dump_destination(step),
        # A postponed ticket that is called again counts from 1, so a call is told apart by its time too.
        'called_at': iso(step.called_at),
    }


def _dump_label(ticket, shows_label):
    return (ticket.display_label or None) if shows_label else None


def dump_kiosk_config(config):
    return {
        'branch_name': config['branch_name'],
        'walk_in': config['walk_in'],
        'check_in': config['check_in'],
        'queues': [_dump_public_service(row) for row in config['queues']],
        'priorities': [
            {'id': priority.id, 'name_ar': priority.name_ar, 'name_en': priority.name_en}
            for priority in config['priorities']
        ],
    }


def dump_entry_config(config):
    return {
        'branch_name': config['branch_name'],
        'queues': [_dump_public_service(row) for row in config['queues']],
    }


def _dump_public_service(row):
    return {
        'id': row['queue'].id,
        'public_label': row['queue'].public_label,
        'issuing_open': row['issuing_open'],
        'waiting': row['waiting'],
        'estimated_wait_minutes': row['estimated_wait_minutes'],
    }


def dump_public_issued(ticket):
    return {
        'access': dump_access(ticket),
        'slip': dump_slip(ticket.env['liwan.queue.board']._liwan_slip(ticket)),
    }


def dump_public_ticket(view):
    ticket, step = view['ticket'], view['step']
    return {
        'number': ticket.number,
        'branch_name': view['branch_name'],
        'queue_public_label': step.queue_id.public_label,
        # The current step leaves only with its ticket.
        'state': 'closed' if step.state == 'left' else step.state,
        'label': _dump_label(ticket, view['shows_label']),
        'destination': dump_destination(step) if step.state in OCCUPYING_STATES else None,
        'waiting_ahead': view['waiting_ahead'],
        'estimated_wait_minutes': view['estimated_wait_minutes'],
        'can_cancel': step.state == 'waiting',
    }


def parse_public_issue(payload):
    """``{'queue_id', 'priority_id', 'request_key'}`` of an issue body; ``priority_id`` is None when left out."""
    require_fields(payload, ('queue_id', 'request_key'))
    return {
        'queue_id': parse_whole_number(payload['queue_id'], 'queue_id', ID_RANGE),
        'priority_id': parse_whole_number(payload['priority_id'], 'priority_id', ID_RANGE) if 'priority_id' in payload else None,
        'request_key': parse_request_key(payload['request_key']),
    }
