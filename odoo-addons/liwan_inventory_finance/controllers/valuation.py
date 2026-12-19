# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The valuation state and the periodic stock closing under ``/api/v1/inventory/valuation``.

Reads need ``inventory.stock.read`` and ``finance.closing.read``; posting the closing needs
``inventory.stock.manage`` and ``finance.closing.manage``, whose group posts the entry itself, with no
sudo. A branch session closes only its own books; the root manager does not close branches from here.
"""
from odoo import fields, http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_inventory.models.access_service import STOCK_MANAGE, STOCK_READ
from odoo.addons.liwan_inventory.serializers.parsing import invalid, refuse_unknown
from odoo.addons.liwan_inventory_finance.serializers.valuation import (
    dump_closing_post,
    dump_closing_preview,
    dump_valuation_state,
)

CLOSING_READ = 'finance.closing.read'
CLOSING_MANAGE = 'finance.closing.manage'


def parse_day(value, field):
    """``value`` as a calendar day, or 422 ``invalid`` on ``field``."""
    if not isinstance(value, str):
        invalid(field, f'{field} must be a YYYY-MM-DD date')
    try:
        return fields.Date.to_date(value)
    except ValueError:
        invalid(field, f'{field} must be a YYYY-MM-DD date')


def _can_close():
    access = request.env['liwan.access.service']
    return all(access._liwan_has_capability(request.env.user, key) for key in (STOCK_MANAGE, CLOSING_MANAGE))


class InventoryValuationController(http.Controller):

    @http.route('/api/v1/inventory/valuation', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inventory.enabled', 'finance.enabled', operation='read')
    @requires_capability(STOCK_READ, CLOSING_READ)
    def read_valuation(self, **_):
        settings = request.env['liwan.inventory.settings']
        root = request.env['liwan.entitlement.service']._liwan_profile().root_company_id
        in_use = settings._liwan_valuation_in_use_counts(root)
        return dump_valuation_state(request.env.company, in_use, settings._liwan_delivery_pickings_enabled(request.env.company), _can_close())

    @http.route('/api/v1/inventory/valuation/closing-preview', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inventory.enabled', 'finance.enabled', operation='read')
    @requires_capability(STOCK_READ, CLOSING_READ)
    def preview_closing(self, **_):
        company = request.env.company
        raw = request.httprequest.args.get('date')
        day = fields.Date.context_today(request.env.user) if not raw else parse_day(raw, 'date')
        lines = company._liwan_closing_lines(day)
        return dump_closing_preview(day, lines, company._liwan_closing_blockers(day))

    @http.route('/api/v1/inventory/valuation/closing', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('inventory.enabled', 'finance.enabled', operation='write')
    @requires_capability(STOCK_MANAGE, CLOSING_MANAGE)
    def post_closing(self, **payload):
        refuse_unknown(payload, {'date', 'digest'})
        digest = payload.get('digest')
        if not isinstance(digest, str) or not digest:
            invalid('digest', 'digest must be the digest of the preview you reviewed')
        day = parse_day(payload['date'], 'date') if 'date' in payload else fields.Date.context_today(request.env.user)
        entry, lines = request.env.company._liwan_post_closing(day, digest)
        return dump_closing_post(entry, lines)
