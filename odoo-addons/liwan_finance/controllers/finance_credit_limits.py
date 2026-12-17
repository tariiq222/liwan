# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from .finance_settings import _require_held_here
from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_finance.models.credit_limit import (
    apply_partner_credit_limit,
    find_credit_limit_partner,
    partner_open_cheque_amount,
)
from odoo.addons.liwan_finance.models.finance_settings import SETUP_MANAGE, SETUP_READ
from odoo.addons.liwan_finance.serializers.credit_limit import (
    dump_partner_credit_limit,
    parse_partner_credit_limit_patch,
)

PARTNERS_READ = 'finance.partners.read'
PARTNERS_MANAGE = 'finance.partners.manage'
PAYMENTS_READ = 'finance.payments.read'


def _can_manage_partner_credit_limit():
    settings = request.env['liwan.finance.settings']
    return bool(
        settings._liwan_holds(PARTNERS_MANAGE)
        and settings._liwan_holds(SETUP_MANAGE)
        and settings._liwan_can_manage(),
    )


def _can_read_open_cheques():
    """``open_cheque_amount`` covers the root company and all its branches, so only a holder of ``finance.payments.read``
    in the root company itself (a member of it) sees it: the root's grant is read from the root's own session, as
    ``_liwan_can_manage`` reads the parent's."""
    root = request.env.company.root_id
    if root not in request.env.user.company_ids:
        return False
    return bool(request.env['liwan.access.service'].with_company(root)._liwan_has_capability(
        request.env.user, PAYMENTS_READ, company=root,
    ))


def _dump(partner, can_manage):
    company = request.env.company
    open_cheques = partner_open_cheque_amount(partner, company) if _can_read_open_cheques() else None
    return dump_partner_credit_limit(partner, company, can_manage, open_cheques)


class FinanceCreditLimitsController(http.Controller):

    @http.route(
        '/api/v1/finance/partners/<int:partner_id>/credit-limit',
        type='json2', auth='user', methods=['GET'], readonly=True,
    )
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    @requires_capability(PARTNERS_READ, SETUP_READ)
    def get_partner_credit_limit(self, partner_id, **_):
        """Read a commercial party's configured credit limit in the exact working company."""
        _require_held_here(PARTNERS_READ)
        _require_held_here(SETUP_READ)
        partner = find_credit_limit_partner(request.env, partner_id)
        return _dump(partner, _can_manage_partner_credit_limit())

    @http.route(
        '/api/v1/finance/partners/<int:partner_id>/credit-limit',
        type='json2', auth='user', methods=['PATCH'], readonly=False,
    )
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability(PARTNERS_MANAGE, SETUP_MANAGE)
    def patch_partner_credit_limit(self, partner_id, **payload):
        """Set a custom override or reset to the company fallback credit limit for a commercial party."""
        _require_held_here(PARTNERS_MANAGE)
        _require_held_here(SETUP_MANAGE)
        if not request.env['liwan.finance.settings']._liwan_can_manage():
            raise ApiError(403, 'forbidden', 'Company and parent setup rights are required.')
        find_credit_limit_partner(request.env, partner_id)
        parsed = parse_partner_credit_limit_patch(payload, request.env.company)
        partner = apply_partner_credit_limit(request.env, partner_id, parsed)
        return _dump(partner, True)
