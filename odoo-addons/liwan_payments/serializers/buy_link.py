# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import datetime, timezone

from odoo import fields

from odoo.addons.liwan_api.controllers.common import ApiError, parse_positive_int
from odoo.addons.liwan_api.serializers.common import iso


def dump_buy_link(link):
    return {
        'id': link.id, 'product': {'id': link.product_id.product_tmpl_id.id, 'name': link.product_id.name},
        'customer': {'id': link.partner_id.id, 'name': link.partner_id.name} if link.partner_id else None,
        'min_quantity': link.min_quantity, 'max_quantity': link.max_quantity,
        'expires_at': iso(link.expires_at),
        'state': 'revoked' if link.revoked_at else 'expired' if link.expires_at <= fields.Datetime.now() else 'active',
    }


def parse_buy_link(payload):
    accepted = {'product_id', 'customer_id', 'min_quantity', 'max_quantity', 'expires_at'}
    unknown = set(payload) - accepted
    if unknown:
        raise ApiError(422, 'unknown_field', 'Unexpected buy link field.')
    if set(payload) != accepted:
        raise ApiError(422, 'invalid', 'All buy link fields are required.')
    values = {}
    for key in ('product_id', 'min_quantity', 'max_quantity'):
        value = payload[key]
        if isinstance(value, bool) or not isinstance(value, int):
            raise ApiError(422, 'invalid', 'A positive integer is required.', field=key)
        values[key] = parse_positive_int(value, key)
    customer = payload['customer_id']
    if customer is not None and (isinstance(customer, bool) or not isinstance(customer, int)):
        raise ApiError(422, 'invalid', 'A positive integer is required.', field='customer_id')
    values['customer_id'] = parse_positive_int(customer, 'customer_id') if customer is not None else None
    instant = payload['expires_at']
    if not isinstance(instant, str) or len(instant) > 40:
        raise ApiError(422, 'invalid', 'An ISO UTC instant is required.', field='expires_at')
    try:
        instant = datetime.fromisoformat(instant.replace('Z', '+00:00'))
    except (ValueError, TypeError, OverflowError) as error:
        raise ApiError(422, 'invalid', 'An ISO UTC instant is required.', field='expires_at') from error
    if instant.tzinfo is None or instant.utcoffset().total_seconds() != 0:
        raise ApiError(422, 'invalid', 'An ISO UTC instant is required.', field='expires_at')
    values['expires_at'] = instant.astimezone(timezone.utc).replace(tzinfo=None)
    return values
