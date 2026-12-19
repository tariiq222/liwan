# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The shapes every Inventory serializer shares: references, quantities, states and the list envelope."""
from odoo.addons.liwan_api.serializers.common import ref

# Digits that remove float noise from summed quantities without rounding a real quantity.
QUANTITY_DIGITS = 6
STATE_NAMES = {'cancel': 'cancelled'}


def dump_quantity(value):
    return round(value, QUANTITY_DIGITS)


def dump_unit(product):
    return product.uom_id.name or None


def dump_state(state):
    """The wire name of a stock state: stock says ``cancel``, the contract ``cancelled``."""
    return STATE_NAMES.get(state, state)


def dump_product_ref(product):
    return ref(product, label='display_name')


def dump_location_ref(location):
    return ref(location, label='complete_name')


def dump_page(records, total, dump):
    return {'items': [dump(record) for record in records], 'total': total}
