# Part of Odoo. See LICENSE file for full copyright and licensing details.
from collections import defaultdict

from odoo import Command, fields, models
from odoo.tools import clean_context, float_round

from odoo.addons.liwan_finance.serializers.paid_invoice import dump_paid_invoice_data

EVENT_TYPE = 'finance.invoice.paid'


class AccountMove(models.Model):
    """The ``finance.invoice.paid`` event: Finance announces every customer invoice that becomes paid, once.

    The announcement is a fact stored on the invoice (``liwan_paid_announced_at``): it is decided the first time Odoo
    reports the invoice as paid with every cheque that settles it collected, and is never decided again. It is set also
    when nobody listens or the feature is off, so an endpoint created later never receives the history. A copy, a
    duplicate or a reversal does not inherit it. What was announced is stored with it
    (``liwan.finance.paid.announcement``) and serves the event and the pull alike.

    An invoice that is unreconciled after the announcement keeps it: the event is not retracted and a second payment
    emits nothing. A credit note posted after the announcement sends nothing and corrects nothing.
    """
    _inherit = 'account.move'

    liwan_paid_announced_at = fields.Datetime(copy=False, readonly=True)

    def _invoice_paid_hook(self):
        """An invoice just paid (or on its way to be): announce it, next to the reminders' cancel."""
        result = super()._invoice_paid_hook()
        self._liwan_announce_paid()
        return result

    def _liwan_paid_announceable(self):
        """A posted customer invoice (a debit note is one; a credit note, a bill and a receipt are not) that is paid
        and was not announced yet.

        ``in_payment`` counts: the payment is registered and only the bank statement is awaited, which is exactly when
        Odoo passes the invoice to ``_invoice_paid_hook`` (``partial`` never reaches it). An invoice of zero total is
        passed at posting and counts too.
        """
        self.ensure_one()
        return (
            self.move_type == 'out_invoice' and self.state == 'posted'
            and self.payment_state in ('paid', 'in_payment') and not self.liwan_paid_announced_at
        )

    def _liwan_uncollected_cheques(self):
        """The customer cheques reconciled with these invoices that the bank has not collected yet.

        Odoo reports an invoice as paid when its cheque is recorded; the money arrives when the cheque clears, and a
        bounce reopens the invoice instead. The cheques section of the settings is not asked: closing it does not
        collect the cheques already recorded.
        """
        return self._get_reconciled_payments()._liwan_uncollected()

    def _liwan_announce_paid(self):
        """Claim the paid invoices of ``self``, store what each announces and emit its event, in id order, in this transaction.

        An invoice that waits for a cheque is left unclaimed; ``account.move.line._reconcile_post_hook`` asks again when
        the cheque clears.

        The claim is a plain write flushed before anything is stored or emitted. Odoo runs under REPEATABLE READ, so a
        concurrent transaction that claimed the same invoice makes this write fail with a serialization error, and a
        rollback undoes the claim, the announcement and the event. A request is retried and then finds the claim; a cron
        (autopost posting a zero-total invoice) rolls back and the next run does it, so nothing is lost or doubled. The
        announcement and the event belong to the invoice's own company, not to the company of the user.

        Elevated on purpose (one documented case in tools/arch_documented_sudo.json): stock's ``account.move.write``
        reads the journal, the announcement reads the products and the customer, and no ACL row grants its create. A branch
        invoice may use those of its parent company, which a payer scoped to the branch cannot read, and a cheque or
        payment of one of them may settle an invoice of the other, whose company the payer cannot even select; the
        announcement must neither refuse the payment nor depend on who paid.

        The announcement refers to the customer whose reference it copies. An erase holds that customer's row, so the
        insert waits for it and then fails with a serialization error, and the replay copies nothing (``privacy_hooks.py``).
        """
        paid = self.sudo().filtered(lambda move: move._liwan_paid_announceable()).sorted('id')
        uncollected = paid._liwan_uncollected_cheques()
        uncollected._liwan_serialize_collection()
        claimed = paid - uncollected.move_id._get_reconciled_invoices()
        if not claimed:
            return
        # The claim is bookkeeping, not a user edit: no dynamic line sync and no ``is_manually_modified``.
        claimed.with_context(skip_invoice_sync=True, skip_is_manually_modified=True).write(
            {'liwan_paid_announced_at': fields.Datetime.now()})
        claimed.flush_recordset(['liwan_paid_announced_at'])
        # The caller's defaults (a wizard's ``default_company_id``) are not values of an announcement.
        announcements = claimed.env['liwan.finance.paid.announcement'].with_context(clean_context(self.env.context))
        for announcement in announcements.create([move._liwan_paid_announcement_values() for move in claimed]):
            events = announcement.env['liwan.integration.event'].with_company(announcement.company_id)
            events._liwan_emit(EVENT_TYPE, dump_paid_invoice_data(announcement), announcement.commercial_partner_id)

    def _liwan_billed_lines(self):
        """The product lines with a quantity above zero, in document order."""
        return self.invoice_line_ids.filtered(
            lambda line: line.display_type == 'product' and line.quantity > 0,
        ).sorted(lambda line: (line.sequence, line.id))

    def _liwan_net_quantities(self):
        """``[(line, quantity)]``: the billed lines with what the posted credit notes of this invoice leave of them.

        A credit note counts from its posting, allocated to the invoice or not. Its lines are matched by product, or by
        label for a line without one, and consume the invoice lines of the same key in document order, in the unit of
        the invoice line. A line credited in full is left out, and a credit above what was invoiced is ignored, as is
        one in a unit that does not convert to the line's.
        """
        self.ensure_one()
        notes = self.reversal_move_ids.filtered(lambda move: move.move_type == 'out_refund' and move.state == 'posted')
        credited = defaultdict(list)
        for line in notes._liwan_billed_lines():
            credited[line._liwan_credit_key()].append({'unit': line.product_uom_id, 'left': line.quantity})
        digits = self.env['decimal.precision'].precision_get('Product Unit')
        net = []
        for line in self._liwan_billed_lines():
            quantity = line.quantity
            for credit in credited[line._liwan_credit_key()]:
                # A line without a unit counts in the unit of the other one.
                line_unit = line.product_uom_id or credit['unit']
                credit_unit = credit['unit'] or line_unit
                if line_unit and not credit_unit._has_common_reference(line_unit):
                    continue
                used = min(quantity, credit_unit._compute_quantity(credit['left'], line_unit, round=False))
                quantity -= used
                credit['left'] -= line_unit._compute_quantity(used, credit_unit, round=False)
            quantity = float_round(quantity, precision_digits=digits)
            if quantity > 0:
                net.append((line, quantity))
        return net

    def _liwan_paid_event_data(self):
        """What the invoice announces as it is now, with the keys of the event's ``data``: the invoice id, the customer's
        external reference (``res.partner.ref`` of the commercial party) and one entry per product line with a net quantity
        above zero. The announcement stores it, and the event and the pull are read from the announcement."""
        self.ensure_one()
        return {
            'invoice_id': self.id,
            'customer_external_ref': self.commercial_partner_id.ref or None,
            'lines': [
                {'product_code': line.product_id.default_code or None, 'quantity': quantity}
                for line, quantity in self._liwan_net_quantities()
            ],
        }

    def _liwan_paid_announcement_values(self):
        data = self._liwan_paid_event_data()
        return {
            'move_id': data['invoice_id'],
            'commercial_partner_id': self.commercial_partner_id.id,
            'customer_external_ref': data['customer_external_ref'],
            'line_ids': [Command.create({'position': position, **line}) for position, line in enumerate(data['lines'])],
        }


class AccountPayment(models.Model):
    _inherit = 'account.payment'

    def _liwan_customer_cheques(self):
        return self.filtered(lambda payment: payment.liwan_is_cheque and payment.payment_type == 'inbound')

    def _liwan_uncollected(self):
        """The customer cheques among these payments whose money the bank has not collected: any status but cleared."""
        return self._liwan_customer_cheques().filtered(lambda cheque: cheque._liwan_cheque_status() != 'cleared')

    def _liwan_serialize_collection(self):
        """Make the transactions that decide on the collection of these cheques conflict on their rows.

        Under REPEATABLE READ, two cheques of one invoice clearing at the same time (or the last card payment and a
        cheque clearing) each see the other as not collected, and neither would announce the invoice. The transaction
        that clears a cheque and the one that finds the invoice waiting for it both write its row, so one of them fails
        with a serialization error and its retry sees the other. The write carries no value: it moves ``write_date``.
        """
        if self:
            self.write({})
            self.flush_recordset(['write_date'])


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    def _liwan_credit_key(self):
        """What makes a credit note line the credit of an invoice line: the product, or the label without one."""
        self.ensure_one()
        return self.product_id.id or self.name or ''

    def _reconcile_post_hook(self, data):
        """A cheque clears when the bank matches its own transit line or the entry of its deposit: announce the invoices
        it settles. Odoo reported them as paid when the cheque was recorded and does not report them again.

        The deposit's own validation and the bounce are skipped: they reconcile the cheque's transit line before they
        record what they did, so the cheque looks cleared in the middle of them.

        Elevated on purpose (documented in tools/arch_documented_sudo.json): a cheque may settle an invoice of another
        branch, which whoever matches the bank line cannot read.
        """
        super()._reconcile_post_hook(data)
        if self.env.context.get('liwan_cheque_origin'):
            return
        moves = self.sudo().move_id
        payments = (moves | moves.liwan_check_deposit_id.check_payment_ids.move_id).origin_payment_id
        collected = payments._liwan_customer_cheques().filtered(lambda cheque: cheque._liwan_cheque_status() == 'cleared')
        collected._liwan_serialize_collection()
        collected.move_id._get_reconciled_invoices()._liwan_announce_paid()
