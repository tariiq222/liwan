# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_payments.models.payments_settings import (
    DEFAULT_EXPIRY_MINUTES,
    DEFAULT_STATEMENT_OPTIONS,
    EXPIRY_RANGE,
)
from odoo.addons.liwan_payments.models.refund_policy import (
    COMPANY_POLICIES,
    DEFAULT_AMOUNTS,
    DEFAULT_POLICY,
    REFUND_AMOUNTS,
)

WRITABLE = {'revision', 'unpaid_order_expiry_minutes', 'invoice_when_paid', 'refund_policy', 'refund_amounts', 'system_admin_links', *DEFAULT_STATEMENT_OPTIONS}
CHOICES = {
    'refund_policy': {value for value, _label in COMPANY_POLICIES},
    'refund_amounts': {value for value, _label in REFUND_AMOUNTS},
}


def dump_settings(row, invoice_when_paid, statement_options):
    """The company's saved settings, or the defaults (revision 0) while it has no row.

    Whether the establishment charges tax and whether a typed price includes it are the establishment's own tax
    choice (``liwan_vat_registered`` on the root company, stock's ``account_price_include``), not payments settings.
    ``statement_options`` are the root company's, shown to its branches too.
    """
    return {
        'unpaid_order_expiry_minutes': row.unpaid_order_expiry_minutes if row else DEFAULT_EXPIRY_MINUTES,
        'invoice_when_paid': invoice_when_paid,
        'refund_policy': row.refund_policy if row else DEFAULT_POLICY,
        'refund_amounts': row.refund_amounts if row else DEFAULT_AMOUNTS,
        'system_admin_links': row.system_admin_links if row else False,
        **statement_options,
        'revision': row.revision if row else 0,
    }


def parse_settings(payload):
    """A PATCH body as ``{'revision': n, 'values': {...}}`` for the company row, plus ``invoice_when_paid`` if sent."""
    unknown = sorted(set(payload) - WRITABLE)
    if unknown:
        raise ApiError(422, 'invalid', 'field is not writable', field=unknown[0])
    revision = payload.get('revision')
    if type(revision) is not int or revision < 0:
        raise ApiError(422, 'invalid', 'revision must be a nonnegative integer', field='revision')
    if not set(payload) - {'revision'}:
        raise ApiError(422, 'invalid', 'at least one field is required')
    parsed = {'revision': revision, 'values': {}}
    if 'unpaid_order_expiry_minutes' in payload:
        minutes = payload['unpaid_order_expiry_minutes']
        low, high = EXPIRY_RANGE
        if type(minutes) is not int or not low <= minutes <= high:
            raise ApiError(422, 'invalid', 'must be a whole number from %d to %d' % EXPIRY_RANGE, field='unpaid_order_expiry_minutes')
        parsed['values']['unpaid_order_expiry_minutes'] = minutes
    for field, choices in CHOICES.items():
        if field in payload:
            if not isinstance(payload[field], str) or payload[field] not in choices:
                raise ApiError(422, 'invalid', 'must be one of %s' % ', '.join(sorted(choices)), field=field)
            parsed['values'][field] = payload[field]
    if 'invoice_when_paid' in payload:
        parsed['invoice_when_paid'] = _boolean(payload, 'invoice_when_paid')
    for field in ('system_admin_links', *DEFAULT_STATEMENT_OPTIONS):
        if field in payload:
            parsed['values'][field] = _boolean(payload, field)
    return parsed


def _boolean(payload, field):
    if type(payload[field]) is not bool:
        raise ApiError(422, 'invalid', 'must be true or false', field=field)
    return payload[field]
