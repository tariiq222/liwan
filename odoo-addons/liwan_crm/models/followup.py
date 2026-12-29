# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The follow-up engine (spec "Follow-up engine"): recorded calls, scheduling, exhaustion, recycle.

Every time is passed in as ``now`` (default: the database clock), so tests set it explicitly.
Settings changes apply to future scheduling only: nothing here rewrites a time already stored.
"""
import logging
from contextlib import contextmanager
from datetime import timedelta

from odoo import _, api, fields, models

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_crm.models.ai_agent import FEATURE
from odoo.addons.liwan_crm.models.crm_lead import DUPLICATE_PHONE_REASON

_logger = logging.getLogger(__name__)
OPEN_DOMAIN = [('active', '=', True), ('type', '=', 'opportunity')]


class LiwanCrmFollowup(models.AbstractModel):
    _name = 'liwan.crm.followup'
    _description = 'LiwanOS CRM follow-up engine'

    @api.model
    def _liwan_record_call(self, lead, outcome, note=None, duration=None, now=None, sale=None, lost_reason=None):
        """Log a call on ``lead`` and apply its outcome; return the ``crm.phonecall``.

        ``sale`` (``package``, ``final_price``, ``discount_percent``, ``user``, ``customer_id``, ``create_new``) is required by a
        ``won`` outcome. ``lost_reason`` closes a ``lost`` outcome with that reason instead of the outcome's own.
        ``duration`` is in minutes.
        """
        now = now or fields.Datetime.now()
        lead._liwan_require_open()
        sales_call = lead.liwan_sales_hot and not self.env['liwan.access.service']._liwan_is_vendor_support(self.env.user)
        served_due = lead.liwan_next_call_at if sales_call else False
        if outcome.effect == 'won':
            if not sale:
                raise ApiError(422, 'invalid', 'a sold outcome needs a package and a final price', field='package_id')
            lead._liwan_mark_won(
                sale['package'], sale['final_price'], sale['discount_percent'], sale['user'],
                customer_id=sale.get('customer_id'), create_new=sale.get('create_new', False),
            )
        elif outcome.effect == 'lost':
            lead._liwan_close_lost(lost_reason or outcome.lost_reason_id)
        elif outcome.effect == 'follow_up':
            self._liwan_schedule(lead, now)
        if sales_call:
            lead._liwan_clear_sales_priority()
            if lead.liwan_next_call_at == served_due:
                lead.liwan_next_call_at = False
        return self._liwan_log_call(lead, outcome, note, duration, now)

    @api.model
    def _liwan_log_call(self, lead, outcome, note, duration, now):
        return self.env['crm.phonecall'].with_context(mail_create_nolog=True, mail_create_nosubscribe=True).create({
            'name': outcome.name,
            'opportunity_id': lead.id,
            'company_id': lead.company_id.id,
            'team_id': lead.team_id.id,
            'partner_id': lead.partner_id.id,
            'partner_phone': lead.phone,
            'user_id': self.env.uid,
            'description': note or False,
            'duration': duration or 0.0,
            'date': now,
            'date_closed': now,
            'state': 'done',
            'liwan_outcome_id': outcome.id,
        })

    @api.model
    def _liwan_schedule(self, lead, now):
        """A follow-up outcome: count the attempt and schedule the next call, or exhaust (steps 3).

        A call of vendor support is no attempt of the sales team: it stays in the log and moves nothing.
        """
        if self.env['liwan.access.service']._liwan_is_vendor_support(self.env.user):
            return
        settings = self.env['liwan.crm.settings'].with_company(lead.company_id)._liwan_effective()
        if not settings['followup_attempts']:
            return
        attempts = lead.liwan_attempt_count + 1
        if attempts <= settings['followup_attempts']:
            lead.write({
                'liwan_attempt_count': attempts,
                'liwan_next_call_at': now + timedelta(hours=settings['followup_interval_hours']),
            })
        elif settings['after_attempts'] == 'manager':
            newly_flagged = not lead.liwan_needs_manager
            lead.write({'liwan_attempt_count': attempts, 'liwan_next_call_at': False, 'liwan_needs_manager': True})
            if newly_flagged:
                lead._liwan_notify_managers()
        else:
            lead.write({'liwan_attempt_count': attempts})
            lead._liwan_close_lost(self.env.ref('liwan_crm.lost_reason_attempts_exhausted'))
            if settings['recycle_enabled'] and lead.liwan_cycle < settings['recycle_cycles']:
                lead.liwan_recycle_at = now + timedelta(days=settings['recycle_after_days'])

    @contextmanager
    def _liwan_isolated(self, what):
        """Run a step in its own savepoint; a failure is logged with its traceback and the tick goes on."""
        try:
            with self.env.cr.savepoint():
                yield
        except Exception:
            _logger.exception('liwan_crm follow-up tick failed for %s', what)

    @api.model
    def _liwan_cron_tick(self, now=None):
        """Reopen due recycles, release due follow-ups of agents who can no longer work, ring the bell.

        Runs as the cron superuser, company by company, whatever company the environment holds. A tenant whose
        suspension or plan leaves ``crm.enabled`` unwritable is skipped: the cron changes and rings nothing for it.
        A failing company or opportunity is rolled back and logged; the others still run.
        """
        now = now or fields.Datetime.now()
        entitlements = self.env['liwan.entitlement.service']
        for company in self.env['res.company'].search([]):
            if not entitlements.with_company(company)._liwan_feature_write(FEATURE):
                continue
            scoped = self.with_company(company)
            with scoped._liwan_isolated(f'company {company.id}'):
                scoped._liwan_reopen_due_recycles(company, now)
                scoped._liwan_release_due_follow_ups(company, now)
                scoped._liwan_ring_due_follow_ups(company, now)

    @api.model
    def _liwan_reopen_due_recycles(self, company, now):
        leads = self.env['crm.lead'].with_context(active_test=False).search([
            ('company_id', '=', company.id), ('type', '=', 'opportunity'), ('active', '=', False),
            ('liwan_recycle_at', '<=', now),
        ])
        for lead in leads.with_context(active_test=True):
            with self._liwan_isolated(f'recycle of opportunity {lead.id}'):
                try:
                    lead._liwan_restart(cycles=1)
                except ApiError as error:
                    if (error.details or {}).get('reason') != DUPLICATE_PHONE_REASON:
                        raise
                    # The customer came back as a new opportunity: the recycle is consumed, not retried every tick.
                    lead.write({'liwan_recycle_at': False})
                    lead.message_post(
                        body=_('Not reopened: another open opportunity has this phone.'), subtype_xmlid='mail.mt_note',
                    )

    @api.model
    def _liwan_due_follow_ups(self, company, now):
        return self.env['crm.lead'].search([
            *OPEN_DOMAIN, ('company_id', '=', company.id), ('user_id', '!=', False),
            ('liwan_next_call_at', '<=', now),
        ])

    @api.model
    def _liwan_release_due_follow_ups(self, company, now):
        """A due follow-up whose agent can no longer work goes back to the distribution.

        In manual mode no agent takes it, so nothing would ring: the opportunity would leave the bell's scope
        (`user_id != False`) and wait unseen. The holders of ``crm.leads.assign`` are told instead, the same
        ``crm.needs_manager`` bell the follow-up engine sends when attempts are exhausted.
        """
        distribution = self.env['liwan.crm.distribution']
        released = self._liwan_due_follow_ups(company, now).filtered(
            lambda lead: not lead.user_id.active or not distribution._liwan_may_own(lead.user_id, company),
        )
        for lead in released:
            with self._liwan_isolated(f'release of opportunity {lead.id}'):
                lead._liwan_release_agent()
                distribution._liwan_assign(lead)
                if not lead.user_id:
                    lead._liwan_notify_managers()

    @api.model
    def _liwan_ring_due_follow_ups(self, company, now):
        """Ring each due follow-up's agent; never vendor support, which a failed release leaves on its opportunity."""
        service = self.env['liwan.access.service']
        for lead in self._liwan_due_follow_ups(company, now).filtered(
            lambda lead: not lead.liwan_sales_hot and not service._liwan_is_vendor_support(lead.user_id),
        ):
            with self._liwan_isolated(f'bell of opportunity {lead.id}'):
                self._liwan_ring(lead)

    @api.model
    def _liwan_ring(self, lead):
        """One ``crm.followup_due`` bell per scheduled time and agent; a rescheduled call rings again."""
        stamp = fields.Datetime.to_string(lead.liwan_next_call_at)
        partner = lead.user_id.partner_id
        self.env['liwan.notify.service']._liwan_deliver(
            'crm.lead', lead.id, 'crm.followup_due', partner, lead.name,
            key=f'crm-followup-due:{lead.id}:{stamp}:{partner.id}',
        )
