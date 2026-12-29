# Part of Odoo. See LICENSE file for full copyright and licensing details.
from collections import defaultdict

from psycopg2.errors import UniqueViolation

from odoo import api, models
from odoo.exceptions import ConcurrencyError
from odoo.tools import SQL

from odoo.addons.liwan_api.controllers.common import ApiError

WORK_CAPABILITY = 'crm.leads.work'
# `details.reason` of the 422 for someone who cannot be an agent; the UI words it (`errors.reasons`).
AGENT_NOT_ELIGIBLE = 'crm_agent_not_eligible'
# A competing transaction committed the company's rotation row after this snapshot opened; Odoo replays the request.
ROTATION_RACE = 'the CRM rotation was created concurrently; retry in a fresh snapshot'


def agent_not_eligible():
    """The 422 for an agent who cannot take opportunities."""
    return ApiError(
        422, 'invalid', 'the chosen agent cannot take opportunities', field='user_id',
        details={'reason': AGENT_NOT_ELIGIBLE},
    )


class LiwanCrmDistribution(models.AbstractModel):
    """Who takes a new opportunity: round robin, the manual pool, or the agent chosen at import."""

    _name = 'liwan.crm.distribution'
    _description = 'LiwanOS CRM distribution'

    @api.model
    def _liwan_may_own(self, user, company):
        """Whether ``user`` may be the agent of an opportunity of ``company``: a holder of ``crm.leads.work`` there who is
        not vendor support, which administers CRM and works no customer."""
        service = self.env['liwan.access.service']
        return not service._liwan_is_vendor_support(user) and service._liwan_has_capability(
            user, WORK_CAPABILITY, company=company,
        )

    @api.model
    def _liwan_eligible_agents(self, company):
        """Active company users, ordered by id, who may own an opportunity of ``company`` (``_liwan_may_own``).

        The company's pool narrows the candidates; an empty pool means every user of the company.
        The search itself guarantees active and company membership on both paths. The capability is
        read with ``company`` as the current company, so a branch lead is judged in its own company.
        """
        scoped = self.with_company(company).env
        pool = scoped['liwan.crm.settings']._liwan_effective()['distribution_user_ids']
        domain = [('company_ids', 'in', company.id), ('share', '=', False)]
        if pool:
            domain.append(('id', 'in', pool))
        distribution = scoped['liwan.crm.distribution']
        return scoped['res.users'].search(domain, order='id').filtered(
            lambda user: distribution._liwan_may_own(user, company),
        )

    @api.model
    def _liwan_assign(self, leads, mode=None, agent=None, *, notify=True):
        """Set ``user_id`` on ``leads`` by ``mode`` (default: the lead company's setting).

        ``manual`` changes nothing. ``on_import`` assigns ``agent`` (422 unless eligible; no
        agent leaves the leads alone). ``round_robin`` takes the next eligible agent after the
        one who took the previous opportunity. A lead without a company is never assigned.
        Each agent who newly receives an opportunity gets the ``crm.assigned`` bell, unless they assigned it
        themselves. Runs in the caller's environment, as the acting user or as the cron superuser.
        """
        groups = defaultdict(list)
        for lead in leads.filtered('company_id').sorted('id'):
            groups[lead.company_id].append(lead.id)
        for company, ids in groups.items():
            company_leads = leads.browse(ids).with_context(mail_auto_subscribe_no_notify=True)
            agents_before = {lead.id: lead.user_id for lead in company_leads}
            effective = mode or self.env['liwan.crm.settings'].with_company(company)._liwan_effective()[
                'distribution_mode'
            ]
            if effective == 'on_import':
                self._liwan_assign_chosen(company_leads, company, agent)
            elif effective == 'round_robin':
                self._liwan_assign_round_robin(company_leads, company)
            if notify:
                company_leads.filtered(lambda lead: lead.user_id != agents_before[lead.id])._liwan_notify_assigned()

    @api.model
    def _liwan_assign_chosen(self, leads, company, agent):
        if not agent:
            return
        if agent not in self._liwan_eligible_agents(company):
            raise agent_not_eligible()
        leads.write({'user_id': agent.id})

    @api.model
    def _liwan_assign_round_robin(self, leads, company):
        eligible_ids = self._liwan_eligible_agents(company).ids
        if not eligible_ids:
            return
        rotation = self._liwan_locked_rotation(company)
        last_id = rotation.last_user_id.id
        picks = defaultdict(list)
        for lead in leads:
            last_id = next((user_id for user_id in eligible_ids if user_id > last_id), eligible_ids[0])
            picks[last_id].append(lead.id)
        for user_id, ids in picks.items():
            leads.browse(ids).write({'user_id': user_id})
        rotation.last_user_id = last_id

    @api.model
    def _liwan_locked_rotation(self, company):
        """The company's rotation row, created on first use, locked until commit with a fresh read.

        ``FOR UPDATE`` serialises every allocation for ``company``. A first use that races another
        transaction may find the row committed after its snapshot opened, which this REPEATABLE READ
        transaction cannot read; ``_liwan_create_rotation`` then raises ``ConcurrencyError``, and
        Odoo's request retry (``odoo.service.model.retrying``) replays it in a snapshot that sees the row.
        """
        rotation = self._liwan_rotation(company) or self._liwan_create_rotation(company)
        rotation.flush_recordset()
        self.env.cr.execute(SQL('SELECT 1 FROM %s WHERE id = %s FOR UPDATE', SQL.identifier(rotation._table), rotation.id))
        rotation.invalidate_recordset(['last_user_id'])
        return rotation

    @api.model
    def _liwan_create_rotation(self, company):
        """The new rotation row, or the one a competing transaction created, if this snapshot can read it.

        A unique violation means another transaction committed the row. When this snapshot cannot read
        it, the caller must not go on with an empty row: the conflict is raised as retryable instead.
        """
        try:
            with self.env.cr.savepoint():
                return self.env['liwan.crm.rotation'].with_company(company).create({'company_id': company.id})
        except UniqueViolation:
            rotation = self._liwan_rotation(company)
        if not rotation:
            raise ConcurrencyError(ROTATION_RACE)
        return rotation

    @api.model
    def _liwan_rotation(self, company):
        return self.env['liwan.crm.rotation'].with_company(company).search([('company_id', '=', company.id)], limit=1)
