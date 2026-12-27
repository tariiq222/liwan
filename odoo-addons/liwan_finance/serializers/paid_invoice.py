# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The wire shapes of a paid-invoice announcement: the event ``finance.invoice.paid`` and an item of its pull."""
from odoo.addons.liwan_api.serializers.common import iso


def plain_number(value):
    """``value`` as a JSON number: an integer when it is whole, else the float itself."""
    number = float(value)
    return int(number) if number.is_integer() else number


def dump_paid_invoice_data(announcement):
    """The ``data`` of the event, which the pull repeats (``InvoicePaidEventDataSchema``)."""
    return {
        'invoice_id': announcement.move_id.id,
        'customer_external_ref': announcement.customer_external_ref or None,
        'lines': [
            {'product_code': line.product_code or None, 'quantity': plain_number(line.quantity)}
            for line in announcement.line_ids.sorted('position')
        ],
    }


def dump_paid_invoice(announcement):
    """One item of the pull (``PaidInvoicePullItemSchema``)."""
    return {'announced_at': iso(announcement.announced_at), 'data': dump_paid_invoice_data(announcement)}
