# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.fields import Domain
from odoo.tools import html2plaintext

from odoo.addons.liwan_api.controllers.common import ApiError, parse_number
from odoo.addons.liwan_api.serializers.common import iso, parse_iso_date, ref
from odoo.addons.liwan_products.models.products_service import (
    MAX_PRICE,
    QUANTITY_BOUNDS,
    valid_quantity,
)

WIRE_STATES = ('draft', 'pending_approval', 'approved', 'confirmed', 'cancelled')
# The stock value each wire receipt status and billing status filters on (stock's receipt status is empty for none).
RECEIPT_FILTER = {'none': False, 'pending': 'pending', 'partial': 'partial', 'full': 'full'}
BILLING_FILTER = {'none': 'no', 'to_bill': 'to invoice', 'billed': 'invoiced'}
RECEIPT_STATES = {'done': 'received', 'cancel': 'cancelled'}
# The text limits of the wire contract (``PURCHASE_LIMITS`` in packages/contracts/src/purchase/orders.ts).
MAX_NOTE = 10_000
MAX_LINE_NAME = 2_000
MAX_VENDOR_REFERENCE = 120
NUL = '\x00'
WRITE_KEYS = ('currency_id', 'expected_date', 'vendor_reference', 'note', 'lines')
LINE_KEYS = ('id', 'product_id', 'description', 'quantity', 'unit_price')


def invalid(field, message):
    raise ApiError(422, 'invalid', message, field=field)


def _refuse_unknown(payload, accepted, prefix=''):
    unknown = sorted(set(payload) - set(accepted))
    if unknown:
        invalid(f'{prefix}{unknown[0]}', f'field {unknown[0]!r} is not accepted')


def _parse_id(value, field):
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        invalid(field, f'{field} must be a positive integer')
    return value


def _parse_text(value, field, maximum, nullable=False):
    if value is None and nullable:
        return None
    if not isinstance(value, str) or len(value) > maximum or NUL in value:
        invalid(field, f'{field} must be text of at most {maximum} characters')
    return value


def parse_revision(payload):
    revision = payload.get('revision')
    if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
        invalid('revision', 'revision must be a positive integer')
    return revision


def _parse_line(index, line):
    """A line entry ``{index, id, product_id, name, quantity, unit_price}``, or a 422 on ``lines.<index>.<key>``."""
    prefix = f'lines.{index}.'
    if not isinstance(line, dict):
        invalid(f'lines.{index}', 'a line must be an object')
    _refuse_unknown(line, LINE_KEYS, prefix)
    if 'product_id' not in line:
        invalid(f'{prefix}product_id', 'a line needs product_id')
    if not valid_quantity(line.get('quantity')):
        invalid(f'{prefix}quantity', QUANTITY_BOUNDS)
    name = line.get('description')
    entry = {
        'index': index,
        'id': _parse_id(line['id'], f'{prefix}id') if 'id' in line else None,
        'product_id': _parse_id(line['product_id'], f'{prefix}product_id'),
        # An empty description means "not given": the product's own text stays.
        'name': _parse_text(name, f'{prefix}description', MAX_LINE_NAME).strip() if name is not None else None,
        'quantity': line['quantity'],
        'unit_price': None,
    }
    if 'unit_price' in line:
        entry['unit_price'] = parse_number(line['unit_price'], f'{prefix}unit_price', maximum=MAX_PRICE)
    return entry


def _parse_write_fields(payload):
    values = {}
    if 'currency_id' in payload:
        values['currency_id'] = _parse_id(payload['currency_id'], 'currency_id')
    if 'expected_date' in payload:
        values['expected_date'] = parse_iso_date(payload['expected_date'], 'expected_date')
    if 'vendor_reference' in payload:
        values['vendor_reference'] = _parse_text(
            payload['vendor_reference'], 'vendor_reference', MAX_VENDOR_REFERENCE, nullable=True,
        )
    if 'note' in payload:
        values['note'] = _parse_text(payload['note'], 'note', MAX_NOTE)
    if 'lines' in payload:
        if not isinstance(payload['lines'], list):
            invalid('lines', 'lines must be a list')
        values['lines'] = [_parse_line(index, line) for index, line in enumerate(payload['lines'])]
    return values


def parse_order_create(payload):
    """The whitelisted values of a create, or a 422 naming the field."""
    _refuse_unknown(payload, ('vendor_id', *WRITE_KEYS))
    if 'vendor_id' not in payload:
        invalid('vendor_id', 'vendor_id is required')
    return {'vendor_id': _parse_id(payload['vendor_id'], 'vendor_id'), **_parse_write_fields(payload)}


def parse_order_patch(payload):
    """The whitelisted values of a PATCH with its ``revision``, or a 422 naming the field."""
    _refuse_unknown(payload, ('vendor_id', 'revision', *WRITE_KEYS))
    values = _parse_write_fields(payload)
    if 'vendor_id' in payload:
        values['vendor_id'] = _parse_id(payload['vendor_id'], 'vendor_id')
    if not values:
        invalid('revision', 'nothing to change')
    return {**values, 'revision': parse_revision(payload)}


def parse_action(payload):
    """The ``revision`` of confirm and cancel, or a 422."""
    _refuse_unknown(payload, ('revision',))
    return parse_revision(payload)


def parse_receive(payload):
    """``(entries, revision)`` of a receive: ``entries`` are ``{index, line_id, quantity}``, one per line."""
    _refuse_unknown(payload, ('lines', 'revision'))
    lines = payload.get('lines')
    if not isinstance(lines, list) or not lines:
        invalid('lines', 'lines must be a non-empty list')
    entries = []
    for index, line in enumerate(lines):
        prefix = f'lines.{index}.'
        if not isinstance(line, dict):
            invalid(f'lines.{index}', 'a line must be an object')
        _refuse_unknown(line, ('line_id', 'quantity'), prefix)
        if 'line_id' not in line:
            invalid(f'{prefix}line_id', 'line_id is required')
        if not valid_quantity(line.get('quantity')):
            invalid(f'{prefix}quantity', QUANTITY_BOUNDS)
        entries.append({'index': index, 'line_id': _parse_id(line['line_id'], f'{prefix}line_id'), 'quantity': line['quantity']})
    if len({entry['line_id'] for entry in entries}) != len(entries):
        invalid('lines', 'a line is received once')
    return entries, parse_revision(payload)


def parse_order_filters(args, orders):
    """The search domain (a ``Domain``) of the list filters (``q``, ``state``, ``receipt_status`` and ``billing_status`` as one wire value or a
    comma-separated list, ``vendor_id``), or a 422. ``orders`` is the ``purchase.order`` model, which knows each state's domain."""
    domain = []
    query = (args.get('q') or '').strip()
    if query:
        domain.append(Domain.OR([
            Domain('name', 'ilike', query), Domain('partner_ref', 'ilike', query), Domain('partner_id.name', 'ilike', query),
        ]))
    state = args.get('state')
    if state:
        wanted = state.split(',')
        if not set(wanted) <= set(WIRE_STATES):
            invalid('state', f'state must be one or more of {WIRE_STATES}')
        domain.append(Domain.OR([Domain(orders._liwan_state_domain(wire)) for wire in wanted]))
    for key, field, wire_values in (
        ('receipt_status', 'receipt_status', RECEIPT_FILTER), ('billing_status', 'invoice_status', BILLING_FILTER),
    ):
        wanted = args.get(key)
        if wanted:
            if not set(wanted.split(',')) <= set(wire_values):
                invalid(key, f'{key} must be one or more of {tuple(wire_values)}')
            domain.append(Domain(field, 'in', [wire_values[value] for value in wanted.split(',')]))
    vendor = args.get('vendor_id')
    if vendor:
        if not vendor.isdecimal() or int(vendor) < 1:
            invalid('vendor_id', 'vendor_id must be a positive integer')
        domain.append(Domain('partner_id', '=', int(vendor)))
    return Domain.AND(domain)


def _dump_currency(currency):
    return {'id': currency.id, 'name': currency.name, 'symbol': currency.symbol}


def dump_order_item(order):
    """The order without its lines, receipts, approval and actions, as a list row."""
    currency = order.currency_id
    untaxed = currency.round(order.amount_untaxed)
    return {
        'id': order.id,
        'number': order.name,
        'state': order._liwan_wire_state(),
        'vendor': ref(order.partner_id, label='display_name'),
        'currency': _dump_currency(currency),
        'order_date': iso(order.date_order),
        'expected_date': order.date_planned.date().isoformat() if order.date_planned else None,
        'vendor_reference': order.partner_ref or None,
        # Totals are untaxed: the vendor bill decides the VAT.
        'amount_untaxed': untaxed,
        'amount_total': untaxed,
        'receipt_status': order._liwan_receipt_status(),
        'billing_status': order._liwan_billing_status(),
    }


def _dump_line(line):
    product = line.product_id.product_tmpl_id
    return {
        'id': line.id,
        'product': {'id': product.id, 'name': product.name},
        'description': line.name,
        'quantity': line.product_qty,
        'unit': line.product_uom_id.name or None,
        'unit_price': line.price_unit,
        'subtotal': line.currency_id.round(line.price_subtotal),
        'received_quantity': line.qty_received,
        'billed_quantity': line.qty_invoiced,
    }


def _dump_receipt(picking):
    return {
        'id': picking.id,
        'name': picking.name,
        'state': RECEIPT_STATES.get(picking.state, 'expected'),
        'received_at': iso(picking.date_done) if picking.state == 'done' else None,
    }


def dump_order(order, user):
    """The full order shape: the row, its lines in order, its receipts, its approval gate, what ``user`` may do and the
    revision to echo on the next write."""
    return {
        **dump_order_item(order),
        'note': html2plaintext(order.note).strip() if order.note else '',
        'lines': [_dump_line(line) for line in order._liwan_product_lines()],
        'receipts': [_dump_receipt(picking) for picking in order._liwan_receipts()],
        'approval': order._liwan_approval_info(),
        'actions': order._liwan_actions(user),
        'revision': order.liwan_revision,
    }


def dump_orders(orders):
    return [dump_order_item(order) for order in orders]
