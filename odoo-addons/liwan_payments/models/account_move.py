# Part of Odoo. See LICENSE file for full copyright and licensing details.
from typing import NamedTuple

from odoo import Command, api, models
from odoo.tools import float_is_zero, float_round
from odoo.tools.osutil import clean_filename

PAY_PATH = '/pay/invoice/%s'
PAID_STATES = ('paid', 'in_payment')
# The Saudi localization (stock l10n_sa) asks every customer credit note for its ZATCA reason; an online
# order is credited only once it is cancelled.
SA_REASON_FIELD = 'l10n_sa_reason'
SA_CANCELLATION_REASON = 'BR-KSA-17-reason-1'
# The unit-price step a partial credit note is probed with to measure how its total follows one line's price.
PRICE_PROBE = 100.0


class MailOutcome(NamedTuple):
    """What ``account.move._liwan_mail_to_customer`` did with one document; compare ``code``."""
    code: str
    # Why the code is ``unavailable``; None with every other code.
    reason: str | None = None


class AccountMove(models.Model):
    _inherit = 'account.move'

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([self._liwan_note_values(vals) for vals in vals_list])

    @api.model
    def _liwan_note_values(self, vals):
        """``vals`` of a new entry; a note of a sale document whose contact left the customer is addressed to the customer.

        A local workaround over stock Odoo (docs/odoo-update-assessment.md, section 9): stock copies the contact on a credit
        or debit note and books the note on the contact's present customer. Remove it when
        ``test_canary_stock_still_books_a_note_on_the_present_customer`` fails.
        """
        origin = self.browse(vals.get('reversed_entry_id') or vals.get('debit_origin_id'))
        if not origin.is_sale_document(include_receipts=True) or vals.get('partner_id') != origin.partner_id.id:
            return vals
        customer = origin._liwan_customer()
        if not customer or origin.partner_id.commercial_partner_id == customer:
            return vals
        return {**vals, 'partner_id': customer.id}

    def _compute_invoice_default_sale_person(self):
        """When it is made, an invoice from an order carries the order's salesperson, or none; any other takes the user who
        made it. A later change of the customer by Finance gives an invoice with no salesperson to the user who makes the
        change, never to the employee responsible for the customer. Stock puts that employee first, and its personal rule
        for the salesman group (which ``sales.read`` implies) would then open Finance's invoices to them."""
        unsold = self.filtered(
            lambda move: move.partner_id and not move.invoice_user_id and move.is_sale_document(include_receipts=True),
        )
        super()._compute_invoice_default_sale_person()
        for move in unsold:
            move.invoice_user_id = self.env.user if self.env.user._is_internal() else move.create_uid

    def _liwan_customer(self):
        """The one customer the receivable items of these entries are booked on, or an empty partner."""
        items = self.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')
        customers = items.partner_id.commercial_partner_id
        return customers if len(customers) == 1 else customers.browse()

    def _compute_access_url(self):
        # Customers never open Odoo: the stock /my/invoices page is closed by the LiwanOS guard, so
        # every portal link of a customer invoice (emails, share links) opens the LiwanOS pay page.
        super()._compute_access_url()
        for move in self.filtered(lambda move: move.move_type == 'out_invoice'):
            move.access_url = PAY_PATH % move.id

    # A payable document of liwan.payments.payer, like an online sale.order.

    def _liwan_is_pay_document(self):
        """Whether a pay link may name this entry: a customer invoice once posted."""
        self.ensure_one()
        return self.move_type == 'out_invoice' and self.state != 'draft'

    def _liwan_payment_recordable(self):
        """A posted invoice always records its payment (stock reconciles it)."""
        return True

    def _liwan_pay_state(self):
        """``paid``, ``payable`` or ``not_payable``, before any payment on its way is considered."""
        self.ensure_one()
        if self.payment_state in PAID_STATES:
            return 'paid'
        return 'payable' if self._has_to_be_paid() else 'not_payable'

    def _liwan_pay_amount(self):
        """What the payer pays now: the whole residual."""
        self.ensure_one()
        return self.amount_residual

    def _liwan_amount_paid(self):
        """What has been settled on this posted invoice so far (0 on an unposted or cancelled invoice)."""
        self.ensure_one()
        if self.state != 'posted':
            return 0.0
        settled = max(self.currency_id.round(self.amount_total - self.amount_residual), 0.0)
        if self.payment_state in PAID_STATES and self.currency_id.is_zero(settled) and not self.currency_id.is_zero(self.amount_total):
            return max(self.currency_id.round(self.amount_total), 0.0)
        return settled

    def _liwan_pay_link(self):
        """The ``payment.transaction`` values that link a payment to this invoice."""
        return {'invoice_ids': [Command.set(self.ids)]}

    def _liwan_reversal(self, amount, credited):
        """A draft credit note of this posted customer invoice for ``amount`` of what ``credited`` left open on it.

        It reverses the invoice in full when ``amount`` is all of it and nothing was credited before. Else
        each line credits its share by quantity, so percent and fixed taxes scale alike (a share too small
        for the quantity precision scales the line's price instead), and the largest line's price is fitted
        to meet ``amount``. Prices round to the price precision, so a cent may remain: the order then says
        so in its chatter.
        """
        self.ensure_one()
        credit_note = self._reverse_moves([self._liwan_reversal_values()])
        if not credited and self.currency_id.compare_amounts(amount, self.amount_total) == 0:
            return credit_note
        lines = credit_note.invoice_line_ids.filtered(lambda line: line.display_type == 'product' and line.price_unit)
        ratio = amount / self.amount_total
        digits = self.env['decimal.precision'].precision_get('Product Unit')
        updates = []
        for line in lines:
            quantity = float_round(line.quantity * ratio, precision_digits=digits)
            share = {'price_unit': line.price_unit * ratio} if float_is_zero(quantity, precision_digits=digits) else {'quantity': quantity}
            updates.append(Command.update(line.id, share))
        credit_note.write({'invoice_line_ids': updates})
        largest = max(lines, key=lambda line: abs(line.price_total), default=None)
        if largest:
            credit_note._liwan_fit_total(largest, amount)
        return credit_note

    def _liwan_fit_total(self, line, amount):
        """Move ``line``'s unit price so this draft credit note totals ``amount``.

        The total is affine in one line's unit price whatever its taxes (percent, fixed or included in the
        price), so one probe gives the slope and the price that meets ``amount``.
        """
        self.ensure_one()
        start_price, start_total = line.price_unit, self.amount_total
        if self.currency_id.is_zero(amount - start_total):
            return
        self._liwan_set_unit_price(line, start_price + PRICE_PROBE)
        slope = (self.amount_total - start_total) / PRICE_PROBE
        self._liwan_set_unit_price(line, start_price + (amount - start_total) / slope if slope else start_price)

    def _liwan_set_unit_price(self, line, price):
        self.write({'invoice_line_ids': [Command.update(line.id, {'price_unit': price})]})

    def _liwan_reversal_values(self):
        """The values of this invoice's credit note: its reference and, under the Saudi localization, its ZATCA reason."""
        values = {'ref': self.env._('Refund of %s', self.name)}
        if SA_REASON_FIELD in self._fields:
            values[SA_REASON_FIELD] = SA_CANCELLATION_REASON
        return values

    # The document mailed to its customer. This addon knows no mail service: liwan_payments_notify fills these hooks.

    def _liwan_mail_to_customer(self, resend=False):
        """Mail each of these documents to its customer and return ``{id: MailOutcome}``, one for every document.

        ``MailOutcome(code, reason)``, where ``reason`` is set with ``unavailable`` only:

        - ``queued``: one mail was queued and ``is_move_sent`` set with it.
        - ``already_sent``: it was sent before, and ``resend`` was not asked. A mail that failed for good counts as sent.
        - ``not_ready``: not a posted customer invoice or credit note, or ``_is_ready_to_be_sent`` holds it back: its
          electronic document still waits, or belongs to another ZATCA environment.
        - ``waiting``: a resend was asked while its mail has not left yet.
        - ``no_address``: neither its contact nor its customer has a deliverable address.
        - ``unavailable``: nothing can be mailed now, because of ``no_sender``, ``mail_domain_unverified``, ``mail_paused``
          or ``tenant_inactive`` (a demo included).
        - ``busy``: another transaction holds it, or this call reached its limit before it. Ask again.
        - ``too_large``: a credit note over the mail size limit. An invoice goes with its pay link instead.
        - ``failed``: its PDF or its mail could not be made; nothing of it was kept.

        Only ``queued`` changes anything. ``resend`` mails a sent or failed document once more. It renders PDFs, so no
        payment request calls it. Caller gate: nothing here checks the caller's right to the documents or the feature.
        """
        return dict.fromkeys(self.ids, MailOutcome('unavailable', 'no_sender'))

    def _liwan_mail_online_documents(self):
        """``_liwan_mail_to_customer`` for the documents of online orders that are mailed by themselves, whose staff are also told
        of a document that cannot reach its customer without them."""
        return self._liwan_mail_to_customer()

    def _liwan_mail_delivery(self):
        """How the mail of each of these documents stands: ``{id: {'status', 'at', 'to', 'with_document'}}``.

        ``status`` is ``not_sent``, ``waiting``, ``sent`` or ``failed``. ``at`` (naive UTC) is when the mail left or was
        last tried, or while it waits the time planned for it (None while a failed or held mail waits for a retry). ``to`` is
        its address and ``with_document`` whether the PDF is attached (False: sent as a link). The last three are None when
        no mail is on record, as for a document sent longer ago than mail is kept. Caller gate as above.
        """
        return {
            move.id: {'status': 'sent' if move.is_move_sent else 'not_sent', 'at': None, 'to': None, 'with_document': None}
            for move in self
        }

    def _liwan_redirect_customer_mail(self):
        """These documents are addressed to another partner now, or the email of their partner changed: a mail that has not
        left must not reach the old address."""

    def _liwan_pdf_filename(self, report):
        """The file name of this document's PDF made with ``report``: stock's, which ZATCA defines for a Saudi document from
        the seller's VAT number. Without that number, the display name: the names of l10n_sa_edi would start with ``False``."""
        self.ensure_one()
        if self.company_id.vat:
            return self._get_invoice_report_filename(report=report)
        return f'{clean_filename(self._get_move_display_name(), "_")}.pdf'
