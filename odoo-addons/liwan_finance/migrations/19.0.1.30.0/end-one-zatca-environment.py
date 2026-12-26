# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Every branch, archived ones included, takes the ZATCA environment of its root company.

Before this version each company held its own. ``post-one-zatca-environment.py`` has refused a branch that cannot move. Any other
branch that differs is written as in a switch, and stock clears the certificates of its journals. It takes every other value of
the root it misses in the same write, because stock compares them all: a branch from before liwan_core 19.0.1.26.0 may still have
no country, when that addon was stored by an upgrade that stopped before its own ``end-`` script. That is why this runs at the
end, with every addon loaded.

A document that waits in an environment its branch has left is never sent, so it gives its place in the chain up: the journal can
be linked again, and the invoice returned to draft and posted again. It is found by its own stamp, whichever script moved the
branch. A second run finds nothing to change.
"""
from odoo import SUPERUSER_ID, api

from odoo.addons.liwan_finance.serializers.zatca import waiting_domain


def migrate(cr, version):
    if not version:
        return
    # The numbers written are the roots' own: stock does not check them again, or one its rule refuses would stop the upgrade.
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False, 'no_vat_validation': True})
    branches = env['res.company'].search([('parent_id', '!=', False)])
    branches.filtered(lambda branch: branch.l10n_sa_api_mode != branch.root_id.l10n_sa_api_mode)._liwan_take_root_values()
    for branch in branches:
        left_behind = env['account.edi.document'].search([
            *waiting_domain(branch), ('move_id.l10n_sa_chain_index', '!=', 0),
            ('liwan_zatca_environment', '!=', branch.l10n_sa_api_mode),
        ])
        left_behind.move_id.write({'l10n_sa_chain_index': False})
