# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Sector presets of the Finance settings: named bundles of values that set several settings at once.

A preset is data, never logic: it names no customer and no customer type (R6), only a kind of business. Applying one is an
ordinary settings write of its values, so the right to do it, the validation, the switch-off rules and the revision check
are those of ``PATCH /api/v1/finance/settings``. The presets of F0 carry the section switches only; a switch a preset does
not name keeps its default. The approval policy is never in a preset.
"""

# Selling services: cheques are rare, so the section stays off until the company needs it.
SERVICES = {'modules': {'cheques': False, 'multi_currency': True}}
# Trading and contracting settle in cheques, often post-dated.
TRADING = {'modules': {'cheques': True, 'multi_currency': True}}
CONTRACTING = {'modules': {'cheques': True, 'multi_currency': True}}
# Importing and distributing: foreign suppliers and customers, and cheques.
IMPORT_DISTRIBUTION = {'modules': {'cheques': True, 'multi_currency': True}}

# The order of the list is the order of the cards.
SECTOR_PRESETS = {
    'services': SERVICES,
    'trading': TRADING,
    'contracting': CONTRACTING,
    'import_distribution': IMPORT_DISTRIBUTION,
}


def preset_matches(values, current):
    """Whether every switch a preset names is what ``current`` (the ``modules`` of the settings wire shape) already holds."""
    return all(current.get(key) == value for key, value in values['modules'].items())
