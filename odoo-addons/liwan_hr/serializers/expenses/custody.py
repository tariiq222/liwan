# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.controllers.common import ApiError, parse_positive_int
from odoo.addons.liwan_api.serializers.common import iso, ref
from odoo.addons.liwan_hr.serializers.assets.common import reject_unknown
from odoo.addons.liwan_hr.serializers.warnings.warning import parse_revision


def dump_return(row):
    return {
        'id': row.id,
        'date': row.date.isoformat(),
        'amount': row.amount,
        'note': row.note or None,
        'finance': row._liwan_finance_view(),
    }


def dump_custody(row):
    """The whitelisted shape of one custody; only the returns that moved money are listed, as the balance counts them."""
    return {
        'id': row.id,
        'name': row.name,
        'employee': ref(row.employee_id),
        'amount': row.amount,
        'purpose': row.purpose,
        'state': row.state,
        'issued_at': iso(row.issued_at),
        'balance': row.balance,
        'currency': row.currency_id.name,
        'returns': [dump_return(entry) for entry in row._liwan_posted_returns()],
        'allowed_actions': row._liwan_allowed_actions(),
        'finance': row._liwan_finance_view(),
        'revision': row.revision,
    }


def parse_amount(value):
    """A positive amount."""
    if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
        raise ApiError(422, 'invalid', 'amount must be a positive amount', field='amount')
    return float(value)


def parse_note(value):
    """An optional note, trimmed; None when it is absent."""
    if value is not None and (not isinstance(value, str) or not value.strip()):
        raise ApiError(422, 'invalid', 'note must not be empty', field='note')
    return value.strip() if value else None


def _purpose(value):
    if not isinstance(value, str) or not value.strip():
        raise ApiError(422, 'invalid', 'purpose must not be empty', field='purpose')
    return value.strip()


def parse_custody_create(payload):
    reject_unknown(payload, ('employee_id', 'amount', 'purpose'))
    return {
        'employee_id': parse_positive_int(payload.get('employee_id'), 'employee_id'),
        'amount': parse_amount(payload.get('amount')),
        'purpose': _purpose(payload.get('purpose')),
    }


def parse_custody_patch(payload):
    """The revision the caller read and the fields to change (a draft's amount and purpose)."""
    reject_unknown(payload, ('amount', 'purpose', 'revision'))
    revision = parse_revision(payload)
    vals = {}
    if 'amount' in payload:
        vals['amount'] = parse_amount(payload['amount'])
    if 'purpose' in payload:
        vals['purpose'] = _purpose(payload['purpose'])
    if not vals:
        raise ApiError(422, 'invalid', 'send at least one field to change', field='amount')
    return revision, vals
