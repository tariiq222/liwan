# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Every branch, archived ones included, takes the VAT number and the country of its root company.

Before this version a branch could hold its own, and a new one had no number at all. ``pre-branch-identity.py`` has refused
every branch that cannot take them, so only empty values are filled here, and a rerun finds every branch equal to its root.

It runs at the end, with every addon loaded, and writes the country on the company: a branch that had none now meets what the
addons do with one (its fiscal country, its work week). Stock then compares every root-delegated field with the parent's, and an
archived branch may have missed a change of another one, so the same write brings those up to date. The number has no such
side effect and goes to the partner alone. It is the root's own: stock does not check it again (``no_vat_validation``), or a
root number its rule refuses would stop the upgrade here, with every module already committed.
"""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'no_vat_validation': True})
    # Parents first: stock compares a branch with its parent, which holds the number and country of the root by then.
    branches = env['res.company'].with_context(active_test=False).search([('parent_id', '!=', False)], order='parent_path')
    for branch in branches:
        parent = branch.parent_id
        if branch.vat != parent.vat:
            branch.partner_id.vat = parent.vat
        if branch.country_id != parent.country_id:
            branch.write(parent._convert_to_write({
                name: parent[name] for name in branch._get_company_root_delegated_field_names() if branch[name] != parent[name]
            }))
