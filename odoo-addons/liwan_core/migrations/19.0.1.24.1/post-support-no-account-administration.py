# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, Command, api

ADMINISTRATION_GROUPS = (
    'liwan_core.group_cap_access_users_grant',
    'liwan_core.group_cap_access_users_assign_roles',
    'liwan_core.group_cap_access_users_disable',
    'liwan_core.group_cap_access_users_reset_password',
    'liwan_core.group_cap_access_roles_manage',
)


def migrate(cr, version):
    """Vendor support adds no person and changes no account or role any more.

    The data files, loaded before this, already took the five permissions from the support role and their groups from
    the support group. What remains is what a support account holds by itself: an earlier upgrade made it a direct
    member of its capability groups. Every direct group that carries one of the five leaves; the accounts of the
    customer are never read. A rerun finds nothing left to drop.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    support = env.ref('liwan_core.group_vendor_support')
    administration = env['res.groups'].browse([env.ref(xmlid).id for xmlid in ADMINISTRATION_GROUPS])
    carriers = administration.all_implied_by_ids - support
    for user in env['res.users'].with_context(active_test=False).search([('group_ids', 'in', support.ids)]):
        held = user.group_ids & carriers
        if held:
            user.write({'group_ids': [Command.unlink(group.id) for group in held]})
