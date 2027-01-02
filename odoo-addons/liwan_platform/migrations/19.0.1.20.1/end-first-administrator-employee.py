# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """The first administrator of an existing workspace becomes an employee too, as a new one now does.

    A package change never hands the role over: it is open under every policy, so no change newly opens it. The first
    administrator is ``base.user_admin`` in a SaaS workspace, where that account is not vendor support. In a non-SaaS one
    it is whom the system identity invited: only the operator's step (``liwan.first.administrator``) invites as that
    identity, and the access audit, which is immutable, names the actor. Either one counts while the account is active
    and still administers the root company; every other account is left alone. A rerun finds the assignment and adds
    nothing.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    company = env['liwan.entitlement.service']._liwan_profile().root_company_id
    invited = env['liwan.access.audit'].search([
        ('action', '=', 'user.invited'), ('target_type', '=', 'user'),
        ('actor_id', '=', SUPERUSER_ID), ('company_id', '=', company.id),
    ]).mapped('target_id')
    administrators = (env.ref('base.user_admin') | env['res.users'].browse(invited).exists()).filtered(
        lambda user: user.active and not user.has_group('liwan_core.group_vendor_support'),
    )
    employee = env.ref('liwan_core.role_employee')
    for administrator in administrators:
        held = env['liwan.access.assignment'].search([
            ('user_id', '=', administrator.id), ('company_id', '=', company.id),
        ]).role_id
        if env.ref('liwan_core.role_system_admin') in held and employee not in held:
            env['liwan.access.assignment'].create({
                'user_id': administrator.id, 'role_id': employee.id, 'company_id': company.id,
            })
