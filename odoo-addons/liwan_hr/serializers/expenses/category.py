# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_hr.serializers.assets.common import reject_unknown
from odoo.addons.liwan_hr.serializers.warnings.warning import parse_revision

MAX_NAME = 100
RECEIPT_OVERRIDES = {True: 'required', False: 'not_required', None: False}
RECEIPT_WIRE = {'required': True, 'not_required': False}


def dump_category(row):
    return {
        'id': row.id,
        'name': row.name,
        'active': row.active,
        'sequence': row.sequence,
        'requires_receipt': RECEIPT_WIRE.get(row.requires_receipt),
        'finance': None,
        'revision': row.revision,
    }


def _name(payload):
    value = payload.get('name')
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > MAX_NAME:
        raise ApiError(422, 'invalid', f'name must be 1 to {MAX_NAME} characters', field='name')
    return value.strip()


def _vals(payload):
    vals = {}
    if 'name' in payload:
        vals['name'] = _name(payload)
    if 'sequence' in payload:
        if type(payload['sequence']) is not int:
            raise ApiError(422, 'invalid', 'sequence must be an integer', field='sequence')
        vals['sequence'] = payload['sequence']
    if 'requires_receipt' in payload:
        if payload['requires_receipt'] not in RECEIPT_OVERRIDES:
            raise ApiError(422, 'invalid', 'requires_receipt must be true, false or null', field='requires_receipt')
        vals['requires_receipt'] = RECEIPT_OVERRIDES[payload['requires_receipt']]
    return vals


def parse_category_create(payload):
    reject_unknown(payload, ('name', 'sequence', 'requires_receipt'))
    _name(payload)
    return _vals(payload)


def parse_category_patch(payload):
    reject_unknown(payload, ('name', 'sequence', 'requires_receipt', 'active', 'revision'))
    revision = parse_revision(payload)
    vals = _vals(payload)
    if 'active' in payload:
        if type(payload['active']) is not bool:
            raise ApiError(422, 'invalid', 'active must be true or false', field='active')
        vals['active'] = payload['active']
    if not vals:
        raise ApiError(422, 'invalid', 'send at least one field to change', field='name')
    return revision, vals
