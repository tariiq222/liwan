# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The VAT number and the country of a branch become its root company's.

Before this version a branch could hold a number and a country of its own, and a new one had no number at all. A branch
is a location of the same legal establishment, so every branch, archived ones included, takes both from its root.

A branch that holds another number or another country cannot be resolved here: it may be a second legal entity, which
needs a workspace of its own. The upgrade stops and names every such branch before it writes anything. The migration
writes through the ORM in one transaction and is idempotent: a rerun finds every branch equal to its root.
"""
from odoo import SUPERUSER_ID, api
from odoo.exceptions import ValidationError


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    branches = env['res.company'].with_context(active_test=False).search([('parent_id', '!=', False)])
    conflicts = [
        f'{branch.display_name} (branch of {branch.root_id.display_name}): its own {label}'
        for branch in branches
        for name, label in (('vat', 'VAT number'), ('country_id', 'country'))
        if branch[name] and branch[name] != branch.root_id[name]
    ]
    if conflicts:
        raise ValidationError(
            'Cannot upgrade this database: a branch carries the VAT number and the country of its root company, and these '
            'hold another one:\n%s\nIf the branch is the same legal establishment, clear the value on the branch or correct '
            'the root company, then run the upgrade again. A second legal entity needs its own workspace.'
            % '\n'.join(conflicts),
        )
    branches._liwan_take_root_identity()
