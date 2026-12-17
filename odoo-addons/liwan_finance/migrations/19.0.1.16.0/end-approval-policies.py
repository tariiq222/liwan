# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, Command, api

MARKER = 'liwan_finance.payment_post_grants_seeded'


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    env['liwan.finance.settings']._liwan_provision_all()
    env['liwan.access.service']._liwan_repair_builtin_role_grants()
    params = env['ir.config_parameter']
    if params.get_param(MARKER):
        return
    # Preserve only the existing authority to post a payment. Reviewing is a new grant, never implicit.
    manage = env.ref('liwan_finance.permission_finance_payments_manage')
    post = env.ref('liwan_finance.permission_finance_payments_post')
    roles = env['liwan.access.role'].search([
        ('type', '=', 'custom'), ('permission_ids', 'in', manage.ids), ('permission_ids', 'not in', post.ids),
    ])
    for role in roles:
        role._liwan_access_write({'permission_ids': [Command.link(post.id)]})
    params.set_param(MARKER, '1')
