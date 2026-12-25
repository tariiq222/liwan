# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What a confirmed staff order bills, and what the money that reached it settles.

Three facts, kept apart and never standing for one another:
- the invoiceable quantities (stock's ``invoice_status``): a final invoice may be made while a sold quantity is left,
  whatever the order was already paid;
- the monetary room for a new down payment (``_liwan_invoice_figures()['to_invoice']``): the order total less what its
  posted and drafted invoices took;
- the open receivables (the residual of the posted customer invoices): the money that arrived settles them first.

A draft reserves its amount and its quantity until it is posted or cancelled; a cancelled one gives both back, and a
credit note does not open the order again. One plan serves the manual invoice route and a gateway settlement, which
share the order lock, the eligibility rules and stock's own invoice creation. No plan here reads ``invoice_origin``.
"""
from odoo import Command, api, fields, models
from odoo.exceptions import LockError

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

CONFIRMED = 'sale'
# The invoice the whole order (less the down payments stock deducts), a down payment taking a share of the order total
# or an amount of it, taxes included: the methods of the route's body.
FINAL = 'order'
PERCENT = 'percent'
# The live states of a document: a draft reserves what it carries until it is posted or cancelled.
LIVE_STATES = ('draft', 'posted')
# Every state of a document: a deduction names its deposit invoice whatever became of that invoice.
ANY_STATE = (*LIVE_STATES, 'cancel')


def refuse(code, message, field=None, status=422, details=None):
    """Refuse an order or its invoice, with LiwanOS's error shape: the plan's one refusal."""
    raise LiwanAccessRule(code, message, field=field, status=status, details=details)


def _liwan_label(move):
    """How a refusal names ``move``: its number when it has one, else its id (a draft invoice has no number yet)."""
    return move.name if move.name and move.name != '/' else f'#{move.id}'


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    def _liwan_invoice_moves(self):
        """The customer invoices of this order and the credit notes that reverse or settle them, newest first.

        Stock links an invoice through its lines (``invoice_ids``, refunds made from the order included); a credit note
        made from an invoice is found by the invoice it reverses.
        """
        self.ensure_one()
        linked = self.invoice_ids
        reversals = self.env['account.move'].search([
            ('move_type', '=', 'out_refund'), ('reversed_entry_id', 'in', linked.filtered(lambda move: move.move_type == 'out_invoice').ids),
        ])
        return (linked | reversals).sorted('id', reverse=True)

    def _liwan_in_order_currency(self, move, amount):
        """``amount`` of ``move`` in the currency of the order (an invoice may have been re-priced in another one)."""
        return move.currency_id._convert(
            amount, self.currency_id, self.company_id, move.invoice_date or fields.Date.context_today(self), round=False,
        )

    def _liwan_invoice_figures(self, moves=None):
        """What this order invoiced, credited and holds in draft invoices, what is still to invoice and what was paid.

        Counted in the order's currency from the customer invoices and credit notes found by ``_liwan_invoice_moves``:
        - ``invoiced``: posted invoices; ``credited``: posted credit notes;
        - ``drafted``: draft invoices, which claim an amount until they are posted or cancelled (cancelling one gives it back);
        - ``to_invoice``: the total of a confirmed order less the invoiced and the drafted, never below zero: the room a
          new down payment may take. A credit note does not open it again, as in stock: finance drafts a new invoice if
          the credited work is billed again. Zero for an order that is billed elsewhere;
        - ``paid``: what payments settled on the posted invoices, less what the posted credit notes gave back, never below
          zero. Money a customer paid at the gateway before an invoice existed is on the order's payment
          (``liwan_sales``) until the invoice is posted, when stock reconciles it with the invoice and it counts here.
        Needs ``finance.invoices.read`` when it is read for the staff shape: the caller has checked it.
        """
        self.ensure_one()
        moves = self._liwan_invoice_moves() if moves is None else moves
        posted = moves.filtered(lambda move: move.state == 'posted')
        invoices = posted.filtered(lambda move: move.move_type == 'out_invoice')
        credit_notes = posted - invoices
        convert = self._liwan_in_order_currency
        invoiced = sum(convert(move, move.amount_total) for move in invoices)
        credited = sum(convert(move, move.amount_total) for move in credit_notes)
        paid = sum(convert(move, move.amount_total - move.amount_residual) for move in invoices) - sum(
            convert(move, move.amount_total - move.amount_residual) for move in credit_notes
        )
        drafted = sum(
            convert(move, move.amount_total)
            for move in moves.filtered(lambda move: move.state == 'draft' and move.move_type == 'out_invoice')
        )
        billed_here = self.state == CONFIRMED and not self.liwan_billed_elsewhere
        to_invoice = max(self.amount_total - invoiced - drafted, 0.0) if billed_here else 0.0
        money = self.currency_id.round
        return {
            'invoiced': money(invoiced), 'credited': money(credited), 'drafted': money(drafted),
            'to_invoice': money(to_invoice), 'paid': money(max(paid, 0.0)),
        }

    def _liwan_invoice_owed(self):
        """A staff order follows its billing plan: it owes the room the plan has, whatever the gateway received of it, since
        finance may have billed it, and been paid, another way."""
        return self._liwan_invoice_figures()['to_invoice'] if self.liwan_staff_document else super()._liwan_invoice_owed()

    def _liwan_invoices_receipts(self):
        """The receipts of a staff order are billed by its plan, one that came before the confirmation included."""
        return self.liwan_staff_document or super()._liwan_invoices_receipts()

    def _liwan_open_receivables(self, currency):
        """The posted customer invoices of this order that still owe something, in ``currency``, oldest first.

        A final invoice of a staff order is posted by finance like any other, so what a receipt settles is what the
        ledger still holds on this order, not what an origin text says.
        """
        self.ensure_one()
        return self.invoice_ids.filtered(
            lambda move: move.state == 'posted' and move.move_type == 'out_invoice'
            and move.currency_id == currency and move.currency_id.compare_amounts(move.amount_residual, 0.0) > 0,
        ).sorted('id')

    def _liwan_draft_deposits(self):
        """The deposit invoices of this order that are still drafts: a final invoice must not deduct one of those."""
        self.ensure_one()
        return self.invoice_ids.filtered(lambda move: move.state == 'draft' and move._is_downpayment())


class LiwanSalesBilling(models.AbstractModel):
    """The billing plan of a confirmed staff order: what may be invoiced now, and what a gateway receipt settles."""

    _name = 'liwan.sales.billing'
    _description = 'LiwanOS Sales billing plan'

    @api.model
    def _liwan_lock(self, order):
        """``order`` locked, guarded and read again (a ``NO KEY UPDATE`` lock, as Sales takes when a payment confirms an
        order: the invoice only adds lines that point at the row), else 409 ``conflict`` when another transaction holds it.

        A lock alone does not refresh a REPEATABLE READ snapshot, so every transaction that takes it also writes the
        order's guard row (``liwan.sales.billing.guard``), in the environment the order came in. One that started
        before another billing decision committed then fails serialization here, and Odoo runs it again on what that
        decision left.
        """
        try:
            order.lock_for_update(allow_referencing=True)
        except LockError as error:
            code = 'conflict'
            raise LiwanAccessRule(code, 'this order is being invoiced right now; try again', status=409) from error
        order.env['liwan.sales.billing.guard']._liwan_touch(order)
        order.invalidate_recordset()
        return order

    @api.model
    def _liwan_require_invoiceable(self, order, values, figures):
        """422 ``nothing_to_invoice`` when nothing may be billed now, 422 ``invalid`` on a down payment beyond the room.

        A final invoice is allowed while a sold quantity is left to invoice, even when the money is already there (the
        deposit it clears makes its total zero). A down payment needs monetary room, which the posted and drafted
        invoices already took.
        """
        if values['method'] == FINAL:
            if order.invoice_status != 'to invoice':
                refuse('nothing_to_invoice', 'nothing is left to invoice on this order')
            return
        if order.currency_id.compare_amounts(figures['to_invoice'], 0.0) <= 0:
            refuse('nothing_to_invoice', 'nothing is left to invoice on this order')
        self._liwan_require_room(order, values, figures['to_invoice'])

    @api.model
    def _liwan_require_room(self, order, values, left):
        """422 ``invalid`` on ``percent`` or ``amount`` when the down payment is more than the order has left to invoice."""
        currency = order.currency_id
        if values['method'] == PERCENT:
            field, wanted = 'percent', currency.round(order.amount_total * values['percent'] / 100.0)
        else:
            field, wanted = 'amount', currency.round(values['amount'])
        if currency.compare_amounts(wanted, 0.0) <= 0:
            refuse('invalid', 'the down payment must be more than zero', field=field)
        if currency.compare_amounts(wanted, left) > 0:
            refuse('invalid', 'the down payment is more than what is left to invoice', field=field, details={'max_amount': left})

    @api.model
    def _liwan_draft_invoice(self, order, values):
        """The draft invoice stock makes of ``order`` for ``values``, returned in the caller's environment.

        The wizard runs elevated with the order's company, as stock itself creates the invoice with ``sudo()``, because
        a member of Sales and Finance cannot read what its preparation reads: `sale_project` reads `project.project` to
        default the analytic distribution, and a branch session cannot read the root company's taxes, so a down payment
        computed there would carry none. It runs only after the checks of ``_liwan_require_invoiceable`` (and, for the
        manual route, of the caller's capabilities), touches that one order and its invoice, and the invoice goes back to
        the caller's environment. The invoice carries the context key the Finance bridge reads to give it the order
        company's own sales journal, since a branch session cannot read the journal of its root.
        """
        method = values['method']
        wizard_values = {'sale_order_ids': [Command.set(order.ids)]}
        if method == FINAL:
            wizard_values.update(advance_payment_method='delivered', deduct_down_payments=True, consolidated_billing=False)
        elif method == PERCENT:
            wizard_values.update(advance_payment_method='percentage', amount=values['percent'])
        else:
            wizard_values.update(advance_payment_method='fixed', fixed_amount=values['amount'])
        elevated = order.sudo().with_company(order.company_id).with_context(liwan_sales_invoice=True)
        wizard = elevated.env['sale.advance.payment.inv'].with_company(order.company_id).create(wizard_values)
        wizard._check_amount_is_positive()
        invoices = wizard._create_invoices(elevated)
        if not invoices:
            refuse('invalid', 'no invoice could be made of this order')
        # One order makes one invoice; a final invoice whose down payments exceed the order is a credit note stock makes itself.
        return self.env['account.move'].browse(invoices[:1].ids)

    @api.model
    def _liwan_settle(self, transactions):
        """Bill each staff order of ``transactions`` once for the receipt that just settled it.

        The invoicing hook ``payment.transaction._liwan_make_order_invoices`` calls it (with ``sale.automatic_invoice``
        on) instead of stock's own decision for these orders, which bills again what an invoice already carries. The order
        row is locked before any figure is read, then its invoices in id order. The receipt settles the posted
        receivables first; a draft invoice reserves its amount and is left as it is; what is left uncovered may become a
        down payment, within the room the order has, and an order the receipt pays whole uses the final eligibility. An
        order that is not confirmed bills nothing: the money stays recorded on it, due back or waiting for the order.
        """
        for transaction in transactions:
            order = self._liwan_lock(transaction.sale_order_ids)
            invoices = self._liwan_apply(order, transaction) if order.state == CONFIRMED else self.env['account.move']
            if invoices:
                transaction.invoice_ids = [Command.set(invoices.ids)]

    @api.model
    def _liwan_apply(self, order, transaction):
        """The invoices ``transaction`` settles or earns on the confirmed ``order``: receivables first, then what is left.

        Only the money still held counts, of this receipt and of the order: a part may have gone back before a late run bills it.
        """
        currency = order.currency_id
        receipt = currency.round(transaction.currency_id._convert(
            transaction._liwan_net_amount(), currency, order.company_id, fields.Date.context_today(self),
        ))
        if currency.compare_amounts(receipt, 0.0) <= 0:
            return self.env['account.move']
        invoices, uncovered = self._liwan_settle_receivables(order, transaction, receipt)
        room = order._liwan_invoice_owed()
        if currency.compare_amounts(room, 0.0) <= 0:
            # A draft invoice claims the room; linking it would post an invoice finance has not reviewed, so the
            # receipt stays unapplied until finance posts that invoice and reconciles it there.
            return invoices
        paid_whole = currency.compare_amounts(order._liwan_received(), order.amount_total) >= 0
        if paid_whole and order.invoice_status == 'to invoice' and not order._liwan_draft_deposits():
            # The receipt pays the order whole: the final invoice of the manual plan, deducting the posted deposits.
            return invoices | self._liwan_draft_invoice(order, {'method': FINAL})
        if currency.compare_amounts(uncovered, 0.0) <= 0:
            return invoices
        return invoices | self._liwan_draft_deposit(order, min(uncovered, room))

    @api.model
    def _liwan_settle_receivables(self, order, transaction, receipt):
        """The posted receivables ``receipt`` settles, in id order, and the part of it they do not cover."""
        currency = order.currency_id
        left = receipt
        settled = self.env['account.move']
        for invoice in order._liwan_open_receivables(transaction.currency_id):
            if currency.compare_amounts(left, 0.0) <= 0:
                break
            settled |= invoice
            left = currency.round(left - min(order._liwan_in_order_currency(invoice, invoice.amount_residual), left))
        return settled, max(left, 0.0)

    @api.model
    def _liwan_draft_deposit(self, order, amount):
        """The draft down payment invoice stock makes for ``amount`` (taxes included) of ``order``."""
        return order.with_company(order.company_id).with_context(downpayment_fixed_amount=amount)._generate_downpayment_invoices()

    # ---- a deposit invoice something still counts on ----
    # These guards decide on the order lines behind an invoice, which stock's personal rules hide from a caller who
    # does not read the sale. The caller hands them the documents elevated (the finance bridge's ``account.move``
    # layer does); they answer with a refusal that names invoices only, never the sale.

    @api.model
    def _liwan_lock_deposit_sales(self, moves):
        """Lock the staff orders behind the deposit invoices ``moves`` are, reverse or gave a deduction back of, before
        a guard reads them.

        The order rows are taken in id order and before any invoice is read, the lock order of the plan, so a guard
        and an invoice being made of the same order never both decide on a state the other is changing.
        """
        deposits = moves.browse()
        for move in moves:
            if move.move_type == 'out_refund':
                deposits |= self._liwan_reversed_deposits(move) | self._liwan_returned_deductions(move)
            elif move.move_type == 'out_invoice' and move._is_downpayment():
                deposits |= move
        orders = self._liwan_deposit_sales(deposits)
        if orders:
            self._liwan_lock(orders.sorted('id'))

    @api.model
    def _liwan_deposit_sales(self, deposits):
        """The staff orders the deposit invoices ``deposits`` were made for, whatever their state."""
        return deposits.invoice_line_ids.sale_line_ids.order_id.filtered('liwan_staff_document')

    @api.model
    def _liwan_require_unused_deposit(self, note):
        """422 ``invalid`` when the credit note ``note`` reverses a deposit invoice of a staff sale something counts on.

        - The note is in another currency than the deposit: no credit, since what it gives back and what is left of
          the deposit are counted on the same lines and compared as they are.
        - A live final invoice (draft or posted) deducts the deposit: no credit, in full or in part, whatever became
          of the sale since. The final of a cancelled sale deducts as much as any other, and a final whose posted
          credit notes gave its deduction back deducts nothing.
        - Nothing is left of the deposit (posted credit notes already gave it all back): no further credit, and no
          note gives back more than is left, whatever the state of the sale.
        - No final deducts it and the sale stands: all that is left of the deposit may be credited, which gives the
          money back and leaves the sale to be invoiced whole. A part of it is refused: the sale would keep a down
          payment that no longer matches what the ledger holds.
        - No final deducts it and the sale is cancelled: nothing will deduct it, so any part left may be credited.
        """
        if note.move_type != 'out_refund':
            return
        for deposit in self._liwan_reversed_deposits(note):
            orders = self._liwan_deposit_sales(deposit)
            if not orders:
                continue
            currency = deposit.currency_id
            if note.currency_id != currency:
                refuse(
                    'invalid',
                    f'credit note {_liwan_label(note)} is in {note.currency_id.name} and deposit invoice '
                    f'{_liwan_label(deposit)} is in {currency.name}: credit a deposit in its own currency.',
                )
            finals = self._liwan_deducting_finals(deposit)
            if finals:
                refuse(
                    'invalid',
                    f'{self._liwan_deducted_by(deposit, finals)}: reset that final invoice to draft and cancel it '
                    'before the deposit is credited.',
                )
            credited, left = self._liwan_deposit_credit(note, deposit)
            if currency.compare_amounts(left, 0.0) <= 0:
                refuse(
                    'invalid',
                    f'deposit invoice {_liwan_label(deposit)} is already credited in full: nothing is left of it to '
                    'give back.',
                )
            if currency.compare_amounts(credited, left) > 0:
                refuse(
                    'invalid',
                    f'this credit note gives back more than is left of deposit invoice {_liwan_label(deposit)}.',
                )
            part = currency.compare_amounts(credited, left) < 0
            if part and orders.filtered(lambda order: order.state != 'cancel'):
                refuse(
                    'invalid',
                    f'this credit note gives back a part of deposit invoice {_liwan_label(deposit)}, which its sale '
                    'still deducts when it is invoiced: credit the whole deposit, or reset the deposit invoice to '
                    'draft, edit it and post it again.',
                )

    @api.model
    def _liwan_deposit_credit(self, note, deposit):
        """What ``note`` gives back of ``deposit`` and what the deposit still holds without it, both counted on the
        invoice lines made of the deposit's own order lines, so the two are rounded alike."""
        return self._liwan_on_deposit_lines(note, deposit), self._liwan_deposit_left(deposit, note)

    @api.model
    def _liwan_deposit_left(self, deposit, note):
        """What ``deposit`` still holds, ``note`` left out: its own lines less those of the posted credit notes that
        already reversed it. A credit note of a final invoice copies the deduction line too; it is no down payment
        note and gives nothing of the deposit back.
        """
        earlier = deposit.invoice_line_ids.sale_line_ids.invoice_lines.move_id.filtered(
            lambda move: move.move_type == 'out_refund' and move.state == 'posted' and move != note
            and move._is_downpayment(),
        )
        return self._liwan_on_deposit_lines(deposit, deposit) - sum(
            self._liwan_on_deposit_lines(move, deposit) for move in earlier
        )

    @api.model
    def _liwan_on_deposit_lines(self, move, deposit):
        """The total, taxes included, of the lines of ``move`` made of the order lines of ``deposit``."""
        lines = deposit.invoice_line_ids.sale_line_ids
        return sum(line.price_total for line in move.invoice_line_ids if line.sale_line_ids & lines)

    @api.model
    def _liwan_reversed_deposits(self, note):
        """The deposit invoices of a staff order ``note`` reverses: the invoice it names, or, for a note that is itself
        a down payment note, the deposit its copied down payment line came from.

        A note that carries the product lines of a final invoice credits that invoice, not the deposits it deducts: it
        names no deposit and is no down payment note, so it reverses none.
        """
        named = note.reversed_entry_id.filtered(
            lambda move: move.move_type == 'out_invoice' and move._is_downpayment(),
        )
        if named:
            return named
        if not note._is_downpayment():
            return note.env['account.move']
        return note.invoice_line_ids.filtered('is_downpayment').sale_line_ids.filtered(
            'is_downpayment',
        ).invoice_lines.move_id.filtered(
            lambda move: move.move_type == 'out_invoice' and move._is_downpayment() and move.state != 'cancel',
        )

    @api.model
    def _liwan_deducted_deposits(self, invoice, states=LIVE_STATES):
        """The deposit invoices the down payment lines of ``invoice`` deduct, in ``states``.

        Only a customer invoice is a deposit. A credit note made from one copies its down payment line and its
        ``is_downpayment`` flag, so counting it as a deposit would subtract it twice: once as a deposit it is not, and
        once as the refund it is.
        """
        return invoice.invoice_line_ids.filtered('is_downpayment').sale_line_ids.filtered(
            'is_downpayment',
        ).invoice_lines.move_id.filtered(
            lambda move: move.move_type == 'out_invoice' and move != invoice and move._is_downpayment()
            and move.state in states,
        )

    @api.model
    def _liwan_unposted_deductions(self, invoice):
        """The deposit invoices ``invoice`` deducts that are not posted any more: the deductions to put back."""
        return self._liwan_deducted_deposits(invoice, ('draft', 'cancel'))

    @api.model
    def _liwan_unbacked_deduction_message(self, invoice):
        """The refusal of a final invoice whose deducted deposit invoices left the ledger, naming them and the way back:
        resetting each to draft and posting it again before the final posts."""
        missing = self._liwan_unposted_deductions(invoice)
        if not missing:
            return 'this invoice deducts more than its deposit invoices hold: correct the deposit invoices, then post it'
        named = ' and '.join(_liwan_label(move) for move in missing)
        pronoun = 'it' if len(missing) == 1 else 'them'
        return (
            f'this invoice deducts deposit invoice {named}, which is not posted: reset {pronoun} to draft, post {pronoun} '
            'again, then post this invoice'
        )

    @api.model
    def _liwan_deducting_finals(self, deposit, leaving=None):
        """The live final invoices (draft or posted) that still deduct ``deposit``, oldest first, whatever the state of
        the sale: cancelling the order does not take a deduction off its final invoice, a posted credit note of the
        final does, unless it is among the documents ``leaving`` the ledger."""
        return self._liwan_deposit_sales(deposit).invoice_ids.filtered(
            lambda invoice: invoice.move_type == 'out_invoice' and invoice.state in LIVE_STATES
            and not invoice._is_downpayment()
            and invoice.currency_id.compare_amounts(self._liwan_net_deduction(invoice, deposit, leaving), 0.0) > 0,
        ).sorted('id')

    @api.model
    def _liwan_net_deduction(self, final, deposit, leaving=None):
        """What ``final`` still deducts of ``deposit``: its deduction lines made of the deposit's order lines, less
        the same lines on the posted credit notes that reverse the final (a credit note copies them). The documents
        ``leaving`` the ledger give nothing back any more."""
        lines = deposit.invoice_line_ids.sale_line_ids.filtered('is_downpayment')

        def deducted(move):
            return sum(
                abs(line.price_total) for line in move.invoice_line_ids if line.is_downpayment and line.sale_line_ids & lines
            )

        returned = final.env['account.move'].search([
            ('move_type', '=', 'out_refund'), ('state', '=', 'posted'), ('reversed_entry_id', '=', final.id),
        ])
        if leaving:
            returned -= leaving
        return deducted(final) - sum(deducted(note) for note in returned)

    @api.model
    def _liwan_deducted_by(self, deposit, finals):
        """How a refusal states that ``finals`` deduct ``deposit``, naming each document."""
        noun = 'invoice' if len(finals) == 1 else 'invoices'
        named = ' and '.join(_liwan_label(invoice) for invoice in finals)
        return f'deposit invoice {_liwan_label(deposit)} is deducted by {noun} {named}'

    @api.model
    def _liwan_require_kept_deposit(self, deposit):
        """422 ``invalid`` when ``deposit`` is posted and a live final invoice deducts it.

        A reset to draft or a cancellation would take the deposit off the ledger while the final keeps deducting it, so
        the order would read as invoiced and the customer would be short by the deposit. No caller is exempt. A draft
        deposit holds no ledger value, and the final that deducts one is refused when it posts.
        """
        if deposit.move_type != 'out_invoice' or deposit.state != 'posted' or not deposit._is_downpayment():
            return
        finals = self._liwan_deducting_finals(deposit)
        if finals:
            refuse(
                'invalid',
                f'{self._liwan_deducted_by(deposit, finals)}: reset that final invoice to draft and cancel it before '
                'the deposit leaves the ledger.',
            )

    @api.model
    def _liwan_returned_deductions(self, note):
        """The deposit invoices, whatever their state, whose deduction the posted credit note ``note`` gave back to
        the live final invoice it reverses: the deductions that come back when the note leaves the ledger.

        A draft note gave nothing back, a cancelled final deducts nothing, and only the credit notes that name the
        final count against its deduction (``_liwan_net_deduction``).
        """
        final = note.reversed_entry_id.filtered(
            lambda move: move.move_type == 'out_invoice' and move.state in LIVE_STATES and not move._is_downpayment(),
        )
        if note.move_type != 'out_refund' or note.state != 'posted' or not final:
            return note.env['account.move']
        return self._liwan_deducted_deposits(note, ANY_STATE)

    @api.model
    def _liwan_require_held_deductions(self, leaving):
        """422 ``invalid`` when a posted credit note of a final invoice is among the documents ``leaving`` the ledger
        and a deposit of a staff sale no longer holds the deductions that would stand without it.

        A posted credit note of a final gives the final's deduction back and frees its deposit, which may then be
        credited, reset to draft or cancelled, or deducted again by a new final. A reset or a cancellation of the
        note restores the deduction, so the finals would deduct money the ledger does not hold. What every live final
        of the deposit deducts without the documents leaving must stay within what the deposit holds: its posted
        lines less its posted credit notes, and nothing when the deposit is not posted or leaves in the same call. No
        caller is exempt.
        """
        for note in leaving:
            for deposit in self._liwan_returned_deductions(note):
                if not self._liwan_deposit_sales(deposit):
                    continue
                finals = self._liwan_deducting_finals(deposit, leaving)
                deducted = sum(self._liwan_deduction_of_deposit(final, deposit, leaving) for final in finals)
                held = deposit.state == 'posted' and deposit not in leaving
                left = self._liwan_deposit_left(deposit, note) if held else 0.0
                if deposit.currency_id.compare_amounts(deducted, left) > 0:
                    refuse(
                        'invalid',
                        f'credit note {_liwan_label(note)} gave a deduction of deposit invoice '
                        f'{_liwan_label(deposit)} back, and without it {self._liwan_deducted_by(deposit, finals)} '
                        'for more than the deposit holds: put the deposit back (post it again, or reset its credit '
                        'notes to draft), or reset a final invoice that deducts it to draft and cancel it, before '
                        'this credit note leaves the ledger.',
                    )

    @api.model
    def _liwan_deduction_of_deposit(self, final, deposit, leaving):
        """What ``final`` deducts of ``deposit`` once ``leaving`` left the ledger, in the currency of the deposit."""
        return final.currency_id._convert(
            self._liwan_net_deduction(final, deposit, leaving), deposit.currency_id, final.company_id,
            final.invoice_date or fields.Date.context_today(self), round=False,
        )
