# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What an installation of CRM clears once: the people the engine seeds in its sales teams."""


def release_sales_teams(env):
    """Take vendor support out of every sales team, as its leader and as a member; the other members stay.

    Stock ``sales_team`` data names ``base.user_admin``, which is vendor support here, in its "Sales" team at every
    installation. Its records are ``noupdate`` and the membership is ``forcecreate="0"``, so no later upgrade of the
    engine writes them again.
    """
    support = env['liwan.access.service']._liwan_vendor_support_users()
    every = env(context={**env.context, 'active_test': False})
    every['crm.team'].search([('user_id', 'in', support.ids)]).write({'user_id': False})
    every['crm.team.member'].search([('user_id', 'in', support.ids)]).unlink()


def post_init_hook(env):
    release_sales_teams(env)
