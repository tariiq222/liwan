# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_finance.models.credit_limit import (
    default_credit_limit,
    validate_credit_limit_amount,
)

RESET_KEYS = frozenset({'expected_credit_limit', 'expected_default_credit_limit', 'use_partner_credit_limit'})
OVERRIDE_KEYS = RESET_KEYS | {'credit_limit'}


def dump_partner_credit_limit(partner, company, can_manage, open_cheque_amount):
    """Strict configured partner credit limit shape; never includes balances, exposure or CE warning text.

    ``open_cheque_amount`` is the uncollected incoming cheque amount of the main company and its branches that the exposure
    adds on top of the receivable; it is 0 when no credit check applies to the partner and ``null`` unless the caller holds
    ``finance.payments.read`` in the main company and in every active branch.
    """
    partner.ensure_one()
    company.ensure_one()
    scoped = partner.with_company(company).with_context(allowed_company_ids=[company.id])
    currency = company.currency_id
    return {
        'partner_id': scoped.id,
        'currency': currency.name,
        'credit_limit': currency.round(scoped.credit_limit) + 0.0,
        'use_partner_credit_limit': bool(scoped.use_partner_credit_limit),
        'account_default_credit_limit': default_credit_limit(scoped.env, company),
        'open_cheque_amount': open_cheque_amount,
        'can_manage': bool(can_manage),
    }


def parse_partner_credit_limit_patch(payload, company):
    """Parse strict discriminated PATCH body for ``/api/v1/finance/partners/<id>/credit-limit``."""
    use_custom = payload.get('use_partner_credit_limit')
    if not isinstance(use_custom, bool):
        raise ApiError(422, 'invalid', 'use_partner_credit_limit must be true or false', field='use_partner_credit_limit')
    allowed = OVERRIDE_KEYS if use_custom else RESET_KEYS
    unknown = sorted(set(payload) - allowed)
    if unknown:
        raise ApiError(422, 'invalid', f'field {unknown[0]!r} is not accepted', field=unknown[0])
    currency = company.currency_id
    expected_credit_limit = validate_credit_limit_amount(
        payload.get('expected_credit_limit'), 'expected_credit_limit', currency,
    )
    expected_default_credit_limit = validate_credit_limit_amount(
        payload.get('expected_default_credit_limit'), 'expected_default_credit_limit', currency,
    )
    parsed = {
        'expected_credit_limit': expected_credit_limit,
        'expected_default_credit_limit': expected_default_credit_limit,
        'use_partner_credit_limit': use_custom,
    }
    if use_custom:
        if 'credit_limit' not in payload:
            raise ApiError(422, 'invalid', 'credit_limit is required when use_partner_credit_limit is true', field='credit_limit')
        parsed['credit_limit'] = validate_credit_limit_amount(payload['credit_limit'], 'credit_limit', currency)
    return parsed
