# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.controllers.common import ApiError, parse_positive_int
from odoo.addons.liwan_api.serializers.common import parse_iso_date
from odoo.addons.liwan_hr.serializers.assets.common import reject_unknown
from odoo.addons.liwan_hr.serializers.warnings.warning import parse_revision

FUNDINGS = ('out_of_pocket', 'custody')
LINE_FIELDS = ('id', 'date', 'category_id', 'description', 'merchant', 'amount')
MAX_DESCRIPTION = 500
MAX_MERCHANT = 200
MAX_REASON = 2000
DECISIONS = {'approve': True, 'refuse': False}


def _date(value, field):
    if value is None:
        raise ApiError(422, 'invalid', f'{field} is required', field=field)
    return parse_iso_date(value, field)


def _text(value, field, maximum):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > maximum:
        raise ApiError(422, 'invalid', f'{field} must be 1 to {maximum} characters', field=field)
    return value.strip()


def _amount(value):
    if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
        raise ApiError(422, 'invalid', 'a line amount must be a positive amount', field='lines')
    return float(value)


def _line(payload):
    if not isinstance(payload, dict):
        raise ApiError(422, 'invalid', 'a line must be an object', field='lines')
    reject_unknown(payload, LINE_FIELDS)
    line = {
        'date': _date(payload.get('date'), 'lines'),
        'category_id': parse_positive_int(payload.get('category_id'), 'lines'),
        'description': _text(payload.get('description'), 'lines', MAX_DESCRIPTION),
        'amount': _amount(payload.get('amount')),
    }
    if 'id' in payload:
        line['id'] = parse_positive_int(payload['id'], 'lines')
    merchant = payload.get('merchant')
    if merchant is not None:
        line['merchant'] = _text(merchant, 'lines', MAX_MERCHANT)
    return line


def _lines(value):
    if not isinstance(value, list):
        raise ApiError(422, 'invalid', 'lines must be a list', field='lines')
    return [_line(item) for item in value]


def _funding(value):
    if value not in FUNDINGS:
        raise ApiError(422, 'invalid', f"funding must be one of {', '.join(FUNDINGS)}", field='funding')
    return value


def _custody_id(value):
    return None if value is None else parse_positive_int(value, 'custody_id')


def parse_claim_create(payload):
    reject_unknown(payload, ('date', 'funding', 'custody_id', 'lines'))
    vals = {
        'date': _date(payload.get('date'), 'date'),
        'funding': _funding(payload.get('funding')),
        'custody_id': _custody_id(payload.get('custody_id')),
    }
    if 'lines' in payload:
        vals['lines'] = _lines(payload['lines'])
    return vals


def parse_claim_patch(payload):
    """The revision the caller read and the fields to change; ``lines`` replaces the whole set."""
    reject_unknown(payload, ('date', 'funding', 'custody_id', 'lines', 'revision'))
    revision = parse_revision(payload)
    vals = {}
    if 'date' in payload:
        vals['date'] = _date(payload['date'], 'date')
    if 'funding' in payload:
        vals['funding'] = _funding(payload['funding'])
    if 'custody_id' in payload:
        vals['custody_id'] = _custody_id(payload['custody_id'])
    if 'lines' in payload:
        vals['lines'] = _lines(payload['lines'])
    if not vals:
        raise ApiError(422, 'invalid', 'send at least one field to change', field='date')
    return revision, vals


def parse_claim_refuse(payload):
    reject_unknown(payload, ('revision', 'reason'))
    return parse_revision(payload), _text(payload.get('reason'), 'reason', MAX_REASON)


def parse_claim_decision(payload):
    """A reviewer's decision on a claim in ``process`` mode: ``(revision, approved, reason)``; a refusal needs its reason."""
    reject_unknown(payload, ('action', 'revision', 'reason'))
    if payload.get('action') not in DECISIONS:
        raise ApiError(422, 'invalid', 'choose approve or refuse', field='action')
    approved = DECISIONS[payload['action']]
    reason = payload.get('reason')
    if not approved or reason is not None:
        reason = _text(reason, 'reason', MAX_REASON)
    return parse_revision(payload), approved, reason
