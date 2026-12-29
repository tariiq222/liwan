# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from lxml import html

from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import LockError, UserError
from odoo.fields import Domain

from odoo.addons.liwan_payments.models.payment_provider import test_checkout_allowed

WAITING_STATES = ('pending', 'authorized')
# How long a started checkout blocks another one for the same document: two open gateway pages
# could both take the customer's money (two tabs, a retried request, a lost answer).
OPEN_CHECKOUT = timedelta(minutes=15)
# How long a payment the gateway reported as pending or authorized still counts as on its way; after
# that the gateway is not expected to settle it, and a late settlement makes the refund due.
SETTLE_WINDOW = timedelta(days=1)
# A gateway checkout older than this with no answer is queried at the gateway; longer than OPEN_CHECKOUT so
# a payer still on the gateway page is not queried.
RECONCILE_AFTER = timedelta(minutes=30)
# How long an unanswered gateway checkout holds its order from expiring: time for the reconciliation to
# learn a payment whose notification was lost.
AWAIT_GATEWAY = timedelta(hours=2)
# How long an off-session charge whose outcome is not known, or whose payment the gateway still holds ``initiated``,
# makes the payer's hosted checkout of the same document wait for it; the charge asks the gateway about it meanwhile.
# A payment that demands 3-D Secure is voided, and its attempt ends once the gateway confirms the void; if the gateway
# refuses or does not confirm the void, the attempt stays open and may hold the checkout for this long (the money is safe:
# the charge was never captured, and a capture that still arrives is recorded).
UNRESOLVED_CHARGE = timedelta(hours=24)
# The most checkouts one reconciliation run queries, so a gateway outage cannot make a run unbounded.
RECONCILE_BATCH = 50
# One overdue inquiry every this many attempts, the rest taken from the recent checkouts. With the
# 50-row batch that is the 40 recent / 10 overdue split, and it holds for any batch size.
RECONCILE_OVERDUE_EVERY = 5
RECONCILE_OVERDUE_INTERVAL = timedelta(hours=1)
# A received payment not recorded on its document after this long needs a person (spec 5.2), and so does a recorded one whose
# order still owes it something, and a refund that is not recorded or waits for its credit note.
STUCK_AFTER = timedelta(hours=1)


def _unrecorded(tx):
    return tx.state == 'done' and not tx.is_post_processed


def payment_on_its_way(transactions, now):
    """Whether one of ``transactions`` is paid or being paid and may still be recorded on its document.

    A pending or authorized payment counts for ``SETTLE_WINDOW``; a received one that is not recorded yet counts for as long
    as it takes, because its recording is retried without a limit.
    """
    return any(
        _unrecorded(tx) or (tx.state in WAITING_STATES and tx.last_state_change >= now - SETTLE_WINDOW)
        for tx in transactions
    )


def payment_stuck(transactions, now):
    """Whether money was received but has not been recorded on its document for ``STUCK_AFTER``."""
    return any(_unrecorded(tx) and tx.last_state_change < now - STUCK_AFTER for tx in transactions)


def needs_a_person(now):
    """The payments received more than ``STUCK_AFTER`` ago that are not recorded yet, or that still wait for the confirmation of
    their order, its invoice or what follows them; and those with a refund made as long ago that is not recorded yet, or that
    waits for its credit note."""
    waits = Domain('state', '=', 'done') & Domain('last_state_change', '<', now - STUCK_AFTER) & (
        Domain('is_post_processed', '=', False) | Domain('liwan_invoice_cause', '!=', False)
    )
    return waits | Domain('child_transaction_ids', 'any', Domain('operation', '=', 'refund') & waits)


def awaiting_gateway(transactions, now):
    """Whether a checkout among ``transactions`` reached the gateway less than ``AWAIT_GATEWAY`` ago and has no answer yet."""
    return any(
        tx.state == 'draft' and tx.provider_reference and tx.create_date >= now - AWAIT_GATEWAY
        for tx in transactions
    )


def checkout_open(transactions, since):
    """Whether a checkout among ``transactions`` started after ``since`` and may still be paid on the gateway page."""
    return any(tx.state == 'draft' and tx.create_date >= since for tx in transactions)


def charge_unresolved(transactions, since):
    """Whether an off-session charge among ``transactions`` started after ``since`` has no outcome yet."""
    return any(
        tx.operation == 'offline' and tx.state == 'draft' and tx.liwan_given_id and tx.create_date >= since
        for tx in transactions
    )


def payments_in_flight(transactions, now):
    """The payments among ``transactions`` that make a new start of their document wait: they may still take its money."""
    return transactions.filtered(lambda tx: tx.operation != 'refund' and (
        payment_on_its_way(tx, now) or checkout_open(tx, now - OPEN_CHECKOUT) or charge_unresolved(tx, now - UNRESOLVED_CHARGE)
    ))


class CheckoutOpen(UserError):
    """Another checkout of this document is open or being started right now."""


class NotSettleable(UserError):
    """The customer's credit does not close this invoice now."""


class PaidMeanwhile(UserError):
    """An earlier checkout of this document turned out paid while a new one was being started."""


class LiwanPaymentsPayer(models.AbstractModel):
    """What an anonymous payer may do with one payable document once its access token is checked.

    A payable document is a posted customer invoice (``account.move``) or an online order
    (``sale.order``); each answers ``_liwan_is_pay_document``, ``_liwan_payment_recordable``,
    ``_liwan_pay_state``, ``_liwan_pay_amount`` and ``_liwan_pay_link``. The caller (a public route) has already verified the token with the stock
    portal check, which returns the document elevated. Every value here comes from that document
    and the tenant's providers, never from the payer: the amount is the document's (less the customer's credit
    when the payer comes from a statement), the partner is the document's, and the provider and method must be
    among the compatible ones.
    """

    _name = 'liwan.payments.payer'
    _description = 'LiwanOS payments payer service'

    @api.model
    def _liwan_status(self, document):
        """``paid``, ``processing`` (a payment is on its way), ``payable`` or ``not_payable``; an order also ``under_review``
        (its payment is recorded and the order is not confirmed yet)."""
        state = document._liwan_pay_state()
        if state != 'paid' and payment_on_its_way(document.transaction_ids, fields.Datetime.now()):
            return 'processing'
        return state

    @api.model
    def _liwan_amount_to_pay(self, document, statement=None):
        """What a payment of ``document`` takes now: all it asks for, or what the credit of ``statement`` leaves of it."""
        if not statement:
            return document._liwan_pay_amount()
        return self.env['liwan.payments.service']._liwan_statement_account(statement).due_on(document)

    @api.model
    def _liwan_options(self, document, amount=None):
        """The ``(provider, method)`` pairs the payer may choose, for the tenant's gateways that take payments now.

        :param amount: what the payment takes, when it is not all the document asks for.
        """
        codes = set(self.env['liwan.payments.provider.registry']._liwan_provider_map())
        # The payer has no session: the provider ACL is system-only and the stock portal reads it elevated too.
        Provider = self.env['payment.provider'].sudo()
        if test_checkout_allowed():
            # Stock hides an unpublished gateway from everyone but an internal user, and one in test mode is not published.
            Provider = Provider.with_user(SUPERUSER_ID)
        providers = Provider._get_compatible_providers(
            document.company_id.id, document.partner_id.id, document._liwan_pay_amount() if amount is None else amount,
            currency_id=document.currency_id.id,
        ).filtered(lambda provider: provider.code in codes and provider._liwan_takes_payments())
        if not providers:
            return []
        methods = self.env['payment.method'].sudo()._get_compatible_payment_methods(
            providers.ids, document.partner_id.id, currency_id=document.currency_id.id,
        )
        return [
            (provider, method)
            for provider in providers
            for method in methods
            if provider in method.provider_ids
        ]

    @api.model
    def _liwan_start(self, document, provider_id, payment_method_id, statement=None):
        """Create the transaction for what the document asks now and return the gateway redirect.

        Starts are serialized per document: its row is locked, and a checkout started less than
        ``OPEN_CHECKOUT`` ago blocks a new one, so one document never has two gateway pages open at
        once. The amount is computed under that lock.

        :param statement: the statement the payer opened the invoice from: its credit is deducted.
        :return: ``{'method', 'url', 'fields'}`` of the stock redirect form.
        :raise CheckoutOpen: when another start holds the document or a recent checkout is open.
        :raise PaidMeanwhile: when releasing an earlier checkout finds it paid; that payment is recorded and must
            be kept, so the caller answers without rolling back.
        :raise UserError: when the pair is not offered or the gateway refuses to start.
        """
        self.env['payment.provider']._liwan_payments_require_outward()
        self._liwan_hold(document)
        offered = self._liwan_options(document, self._liwan_amount_to_pay(document, statement))
        options = {(provider.id, method.id): (provider, method) for provider, method in offered}
        if (provider_id, payment_method_id) not in options:
            raise UserError(self.env._("This payment method is not available for this document."))
        provider, method = options[provider_id, payment_method_id]
        Transaction = self.env['payment.transaction']
        if Transaction._liwan_release_earlier_checkouts(document.transaction_ids):
            raise PaidMeanwhile(self.env._("This document was paid meanwhile."))
        link = document._liwan_pay_link()
        amount = self._liwan_amount_to_pay(document, statement)
        # The payer cannot create transactions (system-only ACL); every value below is the document's.
        transaction = Transaction.sudo().create({
            'provider_id': provider.id,
            'payment_method_id': method.id,
            'reference': Transaction._compute_reference(provider.code, **link),
            'amount': amount,
            'liwan_statement_credit': document.currency_id.round(document._liwan_pay_amount() - amount) if statement else 0.0,
            'currency_id': document.currency_id.id,
            'partner_id': document.partner_id.id,
            'operation': 'online_redirect',
            **link,
        })
        processing = transaction._get_processing_values()
        if transaction.state == 'error' or not processing.get('redirect_form_html'):
            raise UserError(self.env._("The payment gateway could not start the payment."))
        return self._liwan_redirect(processing['redirect_form_html'])

    @api.model
    def _liwan_hold(self, document):
        """Lock ``document`` for one payer and refuse while a payment of it is open.

        :raise CheckoutOpen: when another start holds the document or a recent checkout is open.
        """
        try:
            document.lock_for_update(allow_referencing=True)
        except LockError as error:
            raise CheckoutOpen(self.env._("A payment of this document is already being started.")) from error
        # A real change of the document's row, as the off-session charge makes: a start on an older repeatable-read snapshot
        # is then refused the lock by Postgres and replayed, so it cannot miss the checkout created here.
        document._write({})
        now = fields.Datetime.now()
        if checkout_open(document.transaction_ids, now - OPEN_CHECKOUT) or charge_unresolved(
            document.transaction_ids, now - UNRESOLVED_CHARGE,
        ):
            raise CheckoutOpen(self.env._("A payment of this document is already open; finish it or try again later."))

    @api.model
    def _liwan_settle(self, invoice, statement):
        """Close ``invoice`` with the customer's credit alone, on the word of the customer who opened it from ``statement``.

        Nothing is charged. A repeated call finds the invoice paid and changes nothing, and one that finds an earlier
        checkout paid keeps that payment and applies nothing.

        :raise CheckoutOpen: as ``_liwan_start``.
        :raise NotSettleable: when a payment of the invoice is on its way, or the credit no longer closes it, or closes it
            without any money in it (``_liwan_statement_settlement``). No checkout is released then.
        """
        service = self.env['liwan.payments.service']

        def settlement():
            parts = service._liwan_statement_settlement(statement, invoice, service._liwan_statement_account(statement))
            if not parts:
                raise NotSettleable(self.env._("Your credit cannot close this invoice."))
            return parts

        self._liwan_hold(invoice)
        if self._liwan_status(invoice) == 'paid':
            return
        settlement()
        if self.env['payment.transaction']._liwan_release_earlier_checkouts(invoice.transaction_ids):
            return
        # Decided again: the release may have learned that a payment is on its way.
        service._liwan_statement_match_parts(statement, invoice, settlement())

    @api.model
    def _liwan_redirect(self, form_html):
        """The action, method and hidden fields of a stock provider redirect form."""
        form = html.fromstring(form_html)
        if form.tag != 'form':
            form = form.find('.//form')
        return {
            'method': (form.get('method') or 'get').lower(),
            'url': form.get('action'),
            'fields': {field.get('name'): field.get('value') or '' for field in form.iter('input') if field.get('name')},
        }
