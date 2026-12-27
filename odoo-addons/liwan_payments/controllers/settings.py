# Part of Odoo. See LICENSE file for full copyright and licensing details.
from psycopg2.errors import UniqueViolation

from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_payments.models.access_service import SETTINGS_MANAGE
from odoo.addons.liwan_payments.models.payments_settings import (
    DEFAULT_STATEMENT_OPTIONS,
)
from odoo.addons.liwan_payments.serializers.settings import (
    dump_settings,
    parse_settings,
)

FEATURE = 'payments.enabled'
STALE_MESSAGE = 'payments settings changed; reload before saving'


class PaymentSettingsController(http.Controller):
    """The current company's payments settings, plus the tenant-wide one (invoice when paid) and the root company's two (statement portal)."""

    @http.route('/api/v1/payments/settings', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(FEATURE, operation='read')
    @requires_capability(SETTINGS_MANAGE)
    def get_settings(self, **_):
        return self._dump(request.env['liwan.payments.settings']._liwan_for(request.env.company))

    @http.route('/api/v1/payments/settings', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def patch_settings(self, **payload):
        parsed = parse_settings(payload)
        revision = parsed['revision']
        rooted = sorted(DEFAULT_STATEMENT_OPTIONS.keys() & parsed['values'].keys())
        if rooted and request.env.company != request.env.company.root_id:
            raise ApiError(422, 'root_company_required', 'the statement portal is set in the root company', field=rooted[0])
        model = request.env['liwan.payments.settings']
        row = model._liwan_for(request.env.company)
        if revision != (row.revision if row else 0):
            raise ApiError(409, 'conflict', STALE_MESSAGE)
        if 'invoice_when_paid' in parsed:
            model._liwan_set_invoice_when_paid(parsed['invoice_when_paid'])
        try:
            with request.env.cr.savepoint():
                if row:
                    row.write({**parsed['values'], 'revision': revision + 1})
                else:
                    row = model.create({**parsed['values'], 'company_id': request.env.company.id})
        except UniqueViolation as error:
            raise ApiError(409, 'conflict', STALE_MESSAGE) from error
        return self._dump(row)

    @staticmethod
    def _dump(row):
        model = request.env['liwan.payments.settings']
        return dump_settings(row, model._liwan_invoices_when_paid(), model._liwan_statement_options(request.env.company))
