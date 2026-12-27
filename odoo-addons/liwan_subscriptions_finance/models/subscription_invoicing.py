# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The invoicing of one subscription, under its lock: one live invoice for the period that is due, never two.

What is due is Subscriptions' answer (``_liwan_due_charges``); this module only makes the invoice for it. An open invoice
of the subscription that no charge carries is adopted when it bills the due charge, and retired otherwise (a draft that was
never posted is deleted, anything else is cancelled; an invoice ZATCA made final is left to the accountant). A draft that
was posted before is never posted or deleted by the run. A refusal of Finance (a locked period, an approval or segregation
rule, a missing journal) leaves the draft as it is, with a warning in the log; no grace clock starts.
"""
import logging

from odoo import models
from odoo.exceptions import UserError

from .account_move import period_label
from odoo.addons.liwan_finance.serializers.zatca import zatca_content_final

_logger = logging.getLogger(__name__)


class LiwanSubscriptionInvoicing(models.Model):
    _inherit = 'liwan.subscription'

    def _liwan_attempt(self, label, action, *args):
        """Run ``action(*args)`` in a savepoint and answer ``[result]``; a refusal leaves the invoice as it was, is logged and
        answers ``[]``."""
        try:
            with self.env.cr.savepoint():
                return [action(*args)]
        except UserError as error:
            _logger.warning('subscription %s: %s refused: %s', self.reference, label, error)
            return []

    def _liwan_open_invoices(self):
        """The draft and posted customer invoices of this subscription."""
        return self.env['account.move'].search([
            ('liwan_subscription_id', '=', self.id), ('move_type', '=', 'out_invoice'), ('state', 'in', ('draft', 'posted')),
        ], order='id')

    def _liwan_invoice_due(self):
        """Make the invoice of the charge due now, once: adopt, post, create or retire what the open invoices call for.

        An invoice a charge carries is left alone. Once the subscription ended the unpaid one of the unsettled charge is
        retired, unless a cheque paused the grace of its period: a period served on a cheque, or a settled one whose money
        came back, keeps its receivable."""
        self.ensure_one()
        today = self._liwan_today(self.company_id)
        due = next(iter(self._liwan_due_charges(today)), None) if self.status != 'ended' else None
        kept = set(self.charge_ids.filtered(
            lambda charge: charge.settlement or charge.liwan_clock_resumes_on or self.status != 'ended',
        ).mapped('invoice_id'))
        for move in self._liwan_open_invoices():
            if move.id in kept or move.payment_state == 'reversed':
                continue
            if due and move._liwan_bills(due):
                self._liwan_take(move, due)
                due = None
            elif move.state == 'draft' or move.payment_state == 'not_paid':
                self._liwan_retire(move)
        if due and not self._liwan_has_live_invoice(due):
            self._liwan_create(due)

    def _liwan_has_live_invoice(self, due):
        """Whether a posted invoice of this period still stands (one that money touched, or that could not be retired):
        the period is then never billed a second time."""
        live = self._liwan_open_invoices().filtered(
            lambda move: move.state == 'posted' and move.payment_state != 'reversed' and move.invoice_origin == period_label(due),
        )
        if live:
            _logger.warning('subscription %s: invoice %s stands for the period, not billed again', self.reference, live.ids)
        return bool(live)

    def _liwan_take(self, move, due):
        """The open invoice ``move`` already bills ``due``: a posted one is adopted, a waiting draft is posted (one that
        was posted before is left to the person who reset it)."""
        if move.state == 'posted':
            self._liwan_attempt('adopting the invoice', self._liwan_adopt, move, due)
        elif not move.posted_before:
            self._liwan_post(move)

    def _liwan_adopt(self, move, due):
        """Report a posted invoice created, and paid when money already settled it."""
        self._liwan_report_invoice_created(due, move.id)
        move._liwan_report_paid()

    def _liwan_post(self, move):
        if self._liwan_attempt('posting the invoice', move.action_post):
            self.env['liwan.finance.audit.event']._liwan_log('invoice_posted', move, outcome=move.state)

    def _liwan_retire(self, move):
        """An open invoice that bills nothing that is due: a draft never posted is deleted, any other is cancelled."""
        if move.state == 'posted' and zatca_content_final(move):
            _logger.warning('subscription %s: invoice %s keeps its ZATCA chain number and is left open', self.reference, move.id)
            return
        Audit = self.env['liwan.finance.audit.event']
        if move.state == 'draft' and not move.posted_before:
            if self._liwan_attempt('deleting the draft', move.unlink):
                Audit._liwan_log('invoice_deleted', move, fields_written=('unlink',), outcome='deleted', company=self.company_id)
        elif self._liwan_attempt('cancelling the invoice', move.button_cancel):
            Audit._liwan_log('invoice_cancelled', move, fields_written=('state',), outcome=move.state)

    def _liwan_create(self, due):
        """The draft invoice of ``due``, then posted. The draft stays when Finance refuses to post it."""
        journal = self.env['account.journal'].search([('company_id', '=', self.company_id.id), ('type', '=', 'sale')], limit=1)
        if not journal or self.currency_id != self.company_id.currency_id:
            _logger.warning('subscription %s: no sales journal, or not in the company currency: not invoiced', self.reference)
            return
        made = self._liwan_attempt('creating the invoice', self._liwan_make, due, journal)
        if made:
            self._liwan_post(made[0])

    def _liwan_make(self, due, journal):
        Move = self.env['account.move']
        values = Move._liwan_subscription_values(due, journal)
        invoice = Move.create(values)
        if not invoice._liwan_bills(due):
            raise UserError(self.env._('The invoice does not bill the amount the subscription has due.'))
        self.env['liwan.finance.audit.event']._liwan_log('invoice_created', invoice, fields_written=tuple(values), outcome=invoice.state)
        return invoice
