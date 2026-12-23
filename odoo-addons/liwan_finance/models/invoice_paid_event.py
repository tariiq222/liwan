# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models

EVENT_TYPE = 'finance.invoice.paid'


def plain_number(value):
    """``value`` as a JSON number: an integer when it is whole, else the float itself."""
    number = float(value)
    return int(number) if number.is_integer() else number


class AccountMove(models.Model):
    """The ``finance.invoice.paid`` event: Finance announces every customer invoice that becomes paid, once.

    The announcement is a fact stored on the invoice (``liwan_paid_announced_at``): it is decided the first time Odoo
    reports the invoice as paid, and is never decided again. It is set also when nobody listens or the feature is off,
    so an endpoint created later never receives the history. A copy, a duplicate or a reversal does not inherit it.

    An invoice that is unreconciled after the announcement keeps it: the event is not retracted and a second payment
    emits nothing. A refund is its own later fact, announced by its own event.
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

    def _liwan_announce_paid(self):
        """Claim the paid invoices of ``self`` and emit one event for each, in id order, in this transaction.

        The claim is a plain write flushed before anything is emitted. Odoo runs under REPEATABLE READ, so a
        concurrent transaction that claimed the same invoice makes this write fail with a serialization error, and a
        rollback undoes both the claim and the event. A request is retried and then finds the claim; a cron (autopost
        posting a zero-total invoice) rolls back and the next run does it, so nothing is lost or doubled. Each event belongs to the invoice's own company, not to the company of the user.

        Elevated on purpose (one documented case in tools/arch_documented_sudo.json): stock's ``account.move.write``
        reads the journal, and the event reads the products and the customer. A branch invoice may use those of its
        parent company, which a payer scoped to the branch cannot read; the announcement must neither refuse the
        payment nor depend on who paid.
        """
        claimed = self.sudo().filtered(lambda move: move._liwan_paid_announceable()).sorted('id')
        if not claimed:
            return
        # The claim is bookkeeping, not a user edit: no dynamic line sync and no ``is_manually_modified``.
        claimed.with_context(skip_invoice_sync=True, skip_is_manually_modified=True).write(
            {'liwan_paid_announced_at': fields.Datetime.now()})
        claimed.flush_recordset(['liwan_paid_announced_at'])
        for move in claimed:
            events = self.env['liwan.integration.event'].with_company(move.company_id)
            events._liwan_emit(EVENT_TYPE, move._liwan_paid_event_data())

    def _liwan_paid_event_data(self):
        """The ``data`` of the event, exactly the contract: the invoice id, the customer's external reference
        (``res.partner.ref`` of the commercial party) and one entry per product line with a quantity above zero."""
        self.ensure_one()
        lines = self.invoice_line_ids.filtered(
            lambda line: line.display_type == 'product' and line.quantity > 0,
        ).sorted(lambda line: (line.sequence, line.id))
        return {
            'invoice_id': self.id,
            'customer_external_ref': self.commercial_partner_id.ref or None,
            'lines': [
                {'product_code': line.product_id.default_code or None, 'quantity': plain_number(line.quantity)}
                for line in lines
            ],
        }
