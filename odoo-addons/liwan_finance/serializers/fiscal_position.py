# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Serializers and strict request parsers for fiscal positions."""
from .common import dump_ref
from .parsing import (
    parse_id,
    parse_text,
    reject_unknown,
    require_keys,
)
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_finance.models.fiscal_position import (
    compute_revision,
    is_protected_position,
    position_mappings_and_members,
)

MAPPING_FIELDS = frozenset({'source_tax_id', 'destination_tax_id'})
CREATE_FIELDS = frozenset({'name', 'mappings'})
PATCH_FIELDS = frozenset({'revision', 'name', 'mappings'})
TRANSITION_FIELDS = frozenset({'revision'})


def _dump_company_ref(position):
    company = position.company_id
    if not company:
        return None
    if position.env.su or company in position.env.companies:
        return {'id': company.id, 'name': company.name or ''}
    return {'id': company.id, 'name': ''}


def dump_fiscal_position(position):
    return {
        'id': position.id,
        'name': position.name or '',
        'active': bool(position.active),
        'company': _dump_company_ref(position),
        'auto_apply': bool(position.auto_apply),
        'protected': is_protected_position(position),
        'revision': compute_revision(position),
    }


def dump_fiscal_positions(positions):
    return [dump_fiscal_position(position) for position in positions]


def dump_fiscal_position_detail(position):
    mappings, members = position_mappings_and_members(position)
    return {
        **dump_fiscal_position(position),
        'mappings': [
            {
                'source': dump_ref(src),
                'destination': dump_ref(dst),
                'protected': is_protected,
            }
            for src, dst, is_protected in mappings
        ],
        'member_taxes': [dump_ref(tax) for tax in members],
    }


def _parse_revision(value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ApiError(422, 'invalid', 'revision must be a non-negative integer', field='revision')
    return value


def _parse_mapping(raw, index):
    prefix = f'mappings[{index}]'
    if not isinstance(raw, dict):
        raise ApiError(422, 'invalid', f'{prefix} must be an object', field=prefix)
    reject_unknown(raw, MAPPING_FIELDS, prefix=f'{prefix}.')
    require_keys(raw, ('source_tax_id', 'destination_tax_id'), prefix=f'{prefix}.')
    return {
        'source_tax_id': parse_id(raw['source_tax_id'], f'{prefix}.source_tax_id'),
        'destination_tax_id': parse_id(raw['destination_tax_id'], f'{prefix}.destination_tax_id'),
    }


def _parse_mappings(raw):
    if not isinstance(raw, list):
        raise ApiError(422, 'invalid', 'mappings must be a list', field='mappings')
    return [_parse_mapping(item, index) for index, item in enumerate(raw)]


def parse_fiscal_position_create(payload):
    reject_unknown(payload, CREATE_FIELDS)
    require_keys(payload, ('name', 'mappings'))
    return {
        'name': parse_text(payload['name'], 'name', required=True),
        'mappings': _parse_mappings(payload['mappings']),
    }


def parse_fiscal_position_patch(payload):
    reject_unknown(payload, PATCH_FIELDS)
    require_keys(payload, ('revision',))
    parsed = {'revision': _parse_revision(payload['revision'])}
    if 'name' in payload:
        parsed['name'] = parse_text(payload['name'], 'name', required=True)
    if 'mappings' in payload:
        parsed['mappings'] = _parse_mappings(payload['mappings'])
    if len(parsed) == 1:
        raise ApiError(422, 'invalid', 'At least one field is required')
    return parsed


def parse_fiscal_position_transition(payload):
    reject_unknown(payload, TRANSITION_FIELDS)
    require_keys(payload, ('revision',))
    return {'revision': _parse_revision(payload['revision'])}
