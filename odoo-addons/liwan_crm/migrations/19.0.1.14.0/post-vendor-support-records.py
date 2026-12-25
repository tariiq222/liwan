# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, Command, api

from odoo.addons.liwan_crm.hooks import release_sales_teams


def migrate(cr, version):
    """Vendor support works no customer: no lead, distribution pool, intake, sales team or follower row names it any more.

    The customer's own people stay as they are: a pool keeps its other agents. A closed lead only loses its agent, and
    its log keeps the old name. An open one waits for the distribution, whose scheduled action runs after the upgrade.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    support = env['liwan.access.service']._liwan_vendor_support_users()
    release_sales_teams(env)
    env['liwan.crm.settings'].search([('distribution_user_ids', 'in', support.ids)]).write({
        'distribution_user_ids': [Command.unlink(user.id) for user in support],
    })
    env['crm.lead.intake'].search([('user_id', 'in', support.ids)]).write({'user_id': False})
    leads = env['crm.lead'].search([('user_id', 'in', support.ids)])
    leads._liwan_release_agent()
    waiting = leads.filtered(lambda lead: lead.active and lead.won_status == 'pending')
    if waiting:
        waiting.write({'liwan_awaiting_distribution': True})
        waiting._liwan_request_distribution()
    # A follower of a sales team becomes a follower of every new lead of it, so both go.
    env['mail.followers'].search([
        ('res_model', 'in', ('crm.lead', 'crm.team')), ('partner_id', 'in', support.partner_id.ids),
    ]).unlink()
