# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, Command, api


def migrate(cr, version):
    """Vendor support does no task of a ticket: one that names it loses it, with its follower row. A task that named nobody
    else has no assignee and stays with the person who created it."""
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    support = env['liwan.access.service']._liwan_vendor_support_users()
    tasks = env['project.task'].search([('liwan_helpdesk_ticket_id', '!=', False), ('user_ids', 'in', support.ids)])
    tasks.write({'user_ids': [Command.unlink(user.id) for user in support]})
    env['mail.followers'].search([
        ('res_model', '=', 'project.task'), ('res_id', 'in', tasks.ids), ('partner_id', 'in', support.partner_id.ids),
    ]).unlink()
