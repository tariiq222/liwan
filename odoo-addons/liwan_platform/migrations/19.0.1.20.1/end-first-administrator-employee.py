# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """The first administrator of an existing workspace becomes an employee too, as a new one now does.

    A package change never hands the role over: it is open under every policy, so no change newly opens it. The first
    administrator is ``base.user_admin`` while that account is active, is not vendor support and still administers the
    root company; every other account is left alone. A rerun finds the assignment and adds nothing.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    admin = env.ref('base.user_admin')
    company = env['liwan.entitlement.service']._liwan_profile().root_company_id
    if not admin.active or admin.has_group('liwan_core.group_vendor_support'):
        return
    held = env['liwan.access.assignment'].search([
        ('user_id', '=', admin.id), ('company_id', '=', company.id),
    ]).role_id
    employee = env.ref('liwan_core.role_employee')
    if env.ref('liwan_core.role_system_admin') in held and employee not in held:
        env['liwan.access.assignment'].create({
            'user_id': admin.id, 'role_id': employee.id, 'company_id': company.id,
        })
