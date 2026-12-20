# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Sector presets of the Finance settings: named bundles of values that set several settings at once.

A preset is data, never logic: it names no customer and no customer type (R6), only a kind of business. Applying one is an
ordinary settings write of its values, so the right to do it, the validation, the switch-off rules and the revision check
are those of ``PATCH /api/v1/finance/settings``. No preset selects a review process or enables review.
"""

# Selling services: cheques are rare, so the section stays off until the company needs it.
SERVICES = {'modules': {'cheques': False, 'multi_currency': True}, 'cheques_postdated': 'off', 'credit_limit_mode': 'off'}
# Trading and contracting settle in cheques, often post-dated.
PURCHASING = {
    'modules': {'cheques': True, 'multi_currency': True},
    'cheques_postdated': 'on',
    'policy': {'vendor_bill': {'segregation': 'creator_cannot_post'}},
}

# The order of the list is the order of the cards.
SECTOR_PRESETS = {
    'services': SERVICES,
    'trading': {**PURCHASING, 'credit_limit_mode': 'block', 'credit_open_cheques': 'count'},
    'contracting': {**PURCHASING, 'credit_limit_mode': 'warn', 'credit_open_cheques': 'count'},
    'import_distribution': {**PURCHASING, 'credit_limit_mode': 'block', 'credit_open_cheques': 'count'},
}


def preset_matches(values, current):
    return all(preset_matches(value, current[key]) if isinstance(value, dict) else current.get(key) == value
               for key, value in values.items())
