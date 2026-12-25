# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The machine route of Finance under /api/v1/integration/ (spec section 17, owner decision F).

It authenticates by integration key alone (``integration_route``): the guard of ``liwan_integrations_sa`` has already
checked the key, its scope and the feature, and answers every refusal with its single 404. The handler runs as the
machine identity inside the key's company, which reads the announcements and nothing else of Finance, with no elevation.
"""
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import requires_feature
from odoo.addons.liwan_finance.models.integration_registry import (
    SCOPE_PAID_INVOICES_READ,
)
from odoo.addons.liwan_finance.serializers.paid_invoice import dump_paid_invoice
from odoo.addons.liwan_integrations_sa.controllers.integration import integration_route
from odoo.addons.liwan_integrations_sa.controllers.pull import (
    parse_pull_query,
    refuse_bound_key,
)


class FinanceIntegrationController(http.Controller):

    @integration_route('/api/v1/integration/finance/paid-invoices', scope=SCOPE_PAID_INVOICES_READ, methods=['GET'])
    @requires_feature('finance.enabled', operation='read')
    def pull_paid_invoices(self, **_):
        refuse_bound_key()
        updated_since, after_id, limit = parse_pull_query(request.httprequest.args)
        found, total = request.env['liwan.finance.paid.announcement']._liwan_pull_announcements(updated_since, after_id, limit)
        return {'items': [dump_paid_invoice(announcement) for announcement in found], 'total': total}
