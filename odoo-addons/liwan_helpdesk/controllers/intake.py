# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""``/api/v1/integration/helpdesk/tickets``: a product opens a ticket of its own customer through its integration key.

The key is the whole credential: ``integration_route`` has already checked its scope, its bound intake and the
features, and every refusal is the single 404 of the integration namespace. The request names no customer; the ticket
belongs to the key's own, and a key whose customer is gone or archived is refused like an unknown one. The answer is the
three things the sender shows its user and nothing else of the ticket.
"""
from odoo import http
from odoo.exceptions import AccessError
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    chooses_company,
    requires_feature,
)
from odoo.addons.liwan_helpdesk.models.helpdesk_request_type import (
    ARABIC,
    ENGLISH,
)
from odoo.addons.liwan_helpdesk.models.key_scopes import SCOPE
from odoo.addons.liwan_helpdesk.serializers.intake import parse_request
from odoo.addons.liwan_integrations_sa.controllers.integration import (
    integration_key,
    integration_route,
)
from odoo.addons.liwan_integrations_sa.models.errors import IntegrationRefused


def answer_language():
    """``en`` when the first tag of ``Accept-Language`` is English, else ``ar``."""
    first = (request.httprequest.headers.get('Accept-Language') or '').split(',')[0].split(';')[0].strip().lower()
    return ENGLISH if first == ENGLISH or first.startswith(ENGLISH + '-') else ARABIC


def json_body():
    """The decoded JSON of the request, or 422 when there is none (an unparsable one never reaches a route)."""
    try:
        return request.get_json_data()
    except ValueError as error:
        raise ApiError(422, 'invalid', 'Invalid request fields.') from error


def key_customer(key):
    """The key's active customer: a company-local contact or its explicitly bound shared commercial party.

    A customer moved to another company is outside the machine identity's contact rule, so reading it
    raises an access error: that is the same refusal.
    """
    customer = key._liwan_customer()
    try:
        usable = customer.active and (
            customer.company_id == key.company_id or (not customer.company_id and customer.liwan_party)
        )
    except AccessError as error:
        raise IntegrationRefused() from error
    if not usable:
        raise IntegrationRefused()
    return customer


class HelpdeskIntakeController(http.Controller):

    @integration_route('/api/v1/integration/helpdesk/tickets', scope=SCOPE, methods=['POST'])
    @requires_feature('helpdesk.enabled')
    # The body is validated field by field below, so a ``company_id`` in it is an unknown field (422), not the
    # generic foreign-company 404 that ``api_handler`` would answer first: the key alone decides the company.
    @chooses_company
    def create_ticket(self, **_):
        key = integration_key()
        intake = key._liwan_require_bound('liwan.helpdesk.intake', key.bound_res_id)
        customer = key_customer(key)
        values = parse_request(json_body())
        request_type = request.env['liwan.helpdesk.request.type']._liwan_for(intake.company_id, values['type'])
        ticket = intake._liwan_open_ticket(customer, request_type, values)
        return request.make_json_response({
            'ticket_number': ticket.number,
            'follow_up_url': request.env['liwan.helpdesk.portal']._liwan_url(ticket),
            'next_step': request_type._liwan_next_step(answer_language()),
        }, status=201)
