# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import api_handler, requires_feature
from odoo.addons.liwan_queue.controllers.public_common import (
    answered,
    body_token,
    charge,
    open_service,
    public_refusals,
)
from odoo.addons.liwan_queue.serializers.payload import reject_unknown
from odoo.addons.liwan_queue.serializers.queue_public import (
    dump_entry_config,
    dump_public_issued,
    dump_public_ticket,
    parse_public_issue,
)

ENTRY_PATH = '/api/v1/public/queue/entry'
TICKET_PATH = '/api/v1/public/queue/tickets/<int:ticket_id>'
# Requests a minute on the shared public counter. A ticket has one holder; a branch entry is one link for everybody there.
TICKET_COUNTER = 'queue.ticket'
TICKET_LIMIT = 30
ENTRY_READ_COUNTER = 'queue.entry.read'
ENTRY_READ_LIMIT = 600
ENTRY_ISSUE_COUNTER = 'queue.entry.issue'
ENTRY_ISSUE_LIMIT = 30


def _open_branch(payload, scope, limit):
    """The settings of the branch the body's token opens, with this request charged to its budget SCOPE."""
    settings = request.env['liwan.queue.guest']._liwan_branch(payload.get('branch_id'), body_token(payload))
    charge(settings, scope, limit)
    return settings


def _open_ticket(ticket_id, payload):
    """The ticket the body's token opens, with this request charged to its budget."""
    ticket = request.env['liwan.queue.guest']._liwan_ticket(ticket_id, body_token(payload))
    charge(ticket, TICKET_COUNTER, TICKET_LIMIT)
    return ticket


@answered
def _entry_config(company):
    return dump_entry_config(company.env['liwan.queue.board']._liwan_entry_config(company))


@answered
def _issue_to_phone(company, payload):
    values = parse_public_issue(payload)
    service, issuer = company.env['liwan.queue.service'], f'entry-{company.id}'
    # A repeat is answered first: what was issued stays issued, also when the service closed since.
    ticket = service._liwan_issued(issuer, values['request_key'])
    if not ticket:
        queues = company.env['liwan.queue.queue'].search([('company_id', '=', company.id)])
        ticket = service._liwan_issue(
            open_service(queues, values['queue_id']), source='mobile', issuer=issuer, request_key=values['request_key'],
        )
    return dump_public_issued(ticket)


@answered
def _view_ticket(ticket):
    return _dump_view(ticket)


@answered
def _cancel_waiting(ticket):
    service = ticket.env['liwan.queue.service']
    # Staff may also cancel a called ticket, a visitor may not: the lock keeps it waiting until it is cancelled.
    service._liwan_locked_step(ticket.step_ids[-1:], ('waiting',))
    return _dump_view(service._liwan_cancel(ticket))


def _dump_view(ticket):
    return dump_public_ticket(ticket.env['liwan.queue.board']._liwan_public_ticket(ticket))


class QueuePublicVisitorsController(http.Controller):
    """What a visitor does from a phone: with the branch's token take a ticket, with the ticket's own follow or cancel it."""

    @http.route(ENTRY_PATH, type='json2', auth='public', methods=['POST'], readonly=False, save_session=False)
    @api_handler
    @public_refusals
    @requires_feature('queue.enabled', 'queue.mobile', operation='read')
    def entry_config(self, **payload):
        reject_unknown(payload, ('branch_id', 'token'))
        return _entry_config(_open_branch(payload, ENTRY_READ_COUNTER, ENTRY_READ_LIMIT).company_id)

    @http.route(ENTRY_PATH + '/tickets', type='json2', auth='public', methods=['POST'], readonly=False, save_session=False)
    @api_handler
    @public_refusals
    @requires_feature('queue.enabled', 'queue.mobile', operation='write')
    def entry_issue(self, **payload):
        reject_unknown(payload, ('branch_id', 'token', 'queue_id', 'request_key'))
        return _issue_to_phone(_open_branch(payload, ENTRY_ISSUE_COUNTER, ENTRY_ISSUE_LIMIT).company_id, payload)

    @http.route(TICKET_PATH, type='json2', auth='public', methods=['POST'], readonly=False, save_session=False)
    @api_handler
    @public_refusals
    @requires_feature('queue.enabled', 'queue.mobile', operation='read')
    def public_ticket(self, ticket_id, **payload):
        reject_unknown(payload, ('token',))
        return _view_ticket(_open_ticket(ticket_id, payload))

    @http.route(TICKET_PATH + '/cancel', type='json2', auth='public', methods=['POST'], readonly=False, save_session=False)
    @api_handler
    @public_refusals
    @requires_feature('queue.enabled', 'queue.mobile', operation='write')
    def public_ticket_cancel(self, ticket_id, **payload):
        reject_unknown(payload, ('token',))
        return _cancel_waiting(_open_ticket(ticket_id, payload))
