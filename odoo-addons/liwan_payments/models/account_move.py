# Part of Odoo. See LICENSE file for full copyright and licensing details.
from collections import defaultdict
from math import copysign
from typing import NamedTuple

from odoo import Command, api, fields, models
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


def overlap(amounts, others):
    """What two amounts of each part have in common: the smaller one, and nothing where their signs differ."""
    return {part: min(amount, others[part], key=abs) if amount * others[part] > 0 else 0.0 for part, amount in amounts.items()}


class AccountMove(models.Model):
    _inherit = 'account.move'

    def _liwan_settled_money(self):
        """The payments and bank lines settled against this document. A linked payment with no journal entry counts while
        in process or paid: a bounced cheque keeps its link and state, and contributes no money."""
        self.ensure_one()
        linked = self.matched_payment_ids.filtered(lambda payment: not payment.move_id and payment.state in ('in_process', 'paid'))
        payments = self._get_reconciled_payments() | linked
        return payments, self._get_reconciled_statement_lines()

    def _liwan_has_outbound_money(self):
        """Whether a real outbound payment or a debit from the bank statement settled any of this document."""
        payments, statements = self._liwan_settled_money()
        return bool(payments.filtered(lambda payment: payment.payment_type == 'outbound')) or any(line.amount < 0 for line in statements)

    def _liwan_outbound_settled_amount(self):
        """Money actually returned against this credit note, in its currency; accounting-only matches contribute zero."""
        self.ensure_one()
        parts = self.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable').matched_debit_ids
        returned = parts.filtered(lambda part: part.debit_move_id.payment_id.payment_type == 'outbound'
                                  or part.debit_move_id.move_id.statement_line_id.amount < 0)
        linked = self.matched_payment_ids.filtered(
            lambda payment: not payment.move_id and payment.state in ('in_process', 'paid') and payment.payment_type == 'outbound'
            and payment.invoice_ids == self and payment.company_id == self.company_id and payment.currency_id == self.currency_id,
        )
        # A shared no-entry voucher carries no per-note allocation; neither its links nor currency conversion prove a share.
        unallocated = max(0.0, self._liwan_amount_paid() - sum(parts.mapped('credit_amount_currency')))
        return sum(returned.mapped('credit_amount_currency')) + min(sum(linked.mapped('amount')), unallocated)

    # Set by the payment flow alone. No refund is linked to such a note, and nothing else tells it from a note staff wrote.
    liwan_credits_unpaid = fields.Boolean('Credits What Nobody Paid', readonly=True, copy=False)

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
        change, never to the employee responsible for the customer. When the acting user is not internal, the invoice takes
        its creator if that is an internal user, otherwise nobody. Stock puts that employee first, and its personal rule
        for the salesman group (which ``sales.read`` implies) would then open Finance's invoices to them."""
        unsold = self.filtered(
            lambda move: move.partner_id and not move.invoice_user_id and move.is_sale_document(include_receipts=True),
        )
        super()._compute_invoice_default_sale_person()
        for move in unsold:
            maker = self.env.user if self.env.user._is_internal() else move.create_uid
            move.invoice_user_id = maker.filtered(lambda user: user._is_internal())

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

        The lines share it by what is left of each (``_liwan_credit_shares``), so the note that credits the rest of the invoice takes
        what is left of every line: its quantity, its amount and its taxes. A deposit the invoice deducts is left to that last note:
        the electronic document of a note states the whole deposit or none of it.

        The amounts are fixed on the lines as stock fixes those of a deposit invoice (``extra_tax_data``). A price cannot do it: with
        a tax of 15% about one total in eight is the sum of no price of two decimals and its tax.
        """
        self.ensure_one()
        credit_note = self._reverse_moves([self._liwan_reversal_values()])
        if not credited and self.currency_id.compare_amounts(amount, self.amount_total) == 0:
            return credit_note
        left = self._liwan_left_to_credit(credited)
        given_back = sum(self.env['sale.order']._liwan_converted(note, note.amount_total, self.currency_id) for note in credited)
        last = self.currency_id.compare_amounts(amount, self.amount_total - given_back) == 0
        shares = self._liwan_credit_shares(amount, left, last)
        updates = []
        lines = credit_note.invoice_line_ids.filtered(lambda line: line.display_type == 'product').sorted('id')
        for line, booked, share in zip(lines, left, shares, strict=True):
            if any(share.values()):
                updates.append(Command.update(line.id, self._liwan_credited_line_values(booked, share, len(left))))
            elif last and booked.quantity and not booked.base_line['record'].price_total:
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

        A line of a note gives back the lines of the same taxes, the nearest first: the same product and text, then the same order line.
        One that staff wrote in Finance names no order line, and its text may be new. A deducted deposit is given back by a deduction alone.
        What no line can take, as a negative line that lowers a note, is put back on the lines the note took off."""
        whole = self._liwan_booked_lines()
        left, over = list(whole), []
        for note in credited.filtered(lambda note: note.currency_id == self.currency_id):
            over = [booked for booked in over if any(booked.amounts.values())]
            over += sorted(note._liwan_booked_lines(), key=lambda booked: (booked.base_line['record'].name or '', booked.total, booked.quantity))
            nearest = self._liwan_nearest_lines(whole, over)
            for number, other in nearest:
                left[number], over[other] = self._liwan_take_off(left[number], whole[number], over[other])
            net = defaultdict(lambda: defaultdict(float))
            for booked in over:
                total = net[self._liwan_kind(booked)]
                for part, amount in booked.amounts.items():
                    total[part] = self.currency_id.round(total[part] + amount)
            for number, other in nearest:
                left[number], over[other] = self._liwan_put_back(left[number], whole[number], over[other], net[self._liwan_kind(whole[number])])
        return left

    def _liwan_nearest_lines(self, lines, others):
        """The pairs ``(number, other)`` of the ``lines`` of this invoice and the ``others`` of its notes of the same kind, the nearest first."""
        def distance(number, other):
            own, line = lines[number].base_line['record'], others[other].base_line['record']
            return (own.product_id, own.name) != (line.product_id, line.name), own.sale_line_ids != line.sale_line_ids

        return sorted(
            (
                (number, other) for number, own in enumerate(lines) for other, booked in enumerate(others)
                if self._liwan_kind(own) == self._liwan_kind(booked)
            ),
            key=lambda pair: distance(*pair),
        )

    def _liwan_kind(self, booked):
        """What a line of this invoice and one of its notes must share to stand for each other."""
        line = booked.base_line['record']
        return line.tax_ids, self._liwan_deducts(line)

    def _liwan_deducts(self, line):
        """Whether ``line``, of this invoice or of a note of it, stands for a deposit this invoice deducts."""
        return line.is_downpayment and not self._is_downpayment()

    def _liwan_take_off(self, booked, whole, given_back):
        """``booked``, what is left of the line ``whole`` of the invoice, less ``given_back``, and what of ``given_back`` is over it: each a
        ``BookedLine`` of the same taxes.

        The quantity goes with the amount where that of ``given_back`` would leave none for the amount that is left: staff lower a price by
        a note of the whole quantity."""
        rounding = self.currency_id.round
        taken = overlap(booked.amounts, given_back.amounts)
        # A line worth nothing gives back the quantity of another one worth nothing.
        share = sum(taken.values()) / given_back.total if given_back.total else float(not booked.total)
        digits = self.env['decimal.precision'].precision_get('Product Unit')
        left = {part: rounding(amount - taken[part]) for part, amount in booked.amounts.items()}
        quantity = float_round(booked.quantity - given_back.quantity * share, precision_digits=digits)
        if any(left.values()) and quantity * booked.quantity <= 0:
            quantity = self._liwan_quantity_of(whole, left)
        return (
            booked._replace(quantity=quantity, amounts=left),
            given_back._replace(
                quantity=given_back.quantity * (1 - share),
                amounts={part: rounding(amount - taken[part]) for part, amount in given_back.amounts.items()},
            ),
        )

    def _liwan_put_back(self, booked, whole, given_back, net):
        """``booked`` with what ``given_back``, of the opposite sign, puts back on it, and what of ``given_back`` is over that.

        Never more than was taken off the line ``whole`` of the invoice, nor than ``net``, all that is over: that sum is lowered by it."""
        rounding = self.currency_id.round
        taken_off = {part: rounding(amount - whole.amounts[part]) for part, amount in booked.amounts.items()}
        put_back = overlap(overlap(taken_off, given_back.amounts), net)
        if not any(put_back.values()):
            return booked, given_back
        for part, amount in put_back.items():
            net[part] = rounding(net[part] - amount)
        amounts = {part: rounding(amount - put_back[part]) for part, amount in booked.amounts.items()}
        return (
            booked._replace(quantity=self._liwan_quantity_of(whole, amounts), amounts=amounts),
            given_back._replace(amounts={part: rounding(amount - put_back[part]) for part, amount in given_back.amounts.items()}),
        )

    def _liwan_quantity_of(self, whole, amounts):
        """The quantity of the line ``whole`` that makes ``amounts`` at its own price."""
        digits = self.env['decimal.precision'].precision_get('Product Unit')
        return float_round(whole.quantity * sum(amounts.values()) / whole.total, precision_digits=digits)

    def _liwan_credit_shares(self, amount, left, last):
        """``amount`` shared among the lines ``left`` by what is left of each: the ``amounts`` of every line, exactly ``amount`` in all.

        The lines of the same taxes share together: each of their taxes is rounded once, from its share of the total, as stock
        rounds a tax that is included in the price, and what is left of the total is the amount without taxes. A deposit the invoice
        deducts is left to the ``last`` note, which gives the deduction back whole."""
        rounding = self.currency_id.round
        shares = [dict.fromkeys(booked.amounts, 0.0) for booked in left]
        groups = defaultdict(list)
        for number, booked in enumerate(left):
            if not self._liwan_deducts(booked.base_line['record']):
                groups[tuple(booked.amounts)].append(number)
            elif last:
                shares[number] = booked.amounts
                amount -= booked.total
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
        goods by it), its unit price (``_liwan_credited_price``), and the amounts themselves."""
        base_line, untaxed = booked.base_line, share[None]
        digits = self.env['decimal.precision'].precision_get('Product Unit')
        quantity = float_round(booked.quantity * sum(share.values()) / booked.total, precision_digits=digits)
        if quantity * base_line['quantity'] <= 0:
            quantity = copysign(10 ** -digits, base_line['quantity'])
        taxes_data = [data for data in base_line['tax_details']['taxes_data'] if not data['is_reverse_charge']]
        included = sum(share[data['tax'].id] for data in taxes_data if data['tax'].price_include)
        price = self._liwan_credited_price(base_line, quantity, untaxed, included, line_count)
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

    def _liwan_credited_price(self, base_line, quantity, untaxed, included, line_count):
        """The unit price of the credit note line that gives ``quantity`` of ``base_line`` back for ``untaxed`` and the taxes its price
        ``included``.

        The electronic document takes the amount without taxes from the price again, and states a difference to ``untaxed`` as a discount
        or a charge. Where a cent of the rounded taxes would make one, the price is made from ``untaxed`` alone and may miss the line.

        The price has the fewest decimals that do. A line without a tax has no other amount than its price makes, so the
        ``line_count`` lines of the note may not miss by a cent together either."""
        units = quantity * (1 - base_line['discount'] / 100)
        if not units:
            return base_line['price_unit']

        def computed(**values):
            line = {**base_line, 'quantity': quantity, **values}
            self.env['account.tax']._add_tax_details_in_base_line(line, self.company_id)
            return line['tax_details']

        def price_of(amount):
            for price_digits in range(self.env['decimal.precision'].precision_get('Product Price'), MAX_PRICE_DIGITS):
                rounded = float_round(amount / units, precision_digits=price_digits)
                if abs(rounded * units - amount) < self.currency_id.rounding / 2 / (line_count + 1):
                    return rounded
            return amount / units

        price = price_of(untaxed + included)
        if self.currency_id.compare_amounts(computed(price_unit=price)['raw_total_excluded_currency'], untaxed) == 0:
            return price
        taxes_data = computed(price_unit=untaxed / quantity, discount=0.0, special_mode='total_excluded')['taxes_data']
        return price_of(untaxed + sum(data['raw_tax_amount_currency'] for data in taxes_data if data['tax'].price_include))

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
