# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Sector presets of the Inventory settings: named bundles of values that set several settings at once.

A preset is data, never logic: it names no customer and no customer type (R6), only a kind of business. Applying one is an
ordinary settings write of its values, so the right to do it, the validation and the revision check are those of
``PATCH /api/v1/inventory/settings``. The shape follows ``liwan_sales/models/sales_presets.py``.
"""

# Selling services: the few goods a firm keeps are counted, so a delivery beyond the count is a mistake.
SERVICES = {'negative_stock': 'block'}

# Selling goods across a counter or a warehouse: the count is the truth the customer is served from.
TRADING = {'negative_stock': 'block'}

# Contracting and project work: material is issued to a site before the supplier's receipt is entered, so the books
# may run behind the yard for a while.
CONTRACTING = {'negative_stock': 'allow'}

# Import and distribution: goods in transit are received in bulk and shipped by the pallet, and a shipment the count
# does not cover is a receipt that was not entered.
IMPORT_DISTRIBUTION = {'negative_stock': 'block'}

# The order of the list is the order of the cards.
SECTOR_PRESETS = {
    'services': SERVICES,
    'trading': TRADING,
    'contracting': CONTRACTING,
    'import_distribution': IMPORT_DISTRIBUTION,
}


def preset_values(keys, own, extras):
    """The values of one preset for a tenant whose settings carry ``keys``: Inventory's ``own`` values and the bridges'
    ``extras``, without the keys the tenant does not have."""
    return {key: value for key, value in {**own, **extras}.items() if key in keys}


def preset_matches(values, current):
    """Whether every value of a preset is what ``current`` (the settings wire shape) already holds."""
    return all(current.get(key) == value for key, value in values.items())
