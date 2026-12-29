# Part of Odoo. See LICENSE file for full copyright and licensing details.
import json
import logging
from collections import deque
from typing import NamedTuple

from psycopg2 import OperationalError
from psycopg2.errors import SerializationFailure
from requests import RequestException

from odoo import api, fields, models
from odoo.exceptions import ConcurrencyError, LockError, UserError
from odoo.fields import Domain

from .payer_service import (
    RECONCILE_AFTER,
    RECONCILE_BATCH,
    RECONCILE_OVERDUE_EVERY,
    RECONCILE_OVERDUE_INTERVAL,
    SETTLE_WINDOW,
)
from .payment_provider import PAYMOB_INQUIRY
from odoo.addons.payment import utils as payment_utils
from odoo.addons.payment_paymob.controllers.main import PaymobController

_logger = logging.getLogger(__name__)

REJECTIONS = 'liwan_payments_rejections'
PROCESSED = 'liwan_payments_processed'
# A redirect checkout the gateway knows by its reference and that is not settled yet. Which gateways' checkouts
# count comes from the provider registry: every gateway LiwanOS offers is reconciled.
OPEN_CHECKOUT = Domain([
    ('operation', '=', 'online_redirect'), ('source_transaction_id', '=', False), ('provider_reference', '!=', False),
    ('state', 'in', ('draft', 'pending', 'error')),
])
INQUIRY_ORDER = 'liwan_gateway_checked_at asc nulls first, create_date, id'
INQUIRY_MISMATCHES = {'order_mismatch', 'amount_mismatch', 'currency_mismatch', 'checkout_changed', 'company_mismatch'}
PAYMOB_CAPTURE_FLAGS = ('is_auth', 'is_capture', 'is_standalone_payment', 'is_voided', 'is_refunded')


class GatewayCheckout(NamedTuple):
    provider_id: int
    company_id: int
    provider_code: str
    provider_reference: str
    reference: str


def _inquiry_domains(checkout, now):
    cutoff = now - SETTLE_WINDOW
    recent = checkout & Domain('create_date', '>', cutoff) & Domain('create_date', '<=', now - RECONCILE_AFTER)
    overdue = checkout & Domain('create_date', '<=', cutoff) & (
        Domain('liwan_gateway_checked_at', '=', False)
        | Domain('liwan_gateway_checked_at', '<=', now - RECONCILE_OVERDUE_INTERVAL)
    )
    return recent, overdue


class Collector:
    """A per-call holder passed through the context.

    It compares by identity, so Odoo never mistakes two calls' environments for the same one,
    which an empty list (equal to every other empty list) would allow.
    """

    __slots__ = ('items',)

    def __init__(self):
        self.items = []


class PaymentTransaction(models.Model):
    _inherit = 'payment.transaction'

    # One recorded refund may be split over several payments; each split part carries the whole refund's
    # amount, so a replay of the same gateway refund is recognised however it was split.
    liwan_refund_amount = fields.Monetary(currency_field='currency_id', copy=False, readonly=True)
    # When the reconciliation last asked the gateway about this checkout: each run asks the ones asked
    # longest ago first, so checkouts that never get an answer cannot hold the others out of the batch.
    liwan_gateway_checked_at = fields.Datetime(copy=False, readonly=True)
    # What the statement portal deducted of the customer's credit from the invoice when this payment started: the most of
    # that credit the payment applies to the invoice once it is recorded. Zero for any other payment.
    liwan_statement_credit = fields.Monetary(currency_field='currency_id', copy=False, readonly=True)
    # The key of one off-session charge attempt (a UUID the gateway keeps as the payment id): a retried request with
    # it returns the first answer instead of charging again, and it is how an attempt whose answer was lost is found.
    liwan_given_id = fields.Char(copy=False, readonly=True)
    # Why an off-session charge ended in ``error`` (or, as a hint only, that its payment waits for 3-D Secure): a stable
    # code, never the gateway's text. ``paid_after_ended`` marks an attempt that was ended and then captured anyway:
    # the money is due back (the refund part will read it). ``key_replaced`` marks an attempt still unknown after a day
    # when the gateway's secret key was replaced: it is never asked about or sent again.
    liwan_charge_reason = fields.Selection(
        [
            ('declined', "Declined"),
            ('authentication_required', "Authentication required"),
            ('gateway_refused', "Refused by the gateway"),
            ('not_resent', "Not sent again"),
            ('paid_after_ended', "Paid after it ended"),
            ('key_replaced', "Ended by a key change"),
        ],
        copy=False, readonly=True,
    )

    _liwan_given_id_uniq = models.Constraint('unique(liwan_given_id)', 'A charge key is used once.')

    def _process(self, provider_code, payment_data):
        """Check the amount and currency of every notification, not only the first one.

        Stock ``_process`` skips the update only when *this* call moves the transaction to
        ``error``, so a second notification with the same wrong amount (Paymob sends the return
        and the webhook) moved it to ``done``. A transaction already in ``error`` is re-checked
        here with the stock validation, and a rejected payload never reaches the updates. A valid
        notification after a decline still completes, as stock intends (``error -> done``).

        A relay call (``PROCESSED`` in the context) is told which transaction it processed.
        """
        tx = self or self._search_by_reference(provider_code, payment_data)
        if not tx:
            return tx
        if provider_code in self.env['liwan.payments.provider.registry']._liwan_provider_map():
            try:
                tx.lock_for_update(allow_referencing=True)
            except LockError as error:
                # The HTTP transaction can retry; the gateway's controller must not acknowledge a busy row.
                message = 'Gateway settlement is in progress'
                raise ConcurrencyError(message) from error
            tx.invalidate_recordset()
            if tx.state == 'done':
                return tx  # An acknowledged replay; any pending ledger work belongs to the stock retry cron.
        if tx.state == 'error' and tx._liwan_payments_rejects(payment_data):
            return tx
        processed = super(PaymentTransaction, tx)._process(provider_code, payment_data)
        collector = self.env.context.get(PROCESSED)
        if collector is not None:
            collector.items.append(processed)
        return processed

    def _apply_updates(self, payment_data):
        """Ensure Paymob only marks a transaction ``done`` when signed flags prove capture.

        Stock ``payment_paymob`` maps any non-pending ``success=true`` notification to ``done``, which would treat
        an uncaptured authorization, voided or refunded notification as collected funds.
        """
        if (
            self.provider_code == 'paymob'
            and payment_data.get('pending') != 'true'
            and payment_data.get('success') == 'true'
        ):
            is_voided = payment_data.get('is_voided') == 'true'
            is_refunded = payment_data.get('is_refunded') == 'true'
            is_auth = payment_data.get('is_auth') == 'true'
            is_capture = payment_data.get('is_capture') == 'true'
            is_standalone = payment_data.get('is_standalone_payment') == 'true'
            if is_voided or is_refunded:
                self._set_error(self.env._('Paymob transaction is voided or refunded and cannot confirm capture.'))
                return None
            if is_auth and not is_capture:
                if self.provider_id.support_manual_capture:
                    self._set_authorized()
                else:
                    self._set_pending(
                        state_message=self.env._('Paymob transaction is authorized and awaiting capture.'),
                        extra_allowed_states=('error',),
                    )
                return None
            if not (is_capture or is_standalone):
                self._set_error(self.env._('Paymob transaction does not confirm capture.'))
                return None
        return super()._apply_updates(payment_data)

    def _create_payment(self, **extra_create_values):
        """Book the payment on ``_liwan_payment_customer``: the contact may have another customer by now. That of a refund goes to
        the account of the payment it gives back, as its invoice did: the customer's may be another by now. What the caller
        names wins.

        A local workaround over stock Odoo (docs/odoo-update-assessment.md, section 9): stock books a payment on the payer's
        present company. Remove it when ``test_canary_stock_still_books_a_payment_on_the_present_customer`` fails.
        """
        booked = {}
        customer = self._liwan_payment_customer()
        if customer:
            booked['partner_id'] = customer.id
        given_back = self.source_transaction_id.payment_id if self.operation == 'refund' else self.payment_id.browse()
        if given_back.destination_account_id:
            booked['destination_account_id'] = given_back.destination_account_id.id
        return super()._create_payment(**{**booked, **extra_create_values})

    def _liwan_payment_customer(self):
        """The customer that what this transaction settles or gives back is booked on, or an empty partner.

        While no entry names a customer, the one customer of the online orders the money is for does.
        """
        source = self.source_transaction_id
        buyers = (self | source).sale_order_ids.partner_id.commercial_partner_id
        return (
            self.invoice_ids._liwan_customer() or source.invoice_ids._liwan_customer()
            or source.payment_id.move_id._liwan_customer() or (buyers if len(buyers) == 1 else buyers.browse())
        )

    def _liwan_will_be_booked_on(self, customer):
        """Whether the payment of this settled transaction is still to be recorded, and on ``customer``, whoever the payer is.

        Once post-processed or refunded, a transaction without a payment gets none from stock.
        """
        self.ensure_one()
        return (
            self.state == 'done' and not (self.payment_id or self.is_post_processed or self.child_transaction_ids)
            and self._liwan_payment_customer() == customer.commercial_partner_id
        )

    def _post_process(self):
        """A net payment of the statement portal, once recorded, applies the credit it left out to its invoice.

        Only the call that records the payment does, so a repeated post-processing applies nothing again.
        """
        recorded = self.filtered('payment_id')
        super()._post_process()
        for tx in (self - recorded).filtered(lambda tx: tx.payment_id and tx.liwan_statement_credit):
            tx._liwan_apply_statement_credit()

    def _liwan_apply_statement_credit(self):
        """Apply to the invoice at most the credit deducted when this payment started, without ever losing the payment.

        A failure leaves the credit open and the invoice partly paid, for staff to match. A conflict with another
        transaction is no failure: it undoes the whole post-processing, and stock runs it again.
        """
        self.ensure_one()
        invoice = self.invoice_ids
        try:
            with self.env.cr.savepoint():
                # In memory: the link the customer paid from may have been replaced or revoked meanwhile.
                statement = self.env['liwan.payments.statement'].new({
                    'partner_id': invoice._liwan_customer().id, 'company_id': invoice.company_id.root_id.id,
                })
                self.env['liwan.payments.service']._liwan_statement_apply_credit(statement, invoice, self.liwan_statement_credit)
        except (ConcurrencyError, OperationalError):
            raise
        except Exception as error:  # noqa: BLE001 - the payment stays recorded whatever refused the credit
            # The reference and the class only, as for a failed post-processing: a message can name the customer.
            _logger.error(
                'The credit deducted by payment transaction %s was not applied to its invoice (%s); staff can match it',
                self.reference, type(error).__name__,
            )

    def _liwan_payments_rejects(self, payment_data):
        """Whether the stock amount/currency validation rejects ``payment_data`` for this transaction."""
        self.ensure_one()
        rejections = Collector()
        self.with_context(**{REJECTIONS: rejections})._validate_amount(payment_data)
        return bool(rejections.items)

    def _liwan_charge_open(self):
        """Whether the gateway may still change this off-session attempt: a draft, or one ended for 3-D Secure or a key change.

        A payment whose 3-D Secure was demanded is voided before its attempt ends, but the gateway is asked about it
        again for a while, so a capture that still arrives is recorded. An attempt ended by a key change is not asked about,
        but a capture that reaches it anyway is recorded.
        """
        self.ensure_one()
        return self.state == 'draft' or (self.state == 'error' and self.liwan_charge_reason in ('authentication_required', 'key_replaced'))

    def _liwan_charge_fail(self, reason, message):
        """End this off-session charge as an error that carries its stable ``reason``."""
        self.ensure_one()
        self.liwan_charge_reason = reason
        return self._set_error(message)

    def _set_error(self, state_message, extra_allowed_states=()):
        # Record the rejection while _liwan_payments_rejects asks; stock then keeps the state.
        rejections = self.env.context.get(REJECTIONS)
        if rejections is not None:
            rejections.items.append(state_message)
        return super()._set_error(state_message, extra_allowed_states=extra_allowed_states)

    @api.model
    def _liwan_gateway_checkout_domain(self):
        """The open redirect checkouts of every gateway the provider registry offers."""
        codes = list(self.env['liwan.payments.provider.registry']._liwan_provider_map())
        return OPEN_CHECKOUT & Domain('provider_code', 'in', codes)

    @api.model
    def _liwan_cron_reconcile_checkouts(self):
        """Reserve slots for both age groups and lend slots when one runs out of checkouts."""
        if not self.env['liwan.entitlement.service']._liwan_may_act_outward():
            return
        recent_domain, overdue_domain = _inquiry_domains(self._liwan_gateway_checkout_domain(), fields.Datetime.now())
        recent = deque(self.search(recent_domain, order=INQUIRY_ORDER, limit=RECONCILE_BATCH).ids)
        overdue = deque(self.search(overdue_domain, order=INQUIRY_ORDER, limit=RECONCILE_BATCH).ids)
        Cron = self.env['ir.cron']
        time_left = Cron._commit_progress()
        attempted = 0
        while time_left and attempted < RECONCILE_BATCH and (recent or overdue):
            # Interleave the two reserves so a short time budget does not starve overdue work: one
            # overdue inquiry every RECONCILE_OVERDUE_EVERY attempts, the rest from the recent ones.
            if attempted % RECONCILE_OVERDUE_EVERY == 0:
                reserve = overdue or recent
            else:
                reserve = recent or overdue
            queried = self.browse(reserve.popleft())._liwan_reconcile_checkout()
            attempted += queried
            # Do not report a backlog to Odoo: it would rerun the action before its 15-minute cadence.
            time_left = Cron._commit_progress(queried)

    def _liwan_post_process_now(self, lock_timeout_ms=None):
        """Confirm, record and reconcile these settled transactions now, as stock's status poll does.

        This does not depend on the post-processing cron, which stock switches off with the last active
        gateway. A failure undoes the whole recording, the payment entry included; it is logged and handed to that cron,
        switched back on if needed. Stock gives up after four days, ``_liwan_cron_finish_due_invoices`` never does. With
        ``lock_timeout_ms`` a row another transaction holds (the invoice being posted, say) is waited for only that long.
        """
        for tx in self:
            if tx.is_post_processed or tx.state not in ('authorized', 'done'):
                continue
            try:
                with self.env.cr.savepoint():
                    if lock_timeout_ms:
                        self.env.cr.execute('SET LOCAL lock_timeout = %s', [lock_timeout_ms])
                    tx._post_process()
                    if lock_timeout_ms:
                        self.env.cr.execute('RESET lock_timeout')
            except Exception as error:  # noqa: BLE001 - one failed recording must not stop the batch, whatever it was
                # Accounting exceptions can include document or payer details. Keep the reference
                # and the class only: no message and no stack, which either can carry.
                _logger.error(
                    'Post-processing of payment transaction %s failed with %s; the cron will retry it',
                    tx.reference, type(error).__name__,
                )
                tx.provider_id._toggle_post_processing_cron()
                self.env.ref('payment.cron_post_process_payment_tx')._trigger()

    @api.model
    def _liwan_release_earlier_checkouts(self, transactions):
        """Release the gateway checkouts among ``transactions`` a payer could still pay, before a new one starts.

        Each gateway releases its own; a gateway whose checkout page cannot be closed releases nothing.

        :return: whether one of them turned out paid, so the new checkout must not start.
        """
        return False

    def _liwan_checkout_identity(self):
        return GatewayCheckout(
            self.provider_id.id, self.company_id.id, self.provider_code, self.provider_reference, self.reference,
        )

    def _liwan_reconcile_checkout(self):
        """Commit one inquiry's check time, then ask without holding the checkout's row lock."""
        self.ensure_one()
        if not self.env['liwan.entitlement.service']._liwan_may_act_outward():
            return False
        now = fields.Datetime.now()
        recent_domain, overdue_domain = _inquiry_domains(self._liwan_gateway_checkout_domain(), now)
        try:
            with self.env.cr.savepoint():
                if not self.try_lock_for_update(allow_referencing=True):
                    return False
                self.invalidate_recordset()
                if not self.filtered_domain(recent_domain | overdue_domain):
                    return False
                identity = self._liwan_checkout_identity()
                overdue = self.create_date <= now - SETTLE_WINDOW
                self.liwan_gateway_checked_at = now
        except SerializationFailure:
            return False  # A concurrent writer won after our scheduling snapshot.

        Cron = self.env['ir.cron']
        Cron._commit_progress()  # Release the lock before token and inquiry requests.
        try:
            provider = self.env['payment.provider'].browse(identity.provider_id)
            if provider.company_id.id != identity.company_id or provider.code != identity.provider_code:
                reason = 'checkout_changed'
            else:
                data = self._liwan_gateway_inquiry(provider.with_company(identity.company_id), identity)
                Cron._commit_progress()  # End the credentials read snapshot before taking the settlement lock.
                reason = self._liwan_apply_inquiry(identity, data)
        except (UserError, RequestException, ValueError, TypeError, KeyError) as error:
            reason = 'inquiry_failed'
            if not overdue:
                _logger.info('Gateway %s gave no usable answer for transaction %s (%s)',
                             identity.provider_code, identity.reference, type(error).__name__)

        if reason and (overdue or reason in INQUIRY_MISMATCHES):
            _logger.warning('%s', json.dumps({
                'tenant_database': self.env.cr.dbname,
                'company_id': identity.company_id,
                'provider_order_id': identity.provider_reference,
                'transaction_id': self.id,
                'reason_code': reason,
            }))
        return True

    def _liwan_gateway_inquiry(self, provider, identity):
        """Ask the gateway for its own record of the checkout ``identity``; each gateway answers for its code.

        :raise NotImplementedError: for a gateway that offers no inquiry.
        """
        if identity.provider_code != 'paymob':
            raise NotImplementedError(identity.provider_code)
        return provider._send_api_request(
            'POST', PAYMOB_INQUIRY, json={'order_id': int(identity.provider_reference)}, reference=identity.reference,
        )

    def _liwan_apply_inquiry(self, identity, data):
        """Return a safe reason code if the inquiry cannot confirm this checkout."""
        try:
            with self.env.cr.savepoint():
                if not self.try_lock_for_update(allow_referencing=True):
                    return 'settlement_deferred'
                self.invalidate_recordset()
                if self.state == 'done':
                    return None  # A verified callback has already confirmed it.
                if (
                    self._liwan_checkout_identity() != identity
                    or not self.filtered_domain(self._liwan_gateway_checkout_domain())
                ):
                    return 'checkout_changed'
                if self.payment_id:
                    return 'already_posted'
                document_companies = self.invoice_ids.company_id | self.sale_order_ids.company_id
                if document_companies - self.company_id:
                    return 'company_mismatch'
                tx = self.with_company(identity.company_id)
                reason = tx._liwan_settle_inquiry(data)
                if reason:
                    return reason
                if tx.state != 'done':
                    return 'capture_not_confirmed'
                tx._liwan_post_process_now()
        except SerializationFailure:
            return 'settlement_deferred'
        return None

    def _liwan_settle_inquiry(self, data):
        """Process the gateway's own record ``data`` of this checkout when it proves a capture.

        Each gateway settles its own code. Nothing is processed unless the answer names this checkout with its
        exact amount and currency and confirms the capture.

        :return: a reason code when nothing is processed, else ``None``.
        :raise NotImplementedError: for a gateway that offers no inquiry.
        """
        if self.provider_code != 'paymob':
            raise NotImplementedError(self.provider_code)
        reason = self._liwan_paymob_capture_rejection(data)
        if reason:
            return reason
        # Stock normalizes a webhook; pass only the fields necessary to settle an inquiry.
        inquiry_fields = ('id', 'order', 'amount_cents', 'currency', 'success', 'pending', *PAYMOB_CAPTURE_FLAGS)
        normalized = PaymobController._normalize_response({
            key: data[key] for key in inquiry_fields if key in data
        } | {'data': {}}, None)
        self._process('paymob', normalized)
        return None

    def _liwan_paymob_capture_rejection(self, data):
        if not isinstance(data, dict):
            return 'invalid_response'
        order = data.get('order')
        if (
            not isinstance(order, dict)
            or type(data.get('id')) is not int or data['id'] <= 0
            or type(order.get('id')) is not int or order['id'] <= 0
            or not isinstance(order.get('merchant_order_id'), str) or not order['merchant_order_id']
            or type(data.get('success')) is not bool or type(data.get('pending')) is not bool
            or type(data.get('amount_cents')) is not int or data['amount_cents'] < 0
            or not isinstance(data.get('currency'), str) or not data['currency']
            or any(key in data and type(data[key]) is not bool for key in PAYMOB_CAPTURE_FLAGS)
        ):
            return 'invalid_response'
        if str(order['id']) != self.provider_reference or order['merchant_order_id'] != self.reference:
            return 'order_mismatch'
        if data['currency'] != self.currency_id.name:
            return 'currency_mismatch'
        if data['amount_cents'] != payment_utils.to_minor_currency_units(self.amount, self.currency_id):
            return 'amount_mismatch'
        if data['pending']:
            return 'pending'
        if not data['success']:
            return 'not_captured'
        if data.get('is_voided') or data.get('is_refunded'):
            return 'not_captured'
        if data.get('is_auth') and not data.get('is_capture'):
            return 'not_captured'
        if not (data.get('is_capture') or data.get('is_standalone_payment')):
            return 'not_captured'
        return None
