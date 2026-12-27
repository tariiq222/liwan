# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging
import secrets
from collections import defaultdict
from contextlib import contextmanager
from typing import NamedTuple

from psycopg2.errors import UniqueViolation

from odoo import api, fields, models
from odoo.exceptions import ConcurrencyError, LockError, MissingError, UserError
from odoo.fields import Domain
from odoo.tools import consteq

from .payer_service import payments_in_flight
from .statement import SECRET_PURPOSE
from odoo.addons.liwan_core.models import secret_box

_logger = logging.getLogger(__name__)

STATEMENT_PATH = '/pay/statement/%s?access_token=%s'
TOKEN_BYTES = 32
MAX_TOKEN_LENGTH = 128
# The widest id a PostgreSQL ``integer`` column holds: a larger one names no record.
MAX_RECORD_ID = 2 ** 31 - 1
# The budgets of one link a minute on the shared public counter: every request, and the ones that reach a gateway.
STATEMENT_SCOPE = 'payments.statement'
STATEMENT_LIMIT = 120
GATEWAY_SCOPE = 'payments.statement_gateway'
GATEWAY_LIMIT = 10
OPEN_PAYMENT_STATES = ('not_paid', 'partial')
ASKS_FOR_MONEY = Domain([('payment_state', 'in', OPEN_PAYMENT_STATES), ('amount_residual', '>', 0)])
# Open invoices come oldest due first, and the customer's credit is taken off them in the same order.
OPEN_ORDER = 'invoice_date_due, id'
RECEIVED_PAYMENT_STATES = ('in_process', 'paid')


@contextmanager
def conflict_when_busy():
    """Turn the refusal of a record another transaction holds, whoever worded it, into a conflict that is run again.

    A ledger refusal that is final keeps its own error, or a payment would wait for ever to be recorded.
    """
    try:
        yield
    except UserError as error:
        if isinstance(error, LockError) or isinstance(error.__cause__, LockError):
            message = "The ledger is being used by another transaction"
            raise ConcurrencyError(message) from error
        raise


def is_money(item):
    """Whether the journal item is a receipt's or a bank line's: money, not a credit note or an opening entry."""
    return bool(item.payment_id or item.statement_line_id)


class StatementOff(UserError):
    """The company switched the statement portal off: no link is issued."""


class StatementConflict(UserError):
    """Another request issued the statement link of this customer at the same moment."""


class StatementAccount(NamedTuple):
    """What a customer owes once its open credit is deducted, computed on each read and never stored."""

    #: ``[(currency, amount due, open credit)]``, one entry per currency with an open invoice or a credit.
    balances: list
    #: The part of the credit deducted from each open invoice, by invoice id.
    deductions: dict

    def deducted_from(self, invoice):
        return self.deductions.get(invoice.id, 0.0)

    def due_on(self, invoice):
        """What is left to pay on ``invoice``: its residual less its part of the credit."""
        return invoice.currency_id.round(invoice.amount_residual - self.deducted_from(invoice))


class LiwanPaymentsStatementService(models.AbstractModel):
    """The statement portal: a customer's own link, and what its holder sees.

    ``_liwan_statement_open`` is the public entry: it checks the link and returns its row elevated. Everything the holder
    sees is then read in that row's own environment, through the domains below, so a route never names a record outside
    them. Issuing, rotating and revoking run in the caller's environment and the caller authorizes them, as for the charge
    service; ``company`` may be a branch, a link always belongs to its root company.
    """

    _inherit = 'liwan.payments.service'

    # ---- the link, for staff and other services ----

    @api.model
    def _liwan_statement_of(self, partner, company):
        """The statement link of ``partner`` in the root company of ``company``, or an empty recordset."""
        return self.env['liwan.payments.statement'].search([
            ('partner_id', '=', partner.id), ('company_id', '=', company.root_id.id),
        ])

    @api.model
    def _liwan_statement_issue(self, partner, company):
        """The statement link of ``partner``, created when it has none.

        :raise StatementOff: when the company switched the portal off.
        :raise StatementConflict: when another request created it at the same moment.
        """
        self._liwan_statement_require_on(company)
        statement = self._liwan_statement_of(partner, company)
        if statement:
            return statement
        try:
            with self.env.cr.savepoint():
                return self.env['liwan.payments.statement'].create({
                    'partner_id': partner.id, 'company_id': company.root_id.id, **self._liwan_statement_new_token(),
                })
        except UniqueViolation as error:
            raise StatementConflict(self.env._("The statement link of this customer was issued just now.")) from error

    @api.model
    def _liwan_statement_rotate(self, partner, company):
        """Replace the token of the customer's link, so the old link stops at once; a first link when it has none.

        :raise StatementOff, StatementConflict: as ``_liwan_statement_issue``.
        """
        self._liwan_statement_require_on(company)
        statement = self._liwan_statement_of(partner, company)
        if not statement:
            return self._liwan_statement_issue(partner, company)
        statement.write(self._liwan_statement_new_token())
        return statement

    @api.model
    def _liwan_statement_revoke(self, partner, company):
        """Delete the customer's link, so it stops at once; a customer without one stays as it is."""
        self._liwan_statement_of(partner, company).unlink()

    @api.model
    def _liwan_statement_path(self, statement):
        """The portal path of a link, with its token: a path, not a URL, like ``_liwan_payment_path``."""
        return STATEMENT_PATH % (statement.id, secret_box.decrypt(self.env, SECRET_PURPOSE, statement.token_enc))

    @api.model
    def _liwan_statement_new_token(self):
        token = secrets.token_urlsafe(TOKEN_BYTES)
        return {'token_enc': secret_box.encrypt(self.env, SECRET_PURPOSE, token), 'issued_at': fields.Datetime.now()}

    @api.model
    def _liwan_statement_require_on(self, company):
        if not self.env['liwan.payments.settings']._liwan_statement_options(company)['statement_portal']:
            raise StatementOff(self.env._("The statement portal is switched off in the payments settings."))

    # ---- the holder of a link ----

    @api.model
    def _liwan_statement_open(self, statement_id, token):
        """The statement whose link the caller holds, elevated and in its company.

        :raise MissingError: the same for an unknown id, a wrong or malformed token, a customer that became a contact of
            another one and a portal the company switched off, so a refusal tells nothing.
        """
        missing = MissingError(self.env._("Record does not exist"))
        # ``isascii``: the constant-time comparison raises on any other string.
        if not (isinstance(token, str) and 0 < len(token) <= MAX_TOKEN_LENGTH and token.isascii()):
            raise missing
        if not 0 < statement_id <= MAX_RECORD_ID:
            raise missing
        # The visitor has no session: the statement, invoice, payment and card models are closed to the public user.
        statement = self.env['liwan.payments.statement'].sudo().search([('id', '=', statement_id)])
        if not statement or not self._liwan_statement_holds(statement, token):
            raise missing
        partner, company = statement.partner_id, statement.company_id
        options = self.env['liwan.payments.settings']._liwan_statement_options(company)
        if partner != partner.commercial_partner_id or not options['statement_portal']:
            raise missing
        return statement.with_company(company)

    @api.model
    def _liwan_statement_holds(self, statement, token):
        """Whether ``token`` is the statement's; a stored token that cannot be decrypted matches nothing."""
        try:
            stored = secret_box.decrypt(statement.env, SECRET_PURPOSE, statement.token_enc)
        except UserError as error:
            _logger.warning('The token of statement %s cannot be read: %s', statement.id, type(error).__name__)
            return False
        return consteq(stored, token)

    @api.model
    def _liwan_statement_count(self, statement, gateway=False):
        """Count one request of a verified link against its budgets; whether it is within all of them.

        Counted on a cursor of its own, so a request that is refused later and rolls back still counts.

        :param gateway: whether the request may reach a payment gateway, which has a smaller budget too.
        """
        budgets = {STATEMENT_SCOPE: STATEMENT_LIMIT, **({GATEWAY_SCOPE: GATEWAY_LIMIT} if gateway else {})}
        with self._liwan_charge_env() as env:
            counter = env['liwan.api.public.limit']
            counts = {scope: counter._liwan_count_read(scope, statement.id) for scope in budgets}
        return all(counts[scope] <= limit for scope, limit in budgets.items())

    @api.model
    def _liwan_statement_booked_domain(self, statement):
        """The entries whose receivable journal items are booked on the customer: the one rule of whose a row is.

        The items decide, not the entry's own ``commercial_partner_id``: when a customer becomes a contact of another one,
        Odoo re-books every item but leaves that field on the entries of the customer's own contacts.
        """
        return Domain('line_ids', 'any', [
            ('account_id.account_type', '=', 'asset_receivable'),
            ('partner_id.commercial_partner_id', '=', statement.partner_id.id),
        ])

    @api.model
    def _liwan_statement_invoice_domain(self, statement):
        """The invoices the portal shows: those of ``_liwan_statement_ledger_domain``, but none of an archived branch.

        Nobody may be asked for a right in an archived branch, so what only its people could read is shown to nobody.
        """
        return self._liwan_statement_ledger_domain(statement) & Domain('company_id.active', '=', True)

    @api.model
    def _liwan_statement_ledger_domain(self, statement):
        """The posted invoices booked on the customer in the company and its branches, archived ones included."""
        return self._liwan_statement_booked_domain(statement) & Domain([
            ('move_type', '=', 'out_invoice'), ('state', '=', 'posted'),
            ('company_id', 'child_of', statement.company_id.id),
        ])

    @api.model
    def _liwan_statement_open_domain(self, statement):
        """The invoices of ``_liwan_statement_invoice_domain`` that still ask for money."""
        return self._liwan_statement_invoice_domain(statement) & ASKS_FOR_MONEY

    @api.model
    def _liwan_statement_invoices(self, statement, only_open, limit, offset):
        """One page of the customer's invoices and how many there are: the open ones by due date, else newest first."""
        Invoice = statement.env['account.move']
        if only_open:
            domain, order = self._liwan_statement_open_domain(statement), OPEN_ORDER
        else:
            domain, order = self._liwan_statement_invoice_domain(statement), 'invoice_date desc, id desc'
        return Invoice.search(domain, order=order, limit=limit, offset=offset), Invoice.search_count(domain)

    @api.model
    def _liwan_statement_invoice(self, statement, invoice_id):
        """The customer's invoice ``invoice_id``; any other one is the not-found of a missing record."""
        invoice = statement.env['account.move']
        if 0 < invoice_id <= MAX_RECORD_ID:
            invoice = invoice.search(self._liwan_statement_invoice_domain(statement) & Domain('id', '=', invoice_id))
        if not invoice:
            raise MissingError(self.env._("Record does not exist"))
        return invoice

    @api.model
    def _liwan_statement_account(self, statement):
        """The customer's account now: its open credit taken off its open invoices, oldest due first in each currency.

        An invoice leaves the credit alone for as much as a payment on its way or an open checkout may still pay. The
        deductions of one account never add up to more than the credit, and paying the net of one invoice changes no other
        invoice's deduction. Anything else moves the credit: a full payment frees it for the next invoice, and an invoice
        due earlier takes it first. A checkout that is open by then keeps the amount it started with. The credit such a
        payment of an archived branch's invoice left out stays reserved for it: that invoice is not shown any more.
        """
        credit = self._liwan_statement_credit(statement)
        now = fields.Datetime.now()
        reserved = self._liwan_statement_reserved_credit(statement, now)
        left = {currency: currency.round(max(amount - reserved[currency], 0.0)) for currency, amount in credit.items()}
        due, deductions = defaultdict(float), {}
        invoices = statement.env['account.move'].search(self._liwan_statement_open_domain(statement), order=OPEN_ORDER)
        for invoice in invoices:
            currency, deducted = invoice.currency_id, 0.0
            if left.get(currency):
                in_flight = sum(payments_in_flight(invoice.transaction_ids, now).mapped('amount'))
                deducted = currency.round(min(left[currency], max(invoice.amount_residual - in_flight, 0.0)))
                left[currency] = currency.round(left[currency] - deducted)
            deductions[invoice.id] = deducted
            due[currency] += invoice.amount_residual - deducted
        currencies = statement.env['res.currency'].union(*due, *credit).sorted('name')
        return StatementAccount(
            [(currency, currency.round(due.get(currency, 0.0)), credit.get(currency, 0.0)) for currency in currencies],
            deductions,
        )

    @api.model
    def _liwan_statement_reserved_credit(self, statement, now):
        """``{currency: amount}`` that payments in flight of the open invoices of archived branches will still apply."""
        reserved = defaultdict(float)
        invoices = statement.env['account.move'].search(
            self._liwan_statement_ledger_domain(statement) & ASKS_FOR_MONEY & Domain('company_id.active', '=', False),
        )
        for transaction in payments_in_flight(invoices.transaction_ids, now):
            reserved[transaction.currency_id] += transaction.liwan_statement_credit
        return reserved

    @api.model
    def _liwan_statement_status(self, invoice, account):
        """The payer's status of ``invoice``, or ``covered`` when the credit of ``account`` leaves nothing of it to pay."""
        status = self.env['liwan.payments.payer']._liwan_status(invoice)
        if status == 'payable' and invoice.currency_id.is_zero(account.due_on(invoice)):
            return 'covered'
        return status

    @api.model
    def _liwan_statement_credit(self, statement):
        """The customer's open credit by currency, only the currencies that have one.

        It is the net of the customer's open receivable items that are not invoices. A debit (a refund paid out, an
        opening debt) always reduces it; a credit counts when ``_liwan_statement_credit_domain`` accepts it. The money of
        an online order is netted for that order alone: what it still holds waits for the order's own invoice and is no
        credit, and what was given back beyond it reduces the credit like any refund, because the credit note of that
        order may count here. Last, what rests on money not collected yet is held back
        (``_liwan_statement_uncollected_credit``).
        """
        items = self._liwan_statement_open_items(statement)
        return self._liwan_statement_net_credit(items, self._liwan_statement_uncollected_credit(statement, items))

    @api.model
    def _liwan_statement_open_items(self, statement):
        """The open journal items the customer's credit is computed from: every debit, and the credits that count."""
        return statement.env['account.move.line'].search(
            self._liwan_statement_item_domain(statement) & Domain('reconciled', '=', False)
            & (Domain('amount_residual_currency', '>', 0) | self._liwan_statement_credit_domain(statement)),
        )

    @api.model
    def _liwan_statement_net_credit(self, items, held):
        """The credit of ``_liwan_statement_credit`` from its open ``items`` and what is ``held`` back of it."""
        nets = defaultdict(float)
        for item in items:
            nets[item.currency_id, self._liwan_statement_orders(item)] += item.amount_residual_currency
        credit = defaultdict(float)
        for (currency, orders), net in nets.items():
            credit[currency] -= max(net, 0.0) if orders else net
        for item, amount in held.items():
            credit[item.currency_id] -= amount
        return {
            currency: currency.round(amount) for currency, amount in credit.items()
            if currency.compare_amounts(amount, 0.0) > 0
        }

    @api.model
    def _liwan_statement_uncollected_credit(self, statement, items):
        """What to hold back of the customer's credit because the bank has not collected it yet: ``{journal item: amount}``.

        The item is the credit that rests on such money, or a debt it closed, which holds back whatever other credit there is.
        Nothing here: an application that records such money (a cheque) answers for it.

        :param items: the open journal items the credit is computed from.
        """
        return {}

    # ---- the credit, applied to an invoice in the ledger ----

    @api.model
    def _liwan_statement_apply_credit(self, statement, invoice, limit):
        """Set the customer's credit against ``invoice`` in the ledger, up to ``limit`` and to what is left of the invoice.

        It is the credit the statement counts, no other: what is held back stays open, and the credits of one customer never
        give more than their net. They are taken in the order stock matches journal items, the oldest first, and only those
        on the receivable account of the invoice. An invoice that is not an open one of this customer any more takes nothing.
        A credit whose matching would take more than may be spent of it stays open (``_liwan_statement_credit_parts``).

        :raise ConcurrencyError: as ``_liwan_statement_match_parts``.
        """
        self._liwan_statement_match_parts(statement, invoice, self._liwan_statement_credit_parts(statement, invoice, limit))

    @api.model
    def _liwan_statement_match_parts(self, statement, invoice, parts):
        """Match the credits of ``parts`` with ``invoice``, while no other transaction works on the customer's credit.

        :raise ConcurrencyError: when another transaction does, or holds what the ledger must lock: the caller runs again.
        """
        items = self._liwan_statement_open_items(statement)
        with conflict_when_busy():
            items.lock_for_update(allow_referencing=True)
            # A real change of every item the net rests on: another application on an older repeatable-read snapshot is then
            # refused the lock by Postgres and runs again, so two payments never spend one credit.
            items._write({})
            for item, _part in parts:
                self._liwan_statement_match(invoice, item)

    @api.model
    def _liwan_statement_credit_parts(self, statement, invoice, limit, money_first=False):
        """``[(credit item, amount)]`` to set against ``invoice`` now, up to ``limit``; none when it is not open any more.

        Stock matches a credit up to its whole open amount or what is left of the invoice, whichever is less, and offers no
        way to match less. So each time the oldest credit is taken of which that amount may be spent. What fits none is left
        out only when the invoice could not be closed anyway, or when each credit left waits in part for a cheque; the
        statement goes on deducting it.

        :param money_first: begin with the oldest credit that is money.
        """
        # The ledger's invoices, not only the shown ones: a payment started before its branch was archived still gets its credit.
        invoice = invoice.filtered_domain(self._liwan_statement_ledger_domain(statement) & ASKS_FOR_MONEY)
        if not invoice:
            return []
        items = self._liwan_statement_open_items(statement)
        held = self._liwan_statement_uncollected_credit(statement, items)
        currency, residual, parts = invoice.currency_id, invoice.amount_residual, []
        left = min(limit, self._liwan_statement_net_credit(items, held).get(currency, 0.0))
        accounts = invoice.line_ids.account_id.filtered(lambda account: account.account_type == 'asset_receivable')
        credits = self._liwan_statement_spendable(items.filtered(lambda item: (
            item.amount_residual_currency < 0 and item.currency_id == currency and item.account_id in accounts
        )))
        credits = credits.sorted(lambda item: (item.date_maturity or item.date, item.id))

        def taken(item):
            return min(residual, -item.amount_residual_currency)

        def fits(item):
            spendable = min(left, -item.amount_residual_currency - held.get(item, 0.0))
            return currency.compare_amounts(taken(item), spendable) <= 0

        candidates = credits.filtered(is_money) if money_first else credits
        while currency.compare_amounts(residual, 0.0) > 0 and (item := next(filter(fits, candidates), None)):
            part = taken(item)
            parts.append((item, part))
            credits -= item
            candidates = credits
            residual, left = currency.round(residual - part), currency.round(left - part)
        return parts

    @api.model
    def _liwan_statement_settlement(self, statement, invoice, account):
        """The ``_liwan_statement_credit_parts`` that close ``invoice``, which the credit of ``account`` covers; none when the
        customer may not close it.

        Money (a receipt or a bank line) must be part of what settles it. An invoice that credit notes alone settle is
        ``reversed`` for stock, a cancelled invoice: applications then take it as voided, not as paid. So when the oldest
        credits bring no money, the oldest credit that is money goes first; without any, staff settle the invoice.
        """
        if self._liwan_statement_status(invoice, account) != 'covered':
            return []
        limit = account.deducted_from(invoice)
        parts = self._liwan_statement_credit_parts(statement, invoice, limit)
        receivable = invoice.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')
        settled_by_money = any(map(is_money, receivable.matched_credit_ids.credit_move_id))
        if not settled_by_money and not any(is_money(item) for item, _part in parts):
            parts = self._liwan_statement_credit_parts(statement, invoice, limit, money_first=True)
        closes = invoice.currency_id.compare_amounts(sum(part for _item, part in parts), invoice.amount_residual) >= 0
        return parts if closes and (settled_by_money or any(is_money(item) for item, _part in parts)) else []

    @api.model
    def _liwan_statement_spendable(self, items):
        """The credits among ``items`` that may be set against an invoice; the money of an online order waits for its own."""
        return items.filtered(lambda item: not self._liwan_statement_orders(item))

    @api.model
    def _liwan_statement_match(self, invoice, item):
        """Match the credit ``item`` with ``invoice``, through stock's own public step."""
        invoice.js_assign_outstanding_line(item.id)

    @api.model
    def _liwan_statement_orders(self, item):
        """The online orders whose money the journal item ``item`` is, a refund's through the payment it gives back."""
        transaction = item.payment_id.payment_transaction_id
        while transaction and not transaction.sale_order_ids:
            transaction = transaction.source_transaction_id
        return transaction.sale_order_ids

    @api.model
    def _liwan_statement_item_domain(self, statement):
        """The posted receivable items booked on the customer in the company and its branches, but those of an invoice.

        Archived branches count here, unlike in what the portal shows: the credit is one net over the whole establishment, and
        leaving out a debt an archived branch still holds would let the customer spend more than it has.
        """
        return Domain([
            ('account_id.account_type', '=', 'asset_receivable'), ('parent_state', '=', 'posted'),
            ('partner_id.commercial_partner_id', '=', statement.partner_id.id),
            ('company_id', 'child_of', statement.company_id.id), ('move_id.move_type', '!=', 'out_invoice'),
        ])

    @api.model
    def _liwan_statement_credit_domain(self, statement):
        """Which credits among ``_liwan_statement_item_domain`` are the customer's to spend.

        One matched with another customer's item, of a payment that names another customer's document or of a note that
        reverses one is nobody's: the facts disagree. A receipt that was rejected or cancelled is no money, whatever its
        entry still says.
        """
        foreign = ~self._liwan_statement_booked_domain(statement)
        return (
            ~self._liwan_statement_settles_others_domain(statement)
            & (Domain('payment_id', '=', False) | Domain('payment_id', 'any', [
                ('state', 'in', RECEIVED_PAYMENT_STATES), ('invoice_ids', 'not any', foreign),
            ]))
            & Domain('move_id', 'any', [('reversed_entry_id', 'not any', foreign)])
        )

    @api.model
    def _liwan_statement_settles_others_domain(self, statement):
        """The journal items matched with an item of another customer."""
        others = ('partner_id.commercial_partner_id', '!=', statement.partner_id.id)
        return (
            Domain('matched_debit_ids', 'any', [('debit_move_id', 'any', [others])])
            | Domain('matched_credit_ids', 'any', [('credit_move_id', 'any', [others])])
        )

    @api.model
    def _liwan_statement_payment_domain(self, statement):
        """The received or refunded payments booked on the customer in the company and its active branches.

        One that names a document booked on another customer, or is matched with another customer's journal item, is on
        nobody's statement: the facts disagree, and its amount may be the other customer's money.
        """
        booked = self._liwan_statement_booked_domain(statement)
        settles_others = (
            Domain('account_id.account_type', '=', 'asset_receivable') & self._liwan_statement_settles_others_domain(statement)
        )
        return Domain('move_id', 'any', booked & Domain('line_ids', 'not any', settles_others)) & Domain([
            ('invoice_ids', 'not any', ~booked),
            ('partner_type', '=', 'customer'), ('state', 'in', RECEIVED_PAYMENT_STATES),
            ('company_id', 'child_of', statement.company_id.id), ('company_id.active', '=', True),
        ])

    @api.model
    def _liwan_statement_payments(self, statement, limit, offset):
        """One page of the customer's payments and refunds, newest first, and how many there are."""
        Payment = statement.env['account.payment']
        domain = self._liwan_statement_payment_domain(statement)
        return Payment.search(domain, order='date desc, id desc', limit=limit, offset=offset), Payment.search_count(domain)

    @api.model
    def _liwan_statement_settled_transactions(self, statement, invoice):
        """The online payments of ``invoice`` that still settle it and are the customer's: the ones its receipt may show.

        Staff may match a payment with another document later, and one booked on another customer is not this customer's.
        """
        payments = statement.env['account.payment'].search(
            self._liwan_statement_payment_domain(statement) & Domain('id', 'in', invoice._get_reconciled_payments().ids),
        )
        return payments.payment_transaction_id & invoice.transaction_ids

    @api.model
    def _liwan_statement_paid_invoices(self, statement, payments):
        """The customer's own invoices among those ``payments`` paid; an invoice of anyone else is left out."""
        return (payments.invoice_ids | payments.reconciled_invoice_ids).filtered_domain(
            self._liwan_statement_invoice_domain(statement),
        )

    @api.model
    def _liwan_statement_cards(self, statement):
        """The customer's saved cards in the root company, newest first."""
        return self._liwan_cards_for(statement.partner_id, statement.company_id)

    @api.model
    def _liwan_statement_card(self, statement, card_id):
        """The saved card ``card_id`` of the customer; any other one is the not-found of a missing record."""
        card = self._liwan_statement_cards(statement).filtered(lambda card: card.id == card_id)
        if not card:
            raise MissingError(self.env._("Record does not exist"))
        return card

    @api.model
    def _liwan_statement_card_provider(self, statement):
        """The root company's gateway a new card is saved at, or an empty recordset when customers may save none."""
        if not self.env['liwan.payments.settings']._liwan_statement_options(statement.company_id)['statement_cards']:
            return statement.env['payment.provider']
        providers = self.env['liwan.payments.card.setup']._liwan_providers(statement)
        return providers.filtered('moyasar_publishable_key')[:1]
