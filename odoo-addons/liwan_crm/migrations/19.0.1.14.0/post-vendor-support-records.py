# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging

from odoo import SUPERUSER_ID, Command, api

from odoo.addons.liwan_crm.hooks import release_sales_teams
from odoo.addons.liwan_crm.models.visibility import ASSIGN_CAPABILITY
from odoo.addons.liwan_notify.models.support_approval_notification import UNOWNED_KIND

_logger = logging.getLogger(__name__)


def _release_pools(env, support):
    """Take SUPPORT out of every distribution pool. An empty pool means every agent, so a company whose round robin named
    nobody else distributes by hand until it names its agents."""
    settings = env['liwan.crm.settings'].search([('distribution_user_ids', 'in', support.ids)])
    # The pool as the distribution reads it: active users only.
    named = settings.with_context(active_test=True).filtered('distribution_user_ids')
    settings.write({'distribution_user_ids': [Command.unlink(user.id) for user in support]})
    named.filtered(
        lambda row: row.distribution_mode == 'round_robin' and not row.distribution_user_ids,
    ).write({'distribution_mode': 'manual'})


def _release_intakes(env, support):
    """No intake gives its leads to SUPPORT. Set without the model's check, which judges the stored team of the intake too
    and fails one whose team has moved to another company since."""
    intakes = env['crm.lead.intake'].search([('user_id', 'in', support.ids)])
    with env.protecting([intakes._fields['user_id']], intakes):
        intakes.user_id = False


def _hand_over(leads):
    """Give the open LEADS to their company's round robin when it has an agent; else tell the managers they wait. Where
    nobody may assign them, nobody but the tenant's administrators can change that, so they are told, once for all."""
    env = leads.env
    access = env['liwan.access.service']
    awaiting = unseen = env['crm.lead']
    for company, waiting in leads.grouped('company_id').items():
        mode = env['liwan.crm.settings'].with_company(company)._liwan_effective()['distribution_mode']
        if mode == 'round_robin' and env['liwan.crm.distribution']._liwan_eligible_agents(company):
            awaiting |= waiting
        # Who may assign is judged in the current company, which on an upgrade is the superuser's own.
        elif access.with_company(company)._liwan_users_with_capability(company, ASSIGN_CAPABILITY):
            waiting.with_company(company)._liwan_notify_managers()
        else:
            unseen |= waiting
    if awaiting:
        awaiting.write({'liwan_awaiting_distribution': True})
        awaiting._liwan_request_distribution()
    if unseen:
        companies = '، '.join(unseen.company_id.mapped('name'))
        _logger.warning('liwan_crm: nobody can assign %d leads vendor support held in %s', len(unseen), companies)
        access._liwan_tell_root_administrators(UNOWNED_KIND, (
            f'سُحب حساب دعم المورّد من {len(unseen)} من فرص العملاء في {companies}، ولا يوجد من يسندها إلى موظف. '
            'امنح أحد الموظفين دور مدير العملاء ليراها.'
        ))


def migrate(cr, version):
    """Vendor support works no customer: no lead, distribution pool, intake, sales team or follower row names it any more.

    The customer's own people stay as they are: a pool keeps its other agents. A closed lead only loses its agent, and
    its log keeps the old name. An open one goes to the round robin, whose scheduled action runs after the upgrade, or its
    managers are told that it waits for them, or the tenant's administrators when it has no manager.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    support = env['liwan.access.service']._liwan_vendor_support_users()
    release_sales_teams(env)
    _release_pools(env, support)
    _release_intakes(env, support)
    leads = env['crm.lead'].search([('user_id', 'in', support.ids)])
    leads._liwan_release_agent()
    # The distribution reads people in the ordinary context, which leaves archived users out.
    _hand_over(leads.filtered(lambda lead: lead.active and lead.won_status == 'pending').with_context(active_test=True))
    # A follower of a sales team becomes a follower of every new lead of it, so both go.
    env['mail.followers'].search([
        ('res_model', 'in', ('crm.lead', 'crm.team')), ('partner_id', 'in', support.partner_id.ids),
    ]).unlink()
