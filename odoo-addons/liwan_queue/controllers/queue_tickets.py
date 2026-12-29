# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.fields import Domain
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    parse_bool_arg,
    parse_page,
    parse_positive_int,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_api.serializers.common import parse_iso_date
from odoo.addons.liwan_queue.controllers.queue_config import get_company_record
from odoo.addons.liwan_queue.models.access_service import (
    BOARD_READ,
    PERMISSIONS,
    TICKETS_CALL,
    TICKETS_ISSUE,
)
from odoo.addons.liwan_queue.serializers.queue_ticket import (
    dump_access,
    dump_slip,
    dump_ticket,
    dump_tickets,
    parse_issue,
    parse_transfer,
)


def caller_capabilities():
    """The queue capabilities the caller holds in the working company."""
    access = request.env['liwan.access.service']
    return frozenset(key for key in PERMISSIONS if access._liwan_has_capability(request.env.user, key))


def _ticket_domain(args):
    """The tickets of one branch day; one and the same step meets both ``queue_id`` and ``step_state``."""
    company = request.env.company
    day = parse_iso_date(args.get('day'), 'day') or request.env['liwan.queue.settings']._liwan_today(company)
    domain = Domain('company_id', '=', company.id) & Domain('day', '=', day)
    is_open = parse_bool_arg(args, 'open', default=None)
    if is_open is not None:
        domain &= Domain('state', '=', 'open' if is_open else 'closed')
    step = Domain.TRUE
    if 'queue_id' in args:
        step &= Domain('queue_id', '=', parse_positive_int(args['queue_id'], 'queue_id'))
    if 'step_state' in args:
        step &= Domain('state', '=', _step_state(args['step_state']))
    return domain if step.is_true() else domain & Domain('step_ids', 'any', step)


def _step_state(value):
    states = request.env['liwan.queue.ticket.step']._fields['state'].get_values(request.env)
    if value not in states:
        raise ApiError(422, 'invalid', 'choose one of: %s' % ', '.join(states), field='step_state')
    return value


def _current_step(ticket_id):
    return get_company_record('liwan.queue.ticket', ticket_id).step_ids[-1:]


def _dump_step_ticket(step):
    return dump_ticket(step.ticket_id, caller_capabilities())


class QueueTicketsController(http.Controller):

    @http.route('/api/v1/queue/tickets', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('queue.enabled', operation='read')
    @requires_capability(BOARD_READ)
    def list_tickets(self, **_):
        args = request.httprequest.args
        domain = _ticket_domain(args)
        limit, offset = parse_page(args)
        Ticket = request.env['liwan.queue.ticket']
        return {
            'items': dump_tickets(Ticket.search(domain, limit=limit, offset=offset), caller_capabilities()),
            'total': Ticket.search_count(domain),
        }

    @http.route('/api/v1/queue/tickets/<int:ticket_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('queue.enabled', operation='read')
    @requires_capability(BOARD_READ)
    def get_ticket(self, ticket_id, **_):
        return dump_ticket(get_company_record('liwan.queue.ticket', ticket_id), caller_capabilities())

    @http.route('/api/v1/queue/tickets', type='json2', auth='user', methods=['POST'])
    @api_handler
    @requires_feature('queue.enabled', operation='write')
    @requires_capability(TICKETS_ISSUE)
    def issue_ticket(self, **payload):
        values = parse_issue(payload)
        priority_id = values['priority_id']
        # The service checks both ids in the working company, after it looked for the ticket of a repeated request.
        ticket = request.env['liwan.queue.service']._liwan_issue(
            request.env['liwan.queue.queue'].browse(values['queue_id']),
            source='reception',
            priority_class='special' if priority_id else 'walk_in',
            priority=request.env['liwan.queue.priority'].browse(priority_id) if priority_id else None,
            issuer=f'user-{request.env.uid}',
            request_key=values['request_key'],
        )
        return {
            'ticket': dump_ticket(ticket, caller_capabilities()),
            'access': dump_access(ticket),
            'slip': dump_slip(request.env['liwan.queue.board']._liwan_slip(ticket)),
        }

    @http.route('/api/v1/queue/tickets/<int:ticket_id>/recall', type='json2', auth='user', methods=['POST'])
    @api_handler
    @requires_feature('queue.enabled', operation='write')
    @requires_capability(TICKETS_CALL)
    def recall_ticket(self, ticket_id, **_):
        return _dump_step_ticket(request.env['liwan.queue.service']._liwan_recall(_current_step(ticket_id)))

    @http.route('/api/v1/queue/tickets/<int:ticket_id>/postpone', type='json2', auth='user', methods=['POST'])
    @api_handler
    @requires_feature('queue.enabled', operation='write')
    @requires_capability(TICKETS_CALL)
    def postpone_ticket(self, ticket_id, **_):
        return _dump_step_ticket(request.env['liwan.queue.service']._liwan_postpone(_current_step(ticket_id)))

    @http.route('/api/v1/queue/tickets/<int:ticket_id>/start', type='json2', auth='user', methods=['POST'])
    @api_handler
    @requires_feature('queue.enabled', operation='write')
    @requires_capability(TICKETS_CALL)
    def start_ticket(self, ticket_id, **_):
        return _dump_step_ticket(request.env['liwan.queue.service']._liwan_start(_current_step(ticket_id)))

    @http.route('/api/v1/queue/tickets/<int:ticket_id>/finish', type='json2', auth='user', methods=['POST'])
    @api_handler
    @requires_feature('queue.enabled', operation='write')
    @requires_capability(TICKETS_CALL)
    def finish_ticket(self, ticket_id, **_):
        return _dump_step_ticket(request.env['liwan.queue.service']._liwan_finish(_current_step(ticket_id)))

    @http.route('/api/v1/queue/tickets/<int:ticket_id>/no-show', type='json2', auth='user', methods=['POST'])
    @api_handler
    @requires_feature('queue.enabled', operation='write')
    @requires_capability(TICKETS_CALL)
    def mark_no_show(self, ticket_id, **_):
        return _dump_step_ticket(request.env['liwan.queue.service']._liwan_no_show(_current_step(ticket_id)))

    @http.route('/api/v1/queue/tickets/<int:ticket_id>/transfer', type='json2', auth='user', methods=['POST'])
    @api_handler
    @requires_feature('queue.enabled', operation='write')
    @requires_capability(TICKETS_ISSUE, TICKETS_CALL, match='any')
    def transfer_ticket(self, ticket_id, **payload):
        step = _current_step(ticket_id)
        queue = request.env['liwan.queue.queue'].browse(parse_transfer(payload))
        service = request.env['liwan.queue.service']
        # The gate accepts either capability; which of them is enough depends on the state of the step.
        if not service._liwan_action_capabilities(step, 'transfer') & caller_capabilities():
            raise ApiError(403, 'forbidden', f'{TICKETS_CALL} capability is required once the ticket is called')
        return _dump_step_ticket(service._liwan_transfer(step, queue))

    @http.route('/api/v1/queue/tickets/<int:ticket_id>/cancel', type='json2', auth='user', methods=['POST'])
    @api_handler
    @requires_feature('queue.enabled', operation='write')
    @requires_capability(TICKETS_ISSUE)
    def cancel_ticket(self, ticket_id, **_):
        ticket = get_company_record('liwan.queue.ticket', ticket_id)
        return dump_ticket(request.env['liwan.queue.service']._liwan_cancel(ticket), caller_capabilities())
