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

from odoo.addons.liwan_api.controllers.common import requires_feature
from odoo.addons.liwan_helpdesk.models.key_scopes import SCOPE
from odoo.addons.liwan_helpdesk.serializers.intake import parse_request
from odoo.addons.liwan_integrations_sa.controllers.integration import (
    integration_key,
    integration_route,
)
from odoo.addons.liwan_integrations_sa.models.errors import IntegrationRefused

ENGLISH = 'en'


def answer_language():
    """``en`` when the first tag of ``Accept-Language`` is English, else ``ar``."""
    first = (request.httprequest.headers.get('Accept-Language') or '').split(',')[0].split(';')[0].strip().lower()
    return ENGLISH if first == ENGLISH or first.startswith(ENGLISH + '-') else 'ar'


def key_customer(key):
    """The key's customer, or the single refusal when it is archived or no longer a contact of the key's company.

    A customer moved to another company or to none is outside the machine identity's contact rule, so reading it
    raises an access error: that is the same refusal.
    """
    customer = key._liwan_customer()
    try:
        usable = customer.active and customer.company_id == key.company_id
    except AccessError as error:
        raise IntegrationRefused() from error
    if not usable:
        raise IntegrationRefused()
    return customer


class HelpdeskIntakeController(http.Controller):

    @integration_route('/api/v1/integration/helpdesk/tickets', scope=SCOPE, methods=['POST'])
    @requires_feature('helpdesk.enabled')
    def create_ticket(self, **_):
        key = integration_key()
        intake = key._liwan_require_bound('liwan.helpdesk.intake', key.bound_res_id)
        customer = key_customer(key)
        values = parse_request(request.get_json_data())
        ticket = intake._liwan_open_ticket(customer, values)
        request_type = request.env['liwan.helpdesk.request.type']._liwan_for(intake.company_id, values['type'])
        return request.make_json_response({
            'ticket_number': ticket.number,
            'follow_up_url': request.env['liwan.helpdesk.portal']._liwan_url(ticket),
            'next_step': request_type.next_step_en if answer_language() == ENGLISH else request_type.next_step_ar,
        }, status=201)
