# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re

from odoo.addons.liwan_api.controllers.common import ApiError, parse_positive_int
from odoo.addons.liwan_api.serializers.common import iso
from odoo.addons.liwan_queue.models.queue_transitions import ACTION_STATES
from odoo.addons.liwan_queue.serializers.payload import reject_unknown, require_fields

REQUEST_KEY_PATTERN = r'[A-Za-z0-9_-]{16,64}'


def dump_service_ref(queue):
    return {
        'id': queue.id,
        'name_ar': queue.name_ar,
        'name_en': queue.name_en,
        'public_label': queue.public_label,
        'prefix': queue.prefix,
    }


def dump_destination(step):
    """Where STEP was called to: its service point, or the place a consumer named, or None before the call."""
    if step.point_id:
        return step.point_id._liwan_destination(step.queue_id)
    if step.destination_label:
        return {'ar': step.destination_label, 'en': step.destination_label}
    return None


def dump_step(step):
    point = step.point_id
    return {
        'id': step.id,
        'queue': dump_service_ref(step.queue_id),
        'state': step.state,
        'outcome': step.outcome or None,
        'entered_at': iso(step.entered_at),
        'queued_at': iso(step.queued_at),
        'sent_back': step.sent_back,
        'called_at': iso(step.called_at),
        'call_count': step.call_count,
        # The name through the step: the reader may not read a user who has left their companies.
        'called_by': {'id': step.called_by_id.id, 'name': step.called_by_name} if step.called_by_id else None,
        'point': {'id': point.id, 'label': point.label} if point else None,
        'destination': dump_destination(step),
        'started_at': iso(step.started_at),
        'left_at': iso(step.left_at),
        'auto_closed': step.auto_closed,
        'service_owned': bool(step.env['liwan.queue.links']._liwan_service_owner(step)),
    }


def dump_ticket(ticket, capabilities):
    """One ticket for a caller who holds CAPABILITIES in its company."""
    return dump_tickets(ticket, capabilities)[0]


def dump_tickets(tickets, capabilities):
    promised = tickets.env['liwan.queue.links']._liwan_promised_times(tickets)
    return [_dump_ticket(ticket, capabilities, promised.get(ticket.id)) for ticket in tickets]


def _dump_ticket(ticket, capabilities, promised_at):
    links = ticket.env['liwan.queue.links']
    priority = ticket.priority_id
    return {
        'id': ticket.id,
        'number': ticket.number,
        'day': ticket.day.isoformat(),
        'state': ticket.state,
        'priority_class': ticket.priority_class,
        'priority': {'id': priority.id, 'name_ar': priority.name_ar, 'name_en': priority.name_en} if priority else None,
        'display_label': ticket.display_label or None,
        'source': ticket.source,
        'links': [links._liwan_dump_link(link) for link in ticket.link_ids],
        'promised_at': iso(promised_at),
        'created_at': iso(ticket.create_date),
        'steps': [dump_step(step) for step in ticket.step_ids],
        'actions': _caller_actions(ticket.step_ids[-1:], capabilities),
    }


def _caller_actions(step, capabilities):
    """The actions STEP accepts now that a holder of CAPABILITIES may do."""
    service = step.env['liwan.queue.service']
    allowed = service._liwan_allowed_actions(step)
    return [
        action for action in ACTION_STATES
        if action in allowed and service._liwan_action_capabilities(step, action) & capabilities
    ]


def dump_slip(slip):
    return {
        'number': slip['number'],
        'branch_name': slip['branch_name'],
        'queue_public_label': slip['queue_public_label'],
        'issued_at': iso(slip['issued_at']),
        'heading_ar': slip['heading_ar'],
        'heading_en': slip['heading_en'],
        'footer_ar': slip['footer_ar'],
        'footer_en': slip['footer_en'],
        'paper': slip['paper'],
        'output': slip['output'],
        'waiting_ahead': slip['waiting_ahead'],
        'estimated_wait_minutes': slip['estimated_wait_minutes'],
    }


def dump_access(ticket):
    """What opens the ticket page: only the answer that issues a ticket carries it."""
    return {'ticket_id': ticket.id, 'token': ticket.access_token}


def parse_issue(payload):
    """``{'queue_id', 'priority_id', 'request_key'}`` of an issue body; an optional field left out is None."""
    reject_unknown(payload, ('queue_id', 'priority_id', 'request_key'))
    require_fields(payload, ('queue_id',))
    return {
        'queue_id': parse_positive_int(payload['queue_id'], 'queue_id'),
        'priority_id': parse_positive_int(payload['priority_id'], 'priority_id') if 'priority_id' in payload else None,
        'request_key': parse_request_key(payload['request_key']) if 'request_key' in payload else None,
    }


def parse_request_key(value):
    if not isinstance(value, str) or not re.fullmatch(REQUEST_KEY_PATTERN, value):
        raise ApiError(422, 'invalid', 'must be 16 to 64 of A-Z, a-z, 0-9, _ and -', field='request_key')
    return value


def parse_transfer(payload):
    """The id of the service a transfer body names."""
    reject_unknown(payload, ('queue_id',))
    require_fields(payload, ('queue_id',))
    return parse_positive_int(payload['queue_id'], 'queue_id')


def parse_next(payload):
    """The class a "next" body picks, or None."""
    reject_unknown(payload, ('pick',))
    pick = payload.get('pick')
    if 'pick' in payload and pick not in ('booked', 'walk_in'):
        raise ApiError(422, 'invalid', 'choose one of: booked, walk_in', field='pick')
    return pick
