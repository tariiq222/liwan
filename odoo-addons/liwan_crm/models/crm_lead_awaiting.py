# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Leads the lead intake route stored and left unassigned, and the scheduled action that gives them an agent.

The machine identity of an integration key is a share user: it cannot run the round robin (``liwan.access.service``
calls ``user.has_group()`` on other users) and the bell is delivered with a documented ``sudo()`` of ``liwan_notify``.
So the route never assigns. It stores the lead with ``liwan_awaiting_distribution`` set and asks the scheduled action
``ir_cron_lead_distribution`` to run as soon as its own transaction commits (``ir.cron._trigger``); the action also runs
every 15 minutes as a safety net. It runs as ``base.user_root``, as the follow-up action does.
"""
import logging
from datetime import timedelta

from psycopg2.errors import SerializationFailure

from odoo import api, fields, models
from odoo.exceptions import ConcurrencyError
from odoo.service.model import PG_CONCURRENCY_EXCEPTIONS_TO_RETRY

_logger = logging.getLogger(__name__)

DISTRIBUTION_CRON = 'liwan_crm.ir_cron_lead_distribution'
# One run takes the backlog in batches of this many leads, one transaction (one commit) per batch.
DISTRIBUTION_BATCH = 100
# A claim that meets a concurrent update is retried in a fresh snapshot this many times, then the run ends cleanly.
CLAIM_ATTEMPTS = 3
CLAIM_RETRY_DELAY = timedelta(minutes=1)
# What a lead or a claim fails with when another transaction got there first: worth asking again in a minute.
CONCURRENCY_ERRORS = (*PG_CONCURRENCY_EXCEPTIONS_TO_RETRY, ConcurrencyError)


class CrmLead(models.Model):
    _inherit = 'crm.lead'

    # Set by the lead intake route on a NEW lead, and by an upgrade on an open lead it takes from an account that works no
    # customer; cleared by the scheduled action in the transaction that assigns the lead. A lead created in the product is
    # never flagged. Not a customer-facing fact: no serializer reads it.
    liwan_awaiting_distribution = fields.Boolean(copy=False)
    # The intake whose route made the lead, for its fixed agent; the intake may go away before the lead is assigned.
    liwan_intake_id = fields.Many2one('crm.lead.intake', index='btree_not_null', ondelete='set null', copy=False)
    # The other intakes whose later submission matched this lead; the one that created it stays in ``liwan_intake_id``.
    liwan_matched_intake_ids = fields.Many2many(
        'crm.lead.intake', 'crm_lead_matched_intake_rel', 'lead_id', 'intake_id', copy=False,
    )
    # The SHA-256 of the text of the last submission the lead took, so a repeat of the very same text adds no second note
    # (``crm.lead.intake._liwan_merge``). A digest, not the text: the visitor's text lives in the lead and its notes only.
    liwan_intake_digest = fields.Char(copy=False)

    # The claim orders by id and reads the awaiting leads only, which are few next to every lead of the company.
    _liwan_awaiting_idx = models.Index('(id) WHERE liwan_awaiting_distribution IS TRUE')

    @api.model
    def _liwan_request_distribution(self, at=None):
        """Wake the scheduled action once the current transaction commits (at ``at`` when given, else at once).

        ``ir.cron._trigger`` adds an ``ir.cron.trigger`` row in this transaction (Odoo does it elevated, so the machine
        identity needs no row of its own) and signals the cron workers after the commit, so a rolled-back request wakes
        nobody. Without the signal the 15-minute interval still picks the lead up.
        """
        cron = self.env.ref(DISTRIBUTION_CRON, raise_if_not_found=False)
        if cron:
            cron._trigger(at)
        else:
            _logger.warning('The CRM distribution action is missing: new intake leads wait for it')

    @api.model
    def _liwan_awaiting_claim(self, after_id=0):
        """``(batch, skipped)``: up to ``DISTRIBUTION_BATCH`` awaiting leads after ``after_id`` that no other worker holds,
        locked until commit, and how many the search found that another worker holds (the batch is then short)."""
        # Archived leads are claimed too, to clear their flag. The domain, not an ``active_test=False`` context: that
        # context would reach the distribution's user search and make the inactive superuser an eligible agent.
        # The limit is on the search, not on the lock: the backlog is never read whole, and a lead another worker
        # holds is skipped, so a batch may come back short without the backlog being done.
        awaiting = self.search([
            ('liwan_awaiting_distribution', '=', True), ('active', 'in', (True, False)), ('id', '>', after_id),
        ], order='id', limit=DISTRIBUTION_BATCH)
        locked = awaiting.try_lock_for_update()
        return locked, len(awaiting) - len(locked)

    @api.model
    def _liwan_claim_batch(self, after_id):
        """``(batch, skipped)`` of the next claim, or None when a concurrent update kept it from being claimed ``CLAIM_ATTEMPTS`` times.

        The cron's transaction opens at REPEATABLE READ: a lead that changed since its snapshot fails the claim, and
        asking again in the same snapshot fails the same way. So the transaction ends and the claim is asked in a fresh
        one. Nothing is lost by it: the claim opens every batch, right after the previous commit.
        """
        for _ in range(CLAIM_ATTEMPTS):
            try:
                return self._liwan_awaiting_claim(after_id)
            except SerializationFailure:
                self.env.cr.rollback()
        return None

    @api.model
    def _liwan_cron_distribute(self):
        """Give every awaiting lead its agent and tell the agent; the cron entry point.

        The backlog goes in batches of ``DISTRIBUTION_BATCH``, committed one by one (``ir.cron._commit_progress``), so
        a long backlog never sits in one transaction. A lead is claimed with ``FOR UPDATE SKIP LOCKED``
        (``_liwan_awaiting_claim``), so two workers never take the same one, and its flag is cleared in the
        transaction that assigns it, so a second run finds nothing to do. One lead failing keeps its flag for the next
        run and never blocks the others: the run goes on past it by id, and the log names the lead id and the error
        class, no personal data. A run that is out of time, whose claim kept failing, or that passed over a lead another
        worker held or one that met a concurrent update, asks the action to run again (at once, or in a minute).
        """
        cron = self.env['ir.cron']
        after_id = 0
        # A lead another worker holds, or one that met a concurrent update, is passed over by id: ask for a run in a
        # minute, not in 15, when this one is done.
        retry = False
        while True:
            claimed = self._liwan_claim_batch(after_id)
            if claimed is None:
                _logger.warning('CRM lead distribution could not claim its leads: the action runs again shortly')
                self._liwan_request_distribution(fields.Datetime.now() + CLAIM_RETRY_DELAY)
                return
            batch, skipped = claimed
            retry = retry or bool(skipped)
            if not batch:
                break
            after_id = batch[-1].id
            for lead in batch:
                try:
                    with self.env.cr.savepoint():
                        lead._liwan_distribute_new()
                except Exception as error:  # noqa: BLE001 - isolation of one lead from the others is the point
                    transient = isinstance(error, CONCURRENCY_ERRORS)
                    _logger.log(
                        logging.WARNING if transient else logging.ERROR,
                        'CRM lead %s stays awaiting distribution: %s', lead.id, type(error).__name__,
                    )
                    retry = retry or transient
            if cron._commit_progress(len(batch)) <= 0:
                self._liwan_request_distribution()
                return
        self.env['liwan.crm.sales.request']._liwan_deliver_pending()
        if retry:
            self._liwan_request_distribution(fields.Datetime.now() + CLAIM_RETRY_DELAY)

    def _liwan_distribute_new(self):
        """Assign one claimed lead: its intake's agent, else the company's distribution; then clear the flag.

        A lead that is already assigned, closed or archived is left as it is. The agent of the intake is the one named
        when the lead is distributed, not when it was stored.
        """
        self.ensure_one()
        if self.active and self.won_status == 'pending' and not self.user_id:
            distribution = self.env['liwan.crm.distribution']
            agent = self.liwan_intake_id.user_id
            # As ``_liwan_restart``: the agent must still hold ``crm.leads.work`` in the lead's company and be in the
            # company's pool (a deactivated or removed agent, or one who lost the capability, is not eligible).
            if agent and agent in distribution._liwan_eligible_agents(self.company_id):
                self.with_context(mail_auto_subscribe_no_notify=True).write({'user_id': agent.id})
                if not self.liwan_sales_hot:
                    self._liwan_notify_assigned()
            else:
                distribution._liwan_assign(self, notify=not self.liwan_sales_hot)
        self.liwan_awaiting_distribution = False
