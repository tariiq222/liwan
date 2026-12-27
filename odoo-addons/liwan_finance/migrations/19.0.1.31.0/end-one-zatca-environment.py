# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Every branch, archived ones included, takes the ZATCA environment of its root company.

Before this version each company held its own. ``post-one-zatca-environment.py`` has refused a branch that cannot move. A branch
in another environment than its root's takes every value of the root it does not share, in one write, because stock compares them
all, and stock clears the certificates of its journals as in a switch. So does a branch with another country than its root: it may
have none, from before liwan_core 19.0.1.26.0, when that addon was stored by an upgrade that stopped before its own ``end-``
script. That is why this runs at the end, with every addon loaded. A branch that only misses the root's VAT number takes the number
alone, on its partner: its other settings may be ones that stock no longer lets change.

A document that waits in a test environment its branch has left is never sent, so it gives its place in the chain up: the journal can
be linked again, and the invoice returned to draft and posted again. It is found by its own stamp, whichever script moved the
branch. A second run finds nothing to change.
"""
from odoo import SUPERUSER_ID, api

from odoo.addons.liwan_finance.serializers.zatca import (
    TEST_ENVIRONMENTS,
    waiting_domain,
)


def migrate(cr, version):
    if not version:
        return
    # The numbers written are the roots' own: stock does not check them again, or one its rule refuses would stop the upgrade.
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False, 'no_vat_validation': True})
    # Parents first: stock compares a branch with its parent, which holds the values of the root by then.
    branches = env['res.company'].search([('parent_id', '!=', False)], order='parent_path')
    for branch in branches:
        root = branch.root_id
        if branch.l10n_sa_api_mode != root.l10n_sa_api_mode or branch.country_id != root.country_id:
            branch._liwan_take_root_values()
        elif branch.vat != branch.parent_id.vat:
            branch.partner_id.vat = branch.parent_id.vat
    for branch in branches:
        left_behind = env['account.edi.document'].search([
            *waiting_domain(branch), ('move_id.l10n_sa_chain_index', '!=', 0),
            ('liwan_zatca_environment', 'in', TEST_ENVIRONMENTS), ('liwan_zatca_environment', '!=', branch.l10n_sa_api_mode),
        ])
        left_behind.move_id.write({'l10n_sa_chain_index': False})
