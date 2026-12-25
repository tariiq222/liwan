# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, Command, api


def migrate(cr, version):
    """Vendor support is nobody's agent: no team, no ticket and no follower row of the desk names it any more.

    The customer's own people stay as they are: a team keeps its other members, and one that support led has no leader
    until the customer names one. A closed ticket is released as an open one is; the ticket's log keeps the old name.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    support = env['liwan.access.service']._liwan_vendor_support_users()
    teams = env['helpdesk.ticket.team']
    teams.search([('user_id', 'in', support.ids)]).write({'user_id': False})
    teams.search([('user_ids', 'in', support.ids)]).write({'user_ids': [Command.unlink(user.id) for user in support]})
    env['helpdesk.ticket'].search([('user_id', 'in', support.ids)]).write({'user_id': False})
    # A follower of a team becomes a follower of every new ticket of it, so both go.
    env['mail.followers'].search([
        ('res_model', 'in', ('helpdesk.ticket', 'helpdesk.ticket.team', 'helpdesk.sla')), ('partner_id', 'in', support.partner_id.ids),
    ]).unlink()
