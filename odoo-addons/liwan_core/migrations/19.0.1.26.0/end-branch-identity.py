# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The VAT number and the country of a branch become its root company's.

Before this version a branch could hold a number and a country of its own, and a new one had no number at all. A branch
is a location of the same legal establishment, so every branch, archived ones included, takes both from its root.

A branch that holds another number or another country cannot be resolved here: it may be a second legal entity, which
needs a workspace of its own. The upgrade stops and names every such branch before it writes anything; docs/migrations.md
holds the query that finds them before the release. The migration is idempotent: a rerun finds every branch equal to its root.

It runs at the end, with every addon loaded, and writes the company: a branch that had no country now meets what the
addons do with one (its fiscal country, its work week).
"""
from odoo import SUPERUSER_ID, api
from odoo.exceptions import ValidationError

IDENTITY = ('vat', 'country_id')


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    branches = env['res.company'].with_context(active_test=False).search([('parent_id', '!=', False)], order='parent_path')
    conflicts = [
        f'{branch.display_name} (branch of {branch.root_id.display_name}): its own {label}'
        for branch in branches
        for name, label in (('vat', 'VAT number'), ('country_id', 'country'))
        if branch[name] and branch[name] != branch.root_id[name]
    ]
    if conflicts:
        raise ValidationError(
            'Cannot upgrade this database: a branch carries the VAT number and the country of its root company, and these '
            'hold another one:\n%s\nCorrect them on the release the workspace runs now, then upgrade again. If the branch is the '
            'same legal establishment, clear its VAT number on the company page of a branch session; the country has no '
            'screen, so an operator writes the country of the root on the branch in the Odoo shell. A second legal entity '
            'needs its own workspace.' % '\n'.join(conflicts),
        )
    for branch in branches:
        root = branch.root_id
        if any(branch[name] != root[name] for name in IDENTITY):
            # The partner takes both at once, as its constraint compares both; the write on the company runs the addons' hooks.
            values = root._convert_to_write({name: root[name] for name in IDENTITY})
            branch.partner_id.write(values)
            branch.write(values)
