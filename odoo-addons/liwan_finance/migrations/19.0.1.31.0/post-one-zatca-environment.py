# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Stop the upgrade, by name, at a branch that cannot take the ZATCA environment of its root company.

``end-one-zatca-environment.py`` gives every branch that environment. Two cases need an operator first:

* The branch is in production under a root that is not: production is final.
* The branch is in another environment, and its currency or price mode differs from its parent's, with journal items booked. Stock
  compares these settings with the parent's when the branch is written, and lets none of them change any more.

The check runs here because Odoo stores the new version before the ``end-`` scripts: the next upgrade would never repeat a refusal
made there. docs/migrations.md holds the same query, to run before the release.
"""
from odoo import SUPERUSER_ID, api
from odoo.exceptions import UserError

from odoo.addons.liwan_finance.models.res_company import PRODUCTION_API_MODE


def _settings_locked(env, branch):
    """Stock refuses a new currency once the establishment has a journal item, and a new price mode once the branch or one below has."""
    def booked(company):
        return env['account.move.line'].search_count([('company_id', 'child_of', company.id)], limit=1)

    parent = branch.parent_id
    return (
        (branch.currency_id != parent.currency_id and booked(branch.root_id))
        or (branch.account_price_include != parent.account_price_include and booked(branch))
    )


def _names(branches):
    return '\n'.join(
        f'{branch.name} (company {branch.id}), branch of {branch.root_id.name}, which is in {branch.root_id.l10n_sa_api_mode}'
        for branch in branches
    )


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    moving = env['res.company'].search([('parent_id', '!=', False)], order='id').filtered(
        lambda branch: branch.l10n_sa_api_mode != branch.root_id.l10n_sa_api_mode,
    )
    refused = []
    if final := moving.filtered(lambda branch: branch.l10n_sa_api_mode == PRODUCTION_API_MODE):
        refused.append(
            'liwan_finance: first move the root company to the ZATCA production environment, then upgrade again. Do it on the '
            'release and the database from before this upgrade (docs/migrations.md). Every branch takes the environment of its '
            f'root, and these branches are in production, which is final, under a root that is not:\n{_names(final)}',
        )
    if locked := (moving - final).filtered(lambda branch: _settings_locked(env, branch)):
        refused.append(
            'liwan_finance: these branches cannot take the ZATCA environment of their root, because their currency or price mode '
            'differs from their parent company, with journal items booked. This needs an accounting decision before the upgrade '
            f'(docs/migrations.md):\n{_names(locked)}',
        )
    if refused:
        raise UserError('\n\n'.join(refused))
