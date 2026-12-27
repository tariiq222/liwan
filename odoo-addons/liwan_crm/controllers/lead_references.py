# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The lead reference route of integration keys: ``PUT /api/v1/integration/crm/leads/<id>/reference`` (spec section 12).

A key bound to an intake writes only on a lead that intake created or matched, open or closed; every other lead is the
single refusal.
"""
from odoo import http
from odoo.http import request

from odoo.addons.liwan_crm.models.integration_registry import (
    INTAKE_MODEL,
    LEADS_REFERENCE_SCOPE,
)
from odoo.addons.liwan_crm.serializers.reference import parse_reference_body
from odoo.addons.liwan_integrations_sa.controllers.integration import (
    integration_key,
    integration_route,
)
from odoo.addons.liwan_integrations_sa.models.errors import IntegrationRefused


class CrmLeadReferenceController(http.Controller):

    @integration_route(
        '/api/v1/integration/crm/leads/<int:lead_id>/reference', scope=LEADS_REFERENCE_SCOPE, methods=['PUT'],
    )
    def write_reference(self, lead_id, **body):
        key = integration_key()
        intake = key._liwan_require_bound(INTAKE_MODEL, key.bound_res_id)
        lead = intake._liwan_touched_lead(lead_id)
        if not lead:
            raise IntegrationRefused()
        # The dispatcher lays the path argument over the JSON body, so a body key of its name is not in ``body``.
        sent = request.dispatcher.jsonrequest
        if isinstance(sent, dict) and 'lead_id' in sent:
            body['lead_id'] = sent['lead_id']
        values = parse_reference_body(body)
        return {'applied': request.env['liwan.crm.lead.reference']._liwan_report(lead, values)}
