# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_hr.models.expense_settings import (
    AMOUNT_FIELDS,
    CLAIM_APPROVALS,
    CUSTODY_MODES,
    POLICY_FIELDS,
    RECEIPT_POLICIES,
)
from odoo.addons.liwan_hr.serializers.assets.common import optional_id, reject_unknown

CHOICES = {
    'claim_approval': CLAIM_APPROVALS,
    'receipt_required': RECEIPT_POLICIES,
    'custody': CUSTODY_MODES,
}


def dump_settings(row):
    """The policy of ``row``: the company's saved record, or an unsaved one holding the defaults (revision 0)."""
    return {
        'claim_approval': row.claim_approval,
        'claim_threshold': row.claim_threshold or None,
        'process': {'id': row.process_id.id, 'name': row.process_id.name} if row.process_id else None,
        'receipt_required': row.receipt_required,
        'receipt_threshold': row.receipt_threshold or None,
        'custody': row.custody,
        'custody_limit_per_employee': row.custody_limit_per_employee or None,
        'currency': row.currency_id.name,
        'revision': row.revision if row.id else 0,
    }


def _amount(value, field):
    """A positive amount, or None for "not set" (stored as 0)."""
    if value is None:
        return 0.0
    if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
        raise ApiError(422, 'invalid', f'{field} must be a positive amount or null', field=field)
    return float(value)


def parse_settings_revision(payload):
    """The revision of the settings the caller read; 0 is a company that never saved them."""
    revision = payload.get('revision')
    if type(revision) is not int or revision < 0:
        raise ApiError(422, 'invalid', 'revision must be a nonnegative integer', field='revision')
    return revision


def parse_settings_patch(payload, current):
    """The whole policy after applying the fields ``payload`` sends over ``current``, plus the revision it read."""
    reject_unknown(payload, (*POLICY_FIELDS, 'revision'))
    revision = parse_settings_revision(payload)
    if not set(payload) - {'revision'}:
        raise ApiError(422, 'invalid', 'send at least one field to change', field='claim_approval')
    vals = {name: current[name] for name in POLICY_FIELDS if name != 'process_id'}
    vals['process_id'] = current.process_id.id or False
    for name, choices in CHOICES.items():
        if name in payload:
            if payload[name] not in choices:
                raise ApiError(422, 'invalid', f"choose one of {', '.join(choices)}", field=name)
            vals[name] = payload[name]
    for name in AMOUNT_FIELDS:
        if name in payload:
            vals[name] = _amount(payload[name], name)
    if 'process_id' in payload:
        vals['process_id'] = optional_id(payload['process_id'], 'process_id')
    return vals, revision
