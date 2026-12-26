# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Stop the upgrade, by name, at a branch in the ZATCA production environment under a root company that is not.

``end-one-zatca-environment.py`` gives every branch the environment of its root, and production is final, so such a branch cannot
take it. The check runs here because Odoo stores the new version before the ``end-`` scripts: the next upgrade would never repeat
a refusal made there. docs/migrations.md holds the same query, to run before the release.
"""
from odoo import SUPERUSER_ID, api
from odoo.exceptions import UserError

from odoo.addons.liwan_finance.models.res_company import PRODUCTION_API_MODE


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    final = env['res.company'].search([('parent_id', '!=', False), ('l10n_sa_api_mode', '=', PRODUCTION_API_MODE)]).filtered(
        lambda branch: branch.root_id.l10n_sa_api_mode != PRODUCTION_API_MODE,
    )
    if final:
        names = '\n'.join(
            f'{branch.name} (company {branch.id}), branch of {branch.root_id.name}, which is in {branch.root_id.l10n_sa_api_mode}'
            for branch in final
        )
        msg = (
            'liwan_finance: first move the root company to the ZATCA production environment, then upgrade again. Do it on the '
            'release and the database from before this upgrade (docs/migrations.md). Every branch takes the environment of its '
            f'root, and these branches are in production, which is final, under a root that is not:\n{names}'
        )
        raise UserError(msg)
