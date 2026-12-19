# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Sector presets of the Purchasing settings: named bundles of values that set several settings at once.

A preset is data, never logic: it names no customer and no customer type (R6), only a kind of business. Applying one is an
ordinary settings write of its values, so the right to do it, the validation and the revision check are those of
``PATCH /api/v1/purchase/settings``. A preset never sets the approval policy: whether orders need approval is the
tenant's own control, and it needs a published process. A key the tenant's settings do not carry as a choice is left out
of the preset the tenant sees: while the one-step receipt is the only receipt mode the receipt row is not a choice, so
the list is empty until a bridge or application adds one.
"""

# Selling services: nothing is stocked, so an order is received by hand on the order.
SERVICES = {'receipt_mode': 'manual'}

# Buying goods for resale: the goods are counted into the warehouse when they arrive.
TRADING = {'receipt_mode': 'stock'}

# Contracting and project work: material and subcontracted work are signed for on the order.
CONTRACTING = {'receipt_mode': 'manual'}

# Import and distribution: shipments arrive in bulk and are counted into the warehouse.
IMPORT_DISTRIBUTION = {'receipt_mode': 'stock'}

# The order of the list is the order of the cards.
SECTOR_PRESETS = {
    'services': SERVICES,
    'trading': TRADING,
    'contracting': CONTRACTING,
    'import_distribution': IMPORT_DISTRIBUTION,
}


def preset_values(keys, own, extras):
    """The values of one preset for a tenant whose settings carry ``keys``: Purchasing's ``own`` values and the bridges'
    ``extras``, without the keys the tenant does not have."""
    return {key: value for key, value in {**own, **extras}.items() if key in keys}


def preset_matches(values, current):
    """Whether every value of a preset is what ``current`` (the settings wire shape) already holds."""
    return all(current.get(key) == value for key, value in values.items())
