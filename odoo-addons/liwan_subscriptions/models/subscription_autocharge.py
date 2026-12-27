# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The automatic charge of a renewal: the invoice of a renewal is charged once to the customer's saved card.

The invoice of an active subscription queues its charge row (``due``); an hourly cron, also woken by the queueing, walks the
rows. A row is claimed (``requested``, committed) before ``liwan.payments.service`` is called, and what that call answers is
never taken for the outcome: the attempt it stored is read again, by the call's own run or by any later one. A row that has
an attempt on any invoice it ever carried is never charged again, so a billing period gets at most one automatic attempt.

Each row is worked under an advisory lock of its own, held on a cursor of its own; every step opens a new cursor after that
lock and commits it, so no step reads what was true before another runner finished, and nothing is locked or uncommitted
while the gateway is asked (recording a payment runs the billing bridge, which locks the subscription). Nothing here changes
a status, a grace day or a suspension: a charge that is not paid leaves the invoice to the ordinary pay link.
"""
import logging
from contextlib import contextmanager

from odoo import api, models

from . import gate
from .subscription_charge import (
    DUE,
    FAILED,
    PAID,
    PENDING,
    REQUESTED,
    SKIPPED,
    UNKNOWN,
)
from .subscription_timers import FEATURE
from odoo.addons.liwan_payments.models.payer_service import (
    UNRESOLVED_CHARGE,
    payment_stuck,
)
from odoo.addons.liwan_payments.models.payments_charge_service import (
    FAILED_STATE,
    IN_PROGRESS_STATE,
    PAID_STATE,
    UNKNOWN_STATE,
)

_logger = logging.getLogger(__name__)

AUTOCHARGE_CRON = 'liwan_subscriptions.ir_cron_liwan_subscriptions_autocharge'
PAYMENTS_FEATURE = 'payments.enabled'
LOCK_SCOPE = 'liwan.subscription.autocharge'
# The refusals that pass by themselves: the row waits for the next run.
PASSING_REFUSALS = ('busy', 'in_progress')
# Which attempt speaks for the row when its invoices carry several: the money first, then one that may still bring it.
ATTEMPT_RANK = {PAID_STATE: 0, IN_PROGRESS_STATE: 1, UNKNOWN_STATE: 2, FAILED_STATE: 3}
# The states in which no answer of the gateway is awaited, and the outcomes of an attempt whose money no invoice shows: it was
# never recorded, or its payment was deleted afterwards.
FINAL_STATES = ('done', 'error', 'cancel')
NOT_RECORDED = 'not_recorded'
PAYMENT_MISSING = 'payment_missing'
# The outcome of an attempt whose money is recorded on the customer, for an invoice the end of the subscription cancelled.
PAID_AFTER_END = 'paid_after_end'


class LiwanSubscriptionAutocharge(models.Model):
    _inherit = 'liwan.subscription.charge'

    # ---- the queue ----

    def _liwan_autocharge_queue(self):
        """An invoice was just reported for this row, under the lock of its subscription: queue it when it bills a renewal
        (the subscription is active) and no automatic charge was made for the period."""
        self.ensure_one()
        subscription = self.subscription_id
        if (
            self.autocharge_state in (False, SKIPPED) and not self.settlement
            and subscription.status == 'active' and not subscription.renewal_stopped
        ):
            self._liwan_autocharge_write(DUE)
            self.env.ref(AUTOCHARGE_CRON)._trigger()

    # ---- the run ----

    @api.model
    def _liwan_run_autocharges(self):
        """The hourly run: every row that is queued, asked or waiting for its outcome, and every row given up whose payment
        arrived after all. A row that must wait counts as processed, so the cron does not repeat itself for it."""
        if not self.env['liwan.entitlement.service']._liwan_feature_write(FEATURE):
            return
        cron = self.env['ir.cron']
        charges = self.search([
            '|', ('autocharge_state', 'in', (DUE, REQUESTED, PENDING)),
            '&', ('autocharge_tx_id.state', '=', 'done'),
            '|', '&', ('autocharge_state', '=', FAILED), ('autocharge_reason', '=', 'authentication_required'),
            '&', ('autocharge_state', '=', UNKNOWN), ('autocharge_reason', '=', 'key_replaced'),
        ], order='id')
        cron._commit_progress(remaining=len(charges))
        for charge in charges:
            charge._liwan_autocharge_run_row()
            if cron._commit_progress(1) <= 0:
                return

    def _liwan_autocharge_run_row(self):
        """Advance this row unless another runner holds it. An error costs this row its turn, never the others: whatever was
        committed before it is what the next run continues from."""
        self.ensure_one()
        with self.env.registry.cursor() as holder:
            holder.execute('SELECT pg_try_advisory_xact_lock(hashtext(%s), %s)', [LOCK_SCOPE, self.id])
            if not holder.fetchone()[0]:
                return
            try:
                self._liwan_autocharge_advance()
            except Exception:
                _logger.exception('automatic charge of subscription charge %s failed', self.id)

    @contextmanager
    def _liwan_autocharge_step(self):
        """This row on a new cursor that commits when the block ends."""
        with self.env.registry.cursor() as cursor:
            yield self.with_env(self.env(cr=cursor))

    def _liwan_autocharge_advance(self):
        """Judge the row, and when it is to be charged: claim it, commit, ask for the charge, then record what is stored."""
        with self._liwan_autocharge_step() as charge:
            invoice_id = charge._liwan_autocharge_claim()
        if not invoice_id:
            return
        with self._liwan_autocharge_step() as charge:
            company = charge.subscription_id.company_id
            answer = charge.env['liwan.payments.service'].with_company(company)._liwan_charge_invoice(
                charge.env['account.move'].with_company(company).browse(invoice_id),
            )
        with self._liwan_autocharge_step() as charge:
            charge._liwan_autocharge_record(invoice_id, answer)

    # ---- the steps ----

    def _liwan_autocharge_claim(self):
        """The first step: follow the attempt when there is one; otherwise judge the row, and answer the id of the invoice
        to charge once the row is claimed for it (``requested``), else None."""
        if self.autocharge_state in (False, PAID, SKIPPED):
            return None  # Another runner ended it after this run listed the row.
        attempt = self.autocharge_tx_id or self._liwan_autocharge_attempt()
        if attempt:
            self._liwan_autocharge_follow(attempt)
        elif self.autocharge_state == PENDING or (
            self.autocharge_state == REQUESTED and self._liwan_autocharge_invoice_missing()
        ):
            # An attempt may have been made, and what would tell of it is gone.
            self._liwan_autocharge_give_up('invoice_missing')
        elif self.autocharge_state in (DUE, REQUESTED):
            return self._liwan_autocharge_judge()
        return None

    def _liwan_autocharge_judge(self):
        """A row with no attempt: the id of its invoice once it is claimed, else None (it ended, or it waits)."""
        subscription = self.subscription_id
        invoice = self.env['account.move'].browse(self.invoice_id).exists()
        if not self.invoice_id:
            self._liwan_autocharge_set(None)
        elif self.settlement or subscription.status != 'active' or subscription.renewal_stopped:
            self._liwan_autocharge_set(SKIPPED)
        elif not self._liwan_autocharge_bills(invoice):
            self._liwan_autocharge_set(SKIPPED, 'not_payable')
        elif not self._liwan_autocharge_waits(invoice) and self._liwan_autocharge_set(REQUESTED):
            return invoice.id
        return None

    def _liwan_autocharge_record(self, invoice_id, answer):
        """The last step: the attempt the call names is followed as it is stored; a refusal made none, so the row waits for
        the next run or is given to the ordinary pay link. A refusal of an invoice the row no longer carries says nothing
        about the row: the next run judges it."""
        reason = answer['reason']
        if answer['transaction_id']:
            self._liwan_autocharge_follow(self.env['payment.transaction'].browse(answer['transaction_id']))
        elif self.invoice_id != invoice_id:
            return
        elif reason in PASSING_REFUSALS or (reason == 'not_payable' and self._liwan_autocharge_being_paid()):
            self._liwan_autocharge_set(DUE)
        else:
            self._liwan_autocharge_set(SKIPPED, reason)

    def _liwan_autocharge_follow(self, attempt):
        """Bring the row to what its stored ``attempt`` says. The one mapping of an outcome, whoever asks."""
        report = self._liwan_autocharge_report(attempt)
        reason = report['reason']
        if report['state'] == PAID_STATE:
            if self._liwan_autocharge_set(PAID, attempt=attempt):
                self._liwan_autocharge_check_money(attempt)
        elif self.autocharge_state in (FAILED, UNKNOWN):
            self._liwan_autocharge_check_overdue(attempt, reason)
        elif report['state'] == FAILED_STATE:
            if self._liwan_autocharge_set(FAILED, reason, attempt):
                self._liwan_autocharge_tell_failed(attempt, reason)
        elif reason == 'key_replaced':
            self._liwan_autocharge_give_up(reason, attempt)
        elif self.autocharge_state == PENDING or self._liwan_autocharge_set(PENDING, attempt=attempt):
            self._liwan_autocharge_check_overdue(attempt, reason)

    def _liwan_autocharge_give_up(self, reason, attempt=None):
        """The outcome cannot be known: a person checks the gateway, and nothing is charged again."""
        if self._liwan_autocharge_set(UNKNOWN, reason, attempt):
            self._liwan_autocharge_tell_team(attempt, reason)

    # ---- the money of a paid attempt ----

    def _liwan_autocharge_check_money(self, attempt):
        """The attempt paid: tell the seller when its money is not what settles this row, with the events the billing reports
        use: it paid an invoice the row no longer carries (``unknown_payment``), or a period already covered by hand or an
        invoice that other money had settled (``double_payment``). What a billing report told already is not repeated. The
        team is told as well when the payment was deleted before this run read the attempt, and when the subscription has ended
        and no period of it carries the money."""
        subscription = self.subscription_id
        replaced = self._liwan_autocharge_tell_replaced(attempt)
        if not attempt.payment_id:
            self._liwan_autocharge_tell_team(attempt, PAYMENT_MISSING)
        elif replaced and subscription.status == 'ended':
            self._liwan_autocharge_tell_team(attempt, PAID_AFTER_END)
        if (
            not replaced
            and (self.settlement == 'manual' or self._liwan_autocharge_overpaid(attempt))
            and not self._liwan_autocharge_seller_told('double_payment', self.id)
        ):
            subscription._liwan_alert(
                'double_payment', subscription._liwan_today(subscription.company_id), self.id,
                self._liwan_autocharge_detail(attempt, 'double_payment'),
            )

    def _liwan_autocharge_tell_replaced(self, attempt):
        """Whether the row no longer carries the invoice ``attempt`` took money for; the seller is then told, once."""
        invoice_id = self._liwan_autocharge_charged_invoice_id(attempt)
        if invoice_id == self.invoice_id:
            return False
        if not self._liwan_autocharge_seller_told('unknown_payment', invoice_id):
            self.subscription_id._liwan_alert_voided_payment(invoice_id)
        return True

    def _liwan_autocharge_charged_invoice_id(self, attempt):
        """The id of the invoice ``attempt`` was made on. A deleted invoice is gone from the attempt: the latest ``void`` entry
        of this row names it, and with no such entry it is the one the row still carries."""
        if attempt.invoice_ids:
            return attempt.invoice_ids[:1].id
        voided = self.env['liwan.subscription.log'].search(
            [('charge_id', '=', self.id), ('kind', '=', 'void')], order='id desc', limit=1,
        )
        return voided.invoice_id or self.invoice_id

    def _liwan_autocharge_seller_told(self, kind, step):
        """Whether the seller was told of ``kind`` for ``step``, on any day: a billing report may have told it the day before
        this run reads the attempt."""
        return bool(self.env['liwan.subscription.notice'].search_count([
            ('subscription_id', '=', self.subscription_id.id), ('kind', '=', kind), ('step', '=', step),
            ('audience', '=', 'seller'),
        ], limit=1))

    @api.model
    def _liwan_autocharge_overpaid(self, attempt):
        """Whether the invoice did not need all the money of ``attempt``: the payment's entry is reconciled with the invoice
        for what the invoice still asked, so what stays open on the customer's account came on top. A deleted payment shows
        nothing."""
        payment = attempt.payment_id
        if not payment:
            return False
        lines = payment.move_id.line_ids.filtered(lambda line: line.account_id == payment.destination_account_id)
        return not payment.currency_id.is_zero(sum(lines.mapped('amount_residual_currency')))

    # ---- the attempt ----

    def _liwan_autocharge_invoice_ids(self):
        """Every invoice this row ever carried: the log keeps the voided ones."""
        logged = self.env['liwan.subscription.log'].search([('charge_id', '=', self.id), ('kind', '=', 'invoice')])
        return [invoice_id for invoice_id in {*logged.mapped('invoice_id'), self.invoice_id} if invoice_id]

    def _liwan_autocharge_invoice_missing(self):
        invoice_ids = self._liwan_autocharge_invoice_ids()
        return len(self.env['account.move'].browse(invoice_ids).exists()) < len(invoice_ids)

    def _liwan_autocharge_attempt(self):
        """The off-session attempt made on an invoice of this row, by whoever made it; empty when there is none."""
        attempts = self.env['payment.transaction'].search([
            ('operation', '=', 'offline'), ('source_transaction_id', '=', False),
            ('invoice_ids', 'in', self._liwan_autocharge_invoice_ids()),
        ], order='id desc')
        return attempts.sorted(lambda attempt: ATTEMPT_RANK[self._liwan_autocharge_report(attempt)['state']])[:1]

    def _liwan_autocharge_report(self, attempt):
        """What the payments service reads in a stored attempt. A pure read: it asks no gateway and starts nothing."""
        return self.env['liwan.payments.service']._liwan_charge_report(attempt)

    def _liwan_autocharge_check_overdue(self, attempt, reason):
        """Tell the team of an attempt that needs a person: its money arrived and is not recorded, or it has no answer for a
        day (the ``reason`` of the report). The seller hears as well of unrecorded money taken for an invoice that was
        replaced; once it is recorded the row becomes ``paid`` and says so itself (``_liwan_autocharge_check_money``)."""
        now = self.subscription_id._liwan_now()
        if payment_stuck(attempt, now):
            self._liwan_autocharge_tell_team(attempt, NOT_RECORDED)
            self._liwan_autocharge_tell_replaced(attempt)
        elif attempt.state not in FINAL_STATES and attempt.create_date < now - UNRESOLVED_CHARGE:
            self._liwan_autocharge_tell_team(attempt, reason)

    # ---- the checks before a charge ----

    def _liwan_autocharge_bills(self, invoice):
        """Whether ``invoice`` is a customer invoice of this subscription's customer, company and currency."""
        subscription = self.subscription_id
        return invoice.move_type == 'out_invoice' and (invoice.partner_id, invoice.company_id, invoice.currency_id) == (
            subscription.partner_id, subscription.company_id, subscription.currency_id,
        )

    def _liwan_autocharge_waits(self, invoice):
        """Whether the charge is not made yet: before its day, while a gate is closed, or while a credit note of the invoice
        waits to be reconciled (what is really owed is not known)."""
        company = self.subscription_id.company_id
        service = self.env['liwan.entitlement.service']
        return (
            self.subscription_id._liwan_today(company) < self.due_on
            or not service._liwan_feature_write(PAYMENTS_FEATURE)
            or not service._liwan_may_act_outward()
            or any(
                note.state == 'posted' and not note.currency_id.is_zero(note.amount_residual)
                for note in invoice.reversal_move_ids
            )
        )

    def _liwan_autocharge_being_paid(self):
        """Whether another payment of the invoice is on its way."""
        invoice = self.env['account.move'].browse(self.invoice_id).exists()
        return bool(invoice) and self.env['liwan.payments.payer']._liwan_status(invoice) == 'processing'

    # ---- the writes ----

    def _liwan_autocharge_set(self, state, reason=None, attempt=None):
        """Bring the row to ``state`` under the lock of its subscription; False, and nothing written, when another
        transaction holds it (the next run finds the row as it is)."""
        if not self.subscription_id._liwan_try_lock():
            return False
        self._liwan_autocharge_write(state, reason, attempt)
        return True

    def _liwan_autocharge_write(self, state, reason=None, attempt=None):
        with gate.opened(self._name, self.ids):
            self.write({
                'autocharge_state': state, 'autocharge_reason': reason, 'autocharge_tx_id': attempt.id if attempt else False,
            })

    # ---- what is told ----

    def _liwan_autocharge_tell_team(self, attempt, outcome):
        """Tell the team that the outcome has to be checked, once per row; every distinct outcome is logged, once."""
        self.subscription_id._liwan_notify_team('charge_unknown', self.due_on, self.id)
        self._liwan_autocharge_log(attempt, outcome)

    def _liwan_autocharge_tell_failed(self, attempt, reason):
        """Tell the seller that the invoice stays open; a row settled meanwhile owes nothing, so its failure is only logged."""
        if self.settlement:
            self._liwan_autocharge_log(attempt, reason)
        else:
            self.subscription_id._liwan_alert(
                'charge_failed', self.due_on, self.id, self._liwan_autocharge_detail(attempt, reason),
            )

    def _liwan_autocharge_detail(self, attempt, outcome):
        invoice_id = self._liwan_autocharge_charged_invoice_id(attempt) if attempt else self.invoice_id
        return f'automatic charge of invoice {invoice_id or "none"}: {outcome}'

    def _liwan_autocharge_log(self, attempt, outcome):
        """One ``alert`` row per outcome of this row, however often a run finds it."""
        detail = self._liwan_autocharge_detail(attempt, outcome)
        if not self.env['liwan.subscription.log'].search_count(
            [('charge_id', '=', self.id), ('kind', '=', 'alert'), ('detail', '=', detail)], limit=1,
        ):
            self.subscription_id._liwan_log('alert', 'system', detail=detail, charge=self)
