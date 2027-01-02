# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Request bodies of the Subscriptions routes: unknown keys and bad values are 422 ``invalid`` on the key."""
import re
from datetime import date

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_api.serializers.common import parse_iso_date
from odoo.addons.liwan_subscriptions.models.periods import CYCLE_MONTHS
from odoo.addons.liwan_subscriptions.models.subscription_line import (
    check_limits,
    check_options,
)

MAX_QUANTITY = 1_000_000
MAX_PRICE = 1_000_000_000
CALENDAR_DAY = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')


def refuse_unknown(payload, allowed):
    unknown = sorted(set(payload) - set(allowed))
    if unknown:
        raise ApiError(422, 'invalid', f'field {unknown[0]!r} is not accepted', field=unknown[0])


def require(payload, *names):
    for name in names:
        if name not in payload:
            raise ApiError(422, 'invalid', f'{name} is required', field=name)


def parse_id(value, field):
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ApiError(422, 'invalid', f'{field} must be a positive integer', field=field)
    return value


def parse_text(value, field, required=True):
    if value is None and not required:
        return None
    if not isinstance(value, str):
        raise ApiError(422, 'invalid', f'{field} must be text', field=field)
    return value


def parse_date(value, field):
    parsed = parse_iso_date(value, field)
    if parsed is None:
        raise ApiError(422, 'invalid', f'{field} must be YYYY-MM-DD', field=field)
    return parsed


def parse_calendar_day(value, field):
    """A required day written ``YYYY-MM-DD`` and no other way: ``parse_date`` also reads an ISO week date."""
    if isinstance(value, str) and CALENDAR_DAY.fullmatch(value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise ApiError(422, 'invalid', f'{field} must be YYYY-MM-DD', field=field)


def parse_price(value, field='unit_price'):
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not 0 <= value <= MAX_PRICE:
        raise ApiError(422, 'invalid', f'{field} must be a number from 0 to {MAX_PRICE}', field=field)
    return value


def parse_cycle_name(value):
    if not isinstance(value, str) or value not in CYCLE_MONTHS:
        raise ApiError(422, 'invalid', f'cycle must be one of {tuple(CYCLE_MONTHS)}', field='cycle')
    return value


def parse_line(item):
    """One line of a subscription: ``product_id``, ``quantity`` and optionally ``unit_price``, ``free_until``, ``options`` and
    ``limits``. An ``options`` left out stays out: it keeps what the line has. ``null`` is no choice (the whole application), which a
    line with a choice refuses, and ``[]`` the base alone. A ``limits`` left out keeps what the line has too, and ``{}``
    clears it; ``null`` is a bad shape."""
    if not isinstance(item, dict):
        raise ApiError(422, 'invalid', 'a line must be an object', field='lines')
    refuse_unknown(item, ('product_id', 'quantity', 'unit_price', 'free_until', 'options', 'limits'))
    require(item, 'product_id', 'quantity')
    quantity = item['quantity']
    if not isinstance(quantity, int) or isinstance(quantity, bool) or not 1 <= quantity <= MAX_QUANTITY:
        raise ApiError(422, 'invalid', f'quantity must be an integer from 1 to {MAX_QUANTITY}', field='lines')
    line = {'product_id': parse_id(item['product_id'], 'lines'), 'quantity': quantity}
    if item.get('unit_price') is not None:
        line['unit_price'] = parse_price(item['unit_price'], 'lines')
    if item.get('free_until') is not None:
        line['free_until'] = parse_date(item['free_until'], 'lines')
    if 'options' in item:
        if item['options'] is not None:
            check_options(item['options'])
        line['options'] = item['options']
    if 'limits' in item:
        check_limits(item['limits'])
        line['limits'] = item['limits']
    return line


def parse_lines(value):
    if not isinstance(value, list):
        raise ApiError(422, 'invalid', 'lines must be a list', field='lines')
    return [parse_line(item) for item in value]


def parse_create(payload):
    refuse_unknown(payload, (
        'customer_id', 'lines', 'admin_name', 'admin_login', 'workspace_slug', 'cycle', 'founding_ends_on', 'external_ref', 'user_id',
    ))
    require(payload, 'customer_id', 'lines', 'admin_name', 'admin_login')
    values = {
        'customer_id': parse_id(payload['customer_id'], 'customer_id'),
        'lines': parse_lines(payload['lines']),
        'admin_name': parse_text(payload['admin_name'], 'admin_name'),
        'admin_login': parse_text(payload['admin_login'], 'admin_login'),
    }
    if payload.get('cycle') is not None:
        values['cycle'] = parse_cycle_name(payload['cycle'])
    if payload.get('founding_ends_on') is not None:
        values['founding_ends_on'] = parse_date(payload['founding_ends_on'], 'founding_ends_on')
    for name in ('external_ref', 'workspace_slug'):
        if name in payload:
            values[name] = parse_text(payload[name], name, required=False)
    if payload.get('user_id') is not None:
        values['user_id'] = parse_id(payload['user_id'], 'user_id')
    return values


def parse_edit(payload):
    """``(values, reason)`` of an edit of the administrator, the chosen address, the external reference or the salesperson."""
    refuse_unknown(payload, ('reason', 'admin_name', 'admin_login', 'workspace_slug', 'external_ref', 'user_id', 'customer_id', 'expected_revision'))
    require(payload, 'reason')
    values = {}
    if {'admin_name', 'admin_login', 'workspace_slug'} & payload.keys():
        require(payload, 'expected_revision')
    if 'expected_revision' in payload:
        values['expected_revision'] = parse_id(payload['expected_revision'], 'expected_revision')
    for name in ('admin_name', 'admin_login', 'workspace_slug', 'external_ref'):
        if name in payload:
            values[name] = parse_text(payload[name], name, required=name in ('admin_name', 'admin_login'))
    if 'user_id' in payload:
        values['user_id'] = parse_id(payload['user_id'], 'user_id')
    if 'customer_id' in payload:
        values['customer_id'] = parse_id(payload['customer_id'], 'customer_id')
    if not (values.keys() - {'expected_revision'}):
        raise ApiError(422, 'invalid', 'nothing to change')
    return values, parse_text(payload['reason'], 'reason')


def parse_reason(payload):
    refuse_unknown(payload, ('reason',))
    require(payload, 'reason')
    return parse_text(payload['reason'], 'reason')


def parse_founding_end(payload):
    refuse_unknown(payload, ('reason', 'founding_ends_on'))
    require(payload, 'reason', 'founding_ends_on')
    return parse_date(payload['founding_ends_on'], 'founding_ends_on'), parse_text(payload['reason'], 'reason')


def parse_settle(payload):
    """``(period_start, period_end, reason)`` of a manual settlement."""
    refuse_unknown(payload, ('reason', 'period_start', 'period_end'))
    require(payload, 'reason', 'period_start', 'period_end')
    start, end = (parse_calendar_day(payload[name], name) for name in ('period_start', 'period_end'))
    return start, end, parse_text(payload['reason'], 'reason')


def parse_set_lines(payload):
    refuse_unknown(payload, ('reason', 'lines', 'expected_revision', 'expected_lines'))
    require(payload, 'reason', 'lines', 'expected_revision', 'expected_lines')
    reviewed = payload['expected_lines']
    if not isinstance(reviewed, list) or not reviewed:
        raise ApiError(422, 'invalid', 'the reviewed lines are required', field='expected_lines')
    rows, ids, products = [], set(), set()
    for item in reviewed:
        if not isinstance(item, dict):
            raise ApiError(422, 'invalid', 'a reviewed line must be an object', field='expected_lines')
        refuse_unknown(item, ('id', 'product_id', 'quantity', 'unit_price', 'free_until', 'options'))
        require(item, 'id', 'product_id', 'quantity', 'unit_price', 'free_until', 'options')
        line_id = parse_id(item['id'], 'expected_lines')
        values = parse_line({key: value for key, value in item.items() if key != 'id'})
        if item['unit_price'] is None or line_id in ids or values['product_id'] in products:
            raise ApiError(422, 'invalid', 'reviewed lines must be complete and unique', field='expected_lines')
        ids.add(line_id)
        products.add(values['product_id'])
        rows.append({'id': line_id, **values, 'free_until': values.get('free_until') or None})
    return (parse_lines(payload['lines']), parse_text(payload['reason'], 'reason'),
            parse_id(payload['expected_revision'], 'expected_revision'), rows)


def parse_cycle(payload):
    """``(cycle, {product id: unit_price}, reason)``."""
    refuse_unknown(payload, ('reason', 'cycle', 'prices'))
    require(payload, 'reason', 'cycle', 'prices')
    if not isinstance(payload['prices'], list):
        raise ApiError(422, 'invalid', 'prices must be a list', field='prices')
    prices = {}
    for item in payload['prices']:
        if not isinstance(item, dict):
            raise ApiError(422, 'invalid', 'a price must be an object', field='prices')
        refuse_unknown(item, ('product_id', 'unit_price'))
        require(item, 'product_id', 'unit_price')
        prices[parse_id(item['product_id'], 'prices')] = parse_price(item['unit_price'], 'prices')
    return parse_cycle_name(payload['cycle']), prices, parse_text(payload['reason'], 'reason')
