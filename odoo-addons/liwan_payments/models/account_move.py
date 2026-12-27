# Part of Odoo. See LICENSE file for full copyright and licensing details.
from collections import Counter, defaultdict
from math import copysign
from typing import NamedTuple

from odoo import Command, api, models
from odoo.tools import float_round
from odoo.tools.osutil import clean_filename

PAY_PATH = '/pay/invoice/%s'
PAID_STATES = ('paid', 'in_payment')
# The Saudi localization (stock l10n_sa) asks every customer credit note for its ZATCA reason; an online
# order is credited only once it is cancelled.
SA_REASON_FIELD = 'l10n_sa_reason'
SA_CANCELLATION_REASON = 'BR-KSA-17-reason-1'
# More decimals than any unit price needs for its line to make a given amount.
MAX_PRICE_DIGITS = 15


class MailOutcome(NamedTuple):
    """What ``account.move._liwan_mail_to_customer`` did with one document; compare ``code``."""
    code: str
    # Why the code is ``unavailable``; None with every other code.
    reason: str | None = None


class BookedLine(NamedTuple):
    """One product line of a document as stock books it: its base line of the tax engine, its quantity, and its ``amounts`` in the
    currency of the document: without taxes under ``None``, and each tax under its id."""
    base_line: dict
    quantity: float
    amounts: dict

    @property
    def total(self):
        return sum(self.amounts.values())


def apportion(amount, weights, rounding):
    """``amount`` shared by ``weights``, each part rounded by ``rounding`` and all of them together exactly ``amount``."""
    total, reached, given, parts = sum(weights), 0.0, 0.0, []
    for weight in weights:
        reached += weight
        up_to = rounding(amount * reached / total) if total else 0.0
        parts.append(rounding(up_to - given))
        given = up_to
    return parts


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
        """A draft credit note of this posted customer invoice for exactly ``amount`` of what ``credited`` left open on it.

        The note that credits all that is left takes what is left of every line: its quantity, its amount and its taxes. Any other
        shares ``amount`` among the lines (``_liwan_credit_shares``), but leaves a deposit the invoice deducts to the last note: the
        electronic document of a note states the whole deposit or none of it.

        The amounts are fixed on the lines as stock fixes those of a deposit invoice (``extra_tax_data``). A price cannot do it: with
        a tax of 15% about one total in eight is the sum of no price of two decimals and its tax.
        """
        self.ensure_one()
        credit_note = self._reverse_moves([self._liwan_reversal_values()])
        if not credited and self.currency_id.compare_amounts(amount, self.amount_total) == 0:
            return credit_note
        left = self._liwan_left_to_credit(credited)
        last = self.currency_id.compare_amounts(amount, sum(booked.total for booked in left)) == 0
        shares = [booked.amounts for booked in left] if last else self._liwan_credit_shares(amount, left)
        updates = []
        lines = credit_note.invoice_line_ids.filtered(lambda line: line.display_type == 'product').sorted('id')
        for line, booked, share in zip(lines, left, shares, strict=True):
            if any(share.values()):
                updates.append(Command.update(line.id, self._liwan_credited_line_values(booked, share, len(left))))
            elif last and booked.quantity:
                updates.append(Command.update(line.id, {'quantity': booked.quantity}))
            else:
                updates.append(Command.delete(line.id))
        credit_note.write({'invoice_line_ids': updates})
        return credit_note

    def _liwan_booked_lines(self):
        """The product lines of this document as ``BookedLine``, in the order they were made."""
        self.ensure_one()
        base_lines, _tax_lines = self._get_rounded_base_and_tax_lines()
        booked = []
        for base_line in base_lines:
            if base_line['record'].display_type != 'product':
                continue
            details = base_line['tax_details']
            amounts = {None: details['total_excluded_currency'] + details['delta_total_excluded_currency']}
            amounts.update((data['tax'].id, data['tax_amount_currency']) for data in details['taxes_data'] if not data['is_reverse_charge'])
            booked.append(BookedLine(base_line, base_line['quantity'], amounts))
        return sorted(booked, key=lambda line: line.base_line['record'].id)

    def _liwan_left_to_credit(self, credited):
        """The lines of this invoice (``BookedLine``) less what the credit notes ``credited`` give back of each, never below zero.

        A line of a note is the one of the invoice with its product, order line, text and taxes. What a note gives back otherwise is
        taken off no line, so the lines may add up to more than what is left of the invoice."""
        def numbered(document):
            seen = Counter()
            for booked in document._liwan_booked_lines():
                line = booked.base_line['record']
                key = (line.product_id, line.sale_line_ids, line.name, line.tax_ids)
                seen[key] += 1
                yield (key, seen[key]), booked

        given_back = defaultdict(list)
        for note in credited.filtered(lambda note: note.currency_id == self.currency_id):
            for key, booked in numbered(note):
                given_back[key].append(booked)

        digits = self.env['decimal.precision'].precision_get('Product Unit')

        def left_of(amount, parts):
            left = self.currency_id.round(amount - sum(parts))
            return left if left * amount > 0 else 0.0
        return [
            booked._replace(
                quantity=float_round(booked.quantity - sum(note.quantity for note in given_back[key]), precision_digits=digits),
                amounts={
                    part: left_of(amount, [note.amounts.get(part, 0.0) for note in given_back[key]])
                    for part, amount in booked.amounts.items()
                },
            )
            for key, booked in numbered(self)
        ]

    def _liwan_credit_shares(self, amount, left):
        """``amount`` shared among the lines ``left`` by what is left of each: the ``amounts`` of every line, exactly ``amount`` in all.

        The lines of the same taxes share together: each of their taxes is rounded once, from its share of the total, as stock
        rounds a tax that is included in the price, and what is left of the total is the amount without taxes. A deducted
        deposit gets nothing."""
        rounding = self.currency_id.round
        shares = [dict.fromkeys(booked.amounts, 0.0) for booked in left]
        groups = defaultdict(list)
        for number, booked in enumerate(left):
            if self._is_downpayment() or not booked.base_line['record'].is_downpayment:
                groups[tuple(booked.amounts)].append(number)
        totals = [sum(left[number].total for number in numbers) for numbers in groups.values()]
        for (parts, numbers), total, share in zip(groups.items(), totals, apportion(amount, totals, rounding), strict=True):
            if not share:
                continue
            _untaxed, *taxes = parts
            shared = {tax: rounding(sum(left[number].amounts[tax] for number in numbers) * share / total) for tax in taxes}
            shared[None] = rounding(share - sum(shared.values()))
            for part, value in shared.items():
                for number, given in zip(numbers, apportion(value, [left[number].amounts[part] for number in numbers], rounding), strict=True):
                    shares[number][part] = given
        return shares

    def _liwan_credited_line_values(self, booked, share, line_count):
        """The values of the credit note line that gives back ``share`` of ``booked``: as much of its quantity (stock books the cost of the
        goods by it), the unit price that makes the amount without taxes, and the amounts themselves.

        The price has the fewest decimals that do. A line without a tax has no other amount than its price makes, so the
        ``line_count`` lines of the note may not miss by a cent together either."""
        base_line, untaxed = booked.base_line, share[None]
        digits = self.env['decimal.precision'].precision_get('Product Unit')
        quantity = float_round(booked.quantity * sum(share.values()) / booked.total, precision_digits=digits)
        if quantity * base_line['quantity'] <= 0:
            quantity = copysign(10 ** -digits, base_line['quantity'])
        engine = base_line['tax_ids']._get_tax_details(
            untaxed / quantity, quantity, precision_rounding=self.currency_id.rounding, rounding_method='round_globally',
            product=base_line['product_id'], product_uom=base_line['product_uom_id'], special_mode='total_excluded',
        )
        priced = untaxed + sum(data['tax_amount'] for data in engine['taxes_data'] if data['tax'].price_include)
        units = quantity * (1 - base_line['discount'] / 100)
        price = priced / units if units else base_line['price_unit']
        for price_digits in range(self.env['decimal.precision'].precision_get('Product Price'), MAX_PRICE_DIGITS):
            rounded = float_round(price, precision_digits=price_digits)
            if abs(rounded * units - price * units) < self.currency_id.rounding / 2 / (line_count + 1):
                price = rounded
                break
        taxes_data = [data for data in base_line['tax_details']['taxes_data'] if not data['is_reverse_charge']]
        fixed = {
            str(data['tax'].id): {
                'tax_amount_currency': share[data['tax'].id],
                'base_amount_currency': untaxed + sum(share[other['tax'].id] for other in taxes_data if data['tax'] in other['taxes']),
            }
            for data in taxes_data
        }
        return {
            'quantity': quantity,
            'price_unit': price,
            'extra_tax_data': self.env['account.tax']._export_base_line_extra_tax_data({
                **base_line, 'quantity': quantity, 'price_unit': price,
                'manual_total_excluded_currency': untaxed, 'manual_total_excluded': None, 'manual_tax_amounts': fixed,
            }),
        }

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
