# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging
from contextlib import contextmanager
from datetime import timedelta
from urllib.parse import quote
from uuid import uuid4

from psycopg2.extensions import TRANSACTION_STATUS_IDLE

from odoo import api, fields, models
from odoo.exceptions import LockError
from odoo.fields import Domain

from .payer_service import (
    OPEN_CHECKOUT,
    RECONCILE_BATCH,
    UNRESOLVED_CHARGE,
    awaiting_gateway,
    checkout_open,
)
from .payment_provider import _MOYASAR_CHARGE_CONTEXT, _MOYASAR_CHARGE_TOKEN
from .payment_provider_moyasar import MoyasarError
from .payment_transaction import INQUIRY_ORDER
from .payment_transaction_moyasar import PAYABLE_STATES
from odoo.addons.liwan_payments.const import COMMITTED_KEY, REPLACEMENT_KEY

_logger = logging.getLogger(__name__)

# An off-session attempt this young may still be on its way to the gateway or back: nothing asks about it, and a
# new attempt waits. Longer than the gateway request's own timeout (10 s) by a wide margin.
FRESH_ATTEMPT = timedelta(seconds=120)
# The cron asks the gateway about an open attempt only after this long, so a call that is still working is left alone.
CRON_RESOLVE_AFTER = timedelta(minutes=5)
# How long recording a received payment on its invoice may wait for a row another transaction holds.
POST_PROCESS_LOCK_MS = 5000
# How long, and how often, the cron still asks the gateway about an attempt that ended for 3-D Secure: a payment the gateway
# voided cannot be captured, but a capture that arrives anyway is recorded and flagged (``paid_after_ended``).
ENDED_RESOLVE_FOR = timedelta(days=30)
ENDED_RESOLVE_EVERY = timedelta(hours=1)
# The most open attempts one change of the gateway's secret key looks up at the gateway; the tenant repeats the request, and
# every payment found is settled and committed, and every other overdue attempt looked up is stamped as asked, so a repeat
# looks up the ones never asked first. More open attempts do not refuse the key change: any earlier ask counts (the cron's
# own included), and an attempt beyond the first batch looked up that was asked earlier ends as ``key_replaced`` without a
# lookup; a payment captured for one of those is found only by a person checking the gateway (a documented limit).
KEY_CHANGE_LOOKUP_BATCH = 50
# A refusal with one of these statuses says nothing about the payment: the outcome is unknown, like a server error.
RETRYABLE_STATUSES = (408, 409, 425, 429)
# The states of an answer; ``refused`` means nothing was attempted.
REFUSED_STATE, PAID_STATE, IN_PROGRESS_STATE, FAILED_STATE, UNKNOWN_STATE = (
    'refused', 'paid', 'in_progress', 'failed', 'unknown',
)


def hosted_checkout_open(transactions, now):
    """Whether a hosted checkout among ``transactions`` may still take the payer's money, whatever the gateway.

    It is open for ``OPEN_CHECKOUT`` after it started, in a state the gateway can still pay (a declined Moyasar
    invoice stays payable until it expires, a Paymob order can be captured on a retry), or while it has no answer yet.
    """
    hosted = transactions.filtered(lambda tx: tx.operation == 'online_redirect' and not tx.source_transaction_id)
    return (
        checkout_open(hosted, now - OPEN_CHECKOUT) or awaiting_gateway(hosted, now)
        or any(
            tx.provider_reference and tx.state in PAYABLE_STATES and tx.create_date >= now - OPEN_CHECKOUT
            for tx in hosted
        )
    )


def _result(state, reason=None, transaction_id=None):
    """The answer of a charge: plain values only, never records."""
    return {'state': state, 'reason': reason, 'transaction_id': transaction_id}


class LiwanPaymentsChargeService(models.AbstractModel):
    """Charging a saved card for an invoice without the payer: one transaction per attempt, never two live ones.

    The caller runs on an elevated environment (the gateway's secret key and the transaction model are system-only);
    the cursors below take the caller's user, context and elevation. The work commits on those cursors: a caller that
    created or changed the invoice in its own transaction commits first (the cursors cannot see it otherwise) and reads
    the invoice in a new transaction afterwards (its own snapshot predates the work). Nothing here suspends, cancels or
    notifies anything, and no gateway text, card data, token id or key reaches a log or an answer.
    """

    _inherit = 'liwan.payments.service'

    @api.model
    def _liwan_cards_of(self, partner):
        """The active saved cards of ``partner`` and of its commercial partner in the current company, newest first.

        Read only. A card of a sibling contact, or of a contact that was moved under another company, is not listed.
        """
        partner = partner.with_env(self.env)
        return self._liwan_cards_for(partner | partner.commercial_partner_id, self.env.company)

    @api.model
    def _liwan_cards_for(self, holders, company):
        """The active cards saved for one of the partners ``holders`` in ``company``, newest first, in their environment."""
        tokens = holders.env['payment.token'].search([
            ('partner_id', 'in', holders.ids), ('company_id', '=', company.id),
        ], order='id desc')
        return tokens.filtered(lambda token: token.provider_id._liwan_supports_saved_cards())

    @contextmanager
    def _liwan_charge_env(self, read_committed=True):
        """An environment on a cursor of its own that commits when the block ends, read committed by default.

        Each statement then sees every attempt another call has committed, so what a call reads after it took the
        locks is current. The caller's own transaction never carries a gateway call and never loses the record of
        an attempt by rolling back. The accounting of a payment runs on a cursor with the default isolation instead
        (``read_committed=False``): stock's reconciliation is written for it.
        """
        with self.env.registry.cursor() as cursor:
            if read_committed and cursor.connection.info.transaction_status == TRANSACTION_STATUS_IDLE:
                cursor.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
            yield self.env(cr=cursor)

    @api.model
    def _liwan_charge_gateway(self, provider_id, company_id):
        """The gateway to send a request with, signing with the secret key committed now.

        The key is read on a cursor of its own: the caller's transaction may have begun before a key change and still
        cache the replaced key, which a request must never be signed with.
        """
        self.env.flush_all()
        with self.env.registry.cursor() as cursor:
            key = self.env(cr=cursor)['payment.provider'].browse(provider_id).moyasar_secret_key
        return self.env['payment.provider'].browse(provider_id).with_company(company_id).with_context(**{COMMITTED_KEY: key})

    @api.model
    def _liwan_charge_invoice(self, invoice, token=None):
        """Charge ``invoice`` to a saved card of its customer, now.

        The answer is ``{'state', 'reason', 'transaction_id'}`` (plus ``response_code`` on a decline that names one):
        ``paid``; ``in_progress`` (``in_progress``); ``failed`` (``declined``, ``authentication_required``,
        ``gateway_refused``); ``unknown`` (``unreachable``: the outcome is not known, an attempt stays open and a later
        call or the cron asks the gateway; nothing is charged twice); ``refused``, nothing attempted (``no_card``,
        ``not_supported``, ``not_payable``, ``already_paid``, ``busy``, ``token_other_owner``). A ``failed`` answer
        may also carry ``not_resent`` (an attempt the gateway did not know was not sent again). A failure leaves the
        invoice open and a retry makes a new attempt, but only once every earlier attempt is final: one that waits
        on the gateway (an unknown outcome, a payment still ``initiated``) is asked about and a new one never
        starts beside it; a payment whose 3-D Secure was demanded is voided at the gateway, and the attempt ends
        only when the gateway confirms the payment is failed, voided or refunded. The work commits on cursors of its
        own: commit what you changed on the invoice first, and read the invoice in a new transaction afterwards.

        :param invoice: a posted customer invoice.
        :param token: the card to charge; by default the customer's newest active one. An older open attempt of
            another card is not asked about or sent again for it: the answer is ``in_progress``.
        """
        invoice.ensure_one()
        token_id = token.id if token else None
        self.env.flush_all()
        plan = self._liwan_charge_prepare(invoice.id, token_id)
        if 'result' in plan:
            return plan['result']
        if 'resolve' in plan:
            return self._liwan_charge_resolve(plan['resolve'])
        return self._liwan_charge_send(plan['send'])

    @api.model
    def _liwan_charge_prepare(self, invoice_id, token_id):
        """Step one, with the invoice and the card locked: check, look at earlier attempts, create the one new attempt.

        The first statement of the cursor is the invoice lock, so a second call either finds it locked (``busy``) or
        reads this call's committed attempt.

        :return: ``{'result': answer}``, ``{'resolve': transaction_id}`` of an older open attempt to ask about, or
            ``{'send': what the gateway request needs}``.
        """
        with self._liwan_charge_env() as env:
            move = env['account.move'].browse(invoice_id)
            if not move.exists():
                return {'result': _result(REFUSED_STATE, 'not_payable')}
            try:
                move.lock_for_update(allow_referencing=True)
            except LockError:
                return {'result': _result(REFUSED_STATE, 'busy')}
            move = move.with_company(move.company_id)
            env = move.env
            refusal = self._liwan_charge_invoice_refusal(move)
            if refusal:
                return {'result': refusal}
            token, refusal = self._liwan_charge_card(env, move, token_id)
            if refusal:
                return {'result': _result(REFUSED_STATE, refusal)}
            try:
                token.lock_for_update(allow_referencing=True)
            except LockError:
                return {'result': _result(REFUSED_STATE, 'busy')}
            if not token.provider_id._liwan_payments_hold_shared():
                return {'result': _result(REFUSED_STATE, 'busy')}  # The gateway's keys or mode are being changed.
            if move.currency_id not in token.provider_id._get_supported_currencies():
                return {'result': _result(REFUSED_STATE, 'not_supported')}
            earlier = self._liwan_charge_earlier(env, move, token_id)
            if earlier:
                return earlier
            # A real change of the invoice row: a hosted checkout starting on a repeatable-read snapshot locks this row,
            # and Postgres refuses that lock when the row changed after the snapshot, so it cannot miss the attempt
            # created here. A bare row lock would not do (it changes no row version).
            move._write({})
            return {'send': self._liwan_charge_start(env, move, token)}

    @api.model
    def _liwan_charge_invoice_refusal(self, move):
        """The refusal of an invoice that cannot be charged now, else ``None``."""
        if not move._liwan_is_pay_document():
            return _result(REFUSED_STATE, 'not_payable')
        state = move._liwan_pay_state()
        if state == 'paid':
            return _result(REFUSED_STATE, 'already_paid')
        if state != 'payable':
            return _result(REFUSED_STATE, 'not_payable')
        return None

    @api.model
    def _liwan_charge_card(self, env, move, token_id):
        """``(card, None)`` when the invoice may be charged to it, else ``(None, reason)``.

        A card is eligible when it is active, its gateway takes payments and keeps cards, and it belongs to the invoice's
        company and to the customer the invoice is booked on, or to the invoice's own contact while that contact still
        belongs to that customer (never a sibling contact): a caller can never charge another customer's or company's
        card. An invoice booked on no single customer has no card.
        """
        company = move.company_id
        customer = move._liwan_customer()
        holders = customer | move.partner_id.filtered(lambda contact: contact.commercial_partner_id == customer)
        if not token_id:
            cards = self._liwan_cards_for(holders, company).filtered(
                lambda card: card.provider_id._liwan_takes_payments(),
            )
            return (cards[:1], None) if cards else (None, 'no_card')
        card = env['payment.token'].browse(token_id).exists()
        if not card or not card.active or not card.provider_id._liwan_takes_payments():
            return None, 'no_card'
        if not card.provider_id._liwan_supports_saved_cards():
            return None, 'not_supported'
        if card.company_id != company or card.partner_id not in holders:
            return None, 'token_other_owner'
        return card, None

    @api.model
    def _liwan_charge_earlier(self, env, move, token_id):
        """What the invoice's earlier attempts decide: a plan to return, or ``None`` to charge anew.

        A hosted checkout of the invoice that is open, or has no answer yet, blocks the charge as well: the payer
        may be paying it now. An open attempt of another card than the one the caller named is left alone
        (``in_progress``): it is only ever sent again for its own card.
        """
        attempts = env['payment.transaction'].search([
            ('operation', '=', 'offline'), ('source_transaction_id', '=', False), ('invoice_ids', 'in', move.ids),
        ], order='id')
        recorded = attempts.filtered(lambda tx: tx.state == 'done' and tx.is_post_processed)
        if recorded:
            return {'result': _result(REFUSED_STATE, 'already_paid', recorded[0].id)}
        open_ = attempts.filtered(lambda tx: tx.state in ('done', 'authorized', 'pending'))
        if open_:
            return {'result': _result(IN_PROGRESS_STATE, 'in_progress', open_[0].id)}
        replaced = attempts.filtered(lambda tx: tx.liwan_charge_reason == 'key_replaced')
        if replaced:
            # The gateway's key was replaced while this attempt was unknown: it may have been captured, and nothing
            # asks about it any more. A person checks Moyasar before anything is charged again.
            return {'result': _result(UNKNOWN_STATE, 'key_replaced', replaced[0].id)}
        now = fields.Datetime.now()
        if self._liwan_charge_payment_on_its_way(env, move, now):
            return {'result': _result(IN_PROGRESS_STATE, 'in_progress')}
        drafts = attempts.filtered(lambda tx: tx.state == 'draft')
        fresh = drafts.filtered(lambda tx: tx.create_date >= now - FRESH_ATTEMPT)
        if fresh:
            return {'result': _result(IN_PROGRESS_STATE, 'in_progress', fresh[0].id)}
        if drafts and token_id and drafts[0].token_id.id != token_id:
            return {'result': _result(IN_PROGRESS_STATE, 'in_progress', drafts[0].id)}
        if drafts:
            return {'resolve': drafts[0].id}
        return None

    @api.model
    def _liwan_charge_payment_on_its_way(self, env, move, now):
        """Whether another payment of the invoice is on its way or its hosted checkout may still be paid."""
        return (
            env['liwan.payments.payer']._liwan_status(move) == 'processing'
            or hosted_checkout_open(move.transaction_ids, now)
        )

    @api.model
    def _liwan_charge_start(self, env, move, token):
        """Create the one new attempt and the gateway request it needs; the cursor commits it before anything is sent."""
        link = move._liwan_pay_link()
        provider = token.provider_id
        Transaction = env['payment.transaction']
        tx = Transaction.create({
            'provider_id': provider.id,
            'payment_method_id': token.payment_method_id.id,
            'token_id': token.id,
            'reference': Transaction._compute_reference(provider.code, **link),
            'amount': move._liwan_pay_amount(),
            'currency_id': move.currency_id.id,
            'partner_id': move.partner_id.id,
            'operation': 'offline',
            'liwan_given_id': str(uuid4()),
            **link,
        })
        return self._liwan_charge_request(tx)

    @api.model
    def _liwan_charge_request(self, tx):
        """The gateway request of an attempt, always the same one (same key, amount, currency and card), or ``None``
        when its card is gone, archived or its gateway takes no payments any more."""
        token = tx.token_id
        provider = token.provider_id
        if not token.active or not provider._liwan_takes_payments() or not provider._liwan_supports_saved_cards():
            return None
        return {
            'transaction_id': tx.id,
            'provider_id': provider.id,
            'company_id': tx.company_id.id,
            'reference': tx.reference,
            'payload': tx._liwan_moyasar_charge_payload(token.provider_ref, tx._liwan_moyasar_return_url()),
        }

    @api.model
    def _liwan_charge_send(self, plan, confirm=False):
        """Step two: the one gateway request, with no database lock held; step three records what came back.

        A refusal (HTTP 4xx, but 408, 409, 425 and 429) ends the attempt, after a confirming ask by the key when
        ``confirm`` is set (a request sent again: the original may have landed). No answer, any transport failure,
        an HTTP 5xx, those statuses or a body that cannot be read leave the outcome unknown: the attempt stays open
        and is asked about; it is sent again only with the same key, when the gateway answers that it has no such
        payment.
        """
        provider = self._liwan_charge_gateway(plan['provider_id'], plan['company_id'])
        try:
            payment = provider._liwan_moyasar_create_payment(plan['payload'], plan['reference'])
        except MoyasarError as error:
            if error.status is None or not 400 <= error.status < 500 or error.status in RETRYABLE_STATUSES:
                return self._liwan_charge_finish(plan['transaction_id'], first=True)
            if confirm:
                return self._liwan_charge_confirm(plan)
            return self._liwan_charge_finish(plan['transaction_id'], refusal='gateway_refused', first=True)
        return self._liwan_charge_finish(plan['transaction_id'], payment=payment, first=True)

    @api.model
    def _liwan_charge_confirm(self, plan):
        """Ask the gateway by the key what a refused resend left behind: a payment found is settled, none ends the attempt."""
        provider = self._liwan_charge_gateway(plan['provider_id'], plan['company_id'])
        try:
            payment = provider._liwan_moyasar_fetch_payment(plan['payload']['given_id'])
        except MoyasarError as error:
            if error.status == 404:
                return self._liwan_charge_finish(plan['transaction_id'], refusal='gateway_refused')
            return _result(UNKNOWN_STATE, 'unreachable', plan['transaction_id'])
        return self._liwan_charge_finish(plan['transaction_id'], payment=payment, first=True)

    @api.model
    def _liwan_charge_finish(self, transaction_id, payment=None, refusal=None, first=False, ended_reason=None):
        """Step three: settle the open attempt from the gateway's answer, then record the payment; report it.

        The settlement runs on a read-committed cursor that commits; recording the payment on its invoice runs on a
        second cursor with the default isolation, after the attempt's row is locked there. An attempt another call or
        the cron already settled is only reported. An answer that is not this attempt's payment settles nothing.
        ``first`` says the answer is the one to the request this call just sent. A payment received but not recorded
        yet (the recording failed, the stock cron retries it) answers ``in_progress``, not ``paid``. An answer that
        demands 3-D Secure (``authentication_required`` hint) is followed by ``_liwan_charge_close``; ``ended_reason``
        is that closing's own call, which ends the attempt when the gateway proves the payment final.
        """
        with self._liwan_charge_env() as env:
            tx = env['payment.transaction'].browse(transaction_id)
            try:
                tx.lock_for_update(allow_referencing=True)
            except LockError:
                return _result(IN_PROGRESS_STATE, 'in_progress', transaction_id)
            answered = False
            if tx._liwan_charge_open():
                if refusal:
                    if tx.state == 'draft':  # An ended attempt keeps its reason: a refusal must not reopen its invoice.
                        tx._liwan_charge_fail(refusal, env._("The gateway refused the charge."))
                elif payment is not None:
                    answered = tx._liwan_moyasar_settle_charge(payment, ended_reason)
            result = self._liwan_charge_report(tx, first, answered)
            if result['reason'] == 'declined' and payment is not None:
                code = tx._liwan_moyasar_decline_code(payment)
                if code:
                    result['response_code'] = code
            unrecorded = tx.state == 'done' and not tx.is_post_processed
            demanded = tx.state == 'draft' and tx.liwan_charge_reason == 'authentication_required' and not ended_reason
        if unrecorded:
            with self._liwan_charge_env(read_committed=False) as env:
                tx = env['payment.transaction'].browse(transaction_id)
                if tx.try_lock_for_update(allow_referencing=True):
                    tx._liwan_post_process_now(lock_timeout_ms=POST_PROCESS_LOCK_MS)
                    result = {**result, **self._liwan_charge_report(tx)}
        if demanded:
            return self._liwan_charge_close(transaction_id) or result
        return result

    @api.model
    def _liwan_charge_close(self, transaction_id):
        """Void a payment that demands 3-D Secure, then end its attempt only once the gateway confirms it is final.

        Nobody is there to pass the bank's check, and a payment left ``initiated`` could still be captured later, so
        the attempt (which blocks the payer's other ways to pay) ends only when a fresh ``GET /payments/{given_id}``
        says the payment is failed, voided, refunded or expired. The void's own answer is not trusted and its failure
        is only logged: the ask decides. A payment found paid is settled as paid. One still ``initiated``, or an ask
        that fails, leaves the attempt open (``authentication_required`` hint): the cron tries again and no new
        attempt starts beside it.

        :return: the answer once the attempt ended or was paid, else ``None``.
        """
        if not self.env['liwan.entitlement.service']._liwan_may_act_outward():
            return None
        with self._liwan_charge_env() as env:
            tx = env['payment.transaction'].browse(transaction_id)
            provider_id, company_id, given_id = tx.provider_id.id, tx.company_id.id, tx.liwan_given_id
        provider = self._liwan_charge_gateway(provider_id, company_id)
        try:
            provider._liwan_moyasar_void_payment(given_id)
        except MoyasarError as error:
            _logger.warning('Voiding the payment of transaction %s failed (HTTP %s).', transaction_id, error.status)
        try:
            payment = provider._liwan_moyasar_fetch_payment(given_id)
        except MoyasarError:
            return None
        if isinstance(payment, dict) and payment.get('status') == 'initiated':
            return None
        return self._liwan_charge_finish(transaction_id, payment=payment, ended_reason='authentication_required')

    @api.model
    def _liwan_charge_report(self, tx, first=False, answered=False):
        """The answer for an attempt in its present state.

        A payment that waits for 3-D Secure is reported as ``authentication_required`` once, to the call whose request
        got that answer (``first``); it is not final, so every later call finds it ``in_progress``. So is a payment
        the gateway holds ``initiated`` without asking for 3-D Secure (``answered``).
        """
        if tx.state == 'draft' and tx.liwan_charge_reason == 'authentication_required':
            if first:
                return _result(FAILED_STATE, 'authentication_required', tx.id)
            return _result(IN_PROGRESS_STATE, 'in_progress', tx.id)
        if tx.state == 'done':
            if tx.is_post_processed:
                return _result(PAID_STATE, None, tx.id)
            return _result(IN_PROGRESS_STATE, 'in_progress', tx.id)
        if tx.state in ('pending', 'authorized') or (tx.state == 'draft' and answered):
            return _result(IN_PROGRESS_STATE, 'in_progress', tx.id)
        if tx.state == 'error' and tx.liwan_charge_reason == 'key_replaced':
            return _result(UNKNOWN_STATE, 'key_replaced', tx.id)
        if tx.state in ('error', 'cancel'):
            return _result(FAILED_STATE, tx.liwan_charge_reason or 'gateway_refused', tx.id)
        return _result(UNKNOWN_STATE, 'unreachable', tx.id)

    @api.model
    def _liwan_charge_resolve(self, transaction_id):
        """Ask the gateway what became of an open attempt, by its idempotency key, and settle it.

        Resolves are serialized: under the attempt's row lock, one asked about less than ``FRESH_ATTEMPT`` ago is
        skipped (``in_progress``) and the ask is stamped before the request. A gateway that has no such payment (404)
        proves nothing: the request may be on its way, so it is sent again with the same key (``_liwan_charge_resend``).
        An attempt ended for 3-D Secure is asked about too, to record a capture that still arrives.
        """
        if not self.env['payment.provider']._liwan_payments_may_inquire_outcome():
            return _result(UNKNOWN_STATE, 'unreachable', transaction_id)
        with self._liwan_charge_env() as env:
            tx = env['payment.transaction'].browse(transaction_id).exists()
            if not tx:
                return _result(REFUSED_STATE, 'not_supported', transaction_id)
            try:
                tx.lock_for_update(allow_referencing=True)
            except LockError:
                return _result(IN_PROGRESS_STATE, 'in_progress', transaction_id)
            if (tx.operation != 'offline' or tx.source_transaction_id
                    or tx.provider_code != 'moyasar' or not tx.liwan_given_id):
                return _result(REFUSED_STATE, 'not_supported', transaction_id)
            if not tx._liwan_charge_open() or tx.liwan_charge_reason == 'key_replaced':
                return self._liwan_charge_report(tx)
            now = fields.Datetime.now()
            if self._liwan_charge_asked_lately(tx, now):
                return _result(IN_PROGRESS_STATE, 'in_progress', transaction_id)
            tx.liwan_gateway_checked_at = now
            provider_id, company_id, given_id = tx.provider_id.id, tx.company_id.id, tx.liwan_given_id
            scope = (_MOYASAR_CHARGE_TOKEN, provider_id, f'/payments/{quote(given_id, safe="")}')
        provider = self._liwan_charge_gateway(provider_id, company_id).with_context(**{_MOYASAR_CHARGE_CONTEXT: scope})
        try:
            payment = provider._liwan_moyasar_fetch_payment(given_id)
        except MoyasarError as error:
            if error.status != 404:
                return _result(UNKNOWN_STATE, 'unreachable', transaction_id)
            return self._liwan_charge_resend(transaction_id)
        return self._liwan_charge_finish(transaction_id, payment=payment)

    @api.model
    def _liwan_charge_resend(self, transaction_id):
        """Send an attempt the gateway does not know again, with the same key, only if it is still allowed.

        The invoice and then the attempt are locked, and everything that made the first request lawful is checked
        again: the attempt is still open and younger than ``UNRESOLVED_CHARGE``, the invoice is still payable for
        the same amount and currency, the card is still active and the invoice's, and no other payment of the invoice
        is on its way or open on a hosted page. Otherwise the attempt ends as ``not_resent`` and nothing is sent.
        """
        if not self.env['liwan.entitlement.service']._liwan_may_act_outward():
            return _result(UNKNOWN_STATE, 'unreachable', transaction_id)
        with self._liwan_charge_env() as env:
            tx = env['payment.transaction'].browse(transaction_id)
            move = env['account.move'].browse(tx.invoice_ids.ids[:1])
            try:
                move.lock_for_update(allow_referencing=True)
                tx.lock_for_update(allow_referencing=True)
            except LockError:
                return _result(IN_PROGRESS_STATE, 'in_progress', transaction_id)
            if tx.state != 'draft':
                return self._liwan_charge_report(tx)
            plan = self._liwan_charge_resendable(env, move.with_company(move.company_id), tx)
            if plan is None:
                tx._liwan_charge_fail('not_resent', env._("The charge was not sent again: the invoice or the card changed."))
                return self._liwan_charge_report(tx)
        return self._liwan_charge_send(plan, confirm=True)

    @api.model
    def _liwan_charge_resendable(self, env, move, tx):
        """The request to send again, or ``None`` when the invoice, the card or the time no longer allow it."""
        now = fields.Datetime.now()
        if (
            not move or tx.create_date < now - UNRESOLVED_CHARGE
            or self._liwan_charge_invoice_refusal(move)
            or move.currency_id != tx.currency_id or move.currency_id.compare_amounts(move._liwan_pay_amount(), tx.amount)
            or self._liwan_charge_payment_on_its_way(env, move, now)
        ):
            return None
        card, refusal = self._liwan_charge_card(env, move, tx.token_id.id)
        if refusal or card != tx.token_id:
            return None
        return self._liwan_charge_request(tx)

    @api.model
    def _liwan_charge_open_attempts(self, provider):
        """``[(transaction id, whether it is older than UNRESOLVED_CHARGE)]`` of the open attempts of ``provider``.

        Never-asked attempts come first, then the longest unasked, so repeated requests progress through them. Read on
        a cursor of its own, so an attempt another call committed shows.
        """
        self.env.flush_all()
        now = fields.Datetime.now()
        with self._liwan_charge_env() as env:
            attempts = env['payment.transaction'].search([
                ('provider_id', '=', provider.id), ('operation', '=', 'offline'), ('state', '=', 'draft'),
                ('liwan_given_id', '!=', False),
            ], order=INQUIRY_ORDER)
            return [(tx.id, tx.create_date < now - UNRESOLVED_CHARGE) for tx in attempts]

    @api.model
    def _liwan_charge_asked_lately(self, tx, now):
        """Whether the gateway was asked about ``tx`` less than ``FRESH_ATTEMPT`` ago: a call is still working on it."""
        return bool(tx.liwan_gateway_checked_at and tx.liwan_gateway_checked_at >= now - FRESH_ATTEMPT)

    @api.model
    def _liwan_charge_clear_for_key_change(self, attempts, replacement_key):
        """Decide, before the gateway's secret key is replaced, what becomes of its open ``attempts``; nothing is ended here.

        At most ``KEY_CHANGE_LOOKUP_BATCH`` attempts (``_liwan_charge_open_attempts``, never-asked first) are looked up by
        their key, with the key in force and, when the gateway refuses that key (401 or 403), with ``replacement_key``
        (which the caller has had the gateway accept). Only a definite answer, the payment itself, settles an attempt, on
        a cursor that commits at once. A "no such payment" or any failure settles nothing: it is never taken for "never
        sent" (the replacement key may belong to another account), and nothing is sent again. An attempt still open
        after a day, and not asked about a moment ago, may end as ``key_replaced`` (the invoice's charges then answer
        ``unknown``, ``_liwan_charge_earlier``); it is returned for the caller to end together with the key write
        (``_liwan_charge_end_for_key_change``), never here, so a later refusal leaves it open. One beyond the batch that
        was asked about earlier (``liwan_gateway_checked_at``, older than ``FRESH_ATTEMPT``; any earlier ask counts, the
        cron's own included, which stamps it in ``_liwan_charge_resolve`` before every ask, even one refused for the key)
        may end as ``key_replaced`` without a new lookup, so a payment captured for it is found only by a person checking
        the gateway (a documented limit). When the request is refused anyway (an attempt still waits), the overdue attempts looked
        up now are stamped, on a cursor that commits at once, so the repeat does not count them as unasked: the key write
        never follows a stamp of its own request, whose row lock a stamp made after the request's snapshot would fail.

        :return: ``(waiting, endable)``: how many attempts still wait for the gateway's answer (younger than a day, asked
            about a moment ago, or beyond the batch and never asked), and ``[(transaction id, the payment found or
            None)]`` to end.
        """
        waiting = 0
        endable = []
        looked_up_overdue = []
        lookups_left = KEY_CHANGE_LOOKUP_BATCH
        for transaction_id, overdue in attempts:
            asked = self._liwan_charge_ask_for_key_change(transaction_id, replacement_key, lookups_left > 0)
            if asked is None:
                continue
            payment, waits, looked_up = asked
            lookups_left -= looked_up
            if waits is None:
                continue
            if overdue and not waits:
                endable.append((transaction_id, payment))
                if looked_up:
                    looked_up_overdue.append(transaction_id)
            else:
                waiting += 1
        if waiting:
            self._liwan_charge_stamp_asked(looked_up_overdue)
        return waiting, endable

    @api.model
    def _liwan_charge_ask_for_key_change(self, transaction_id, replacement_key, lookup):
        """Look an attempt up by its key (when ``lookup`` allows it) and settle what is found.

        :return: ``None`` once the attempt is no longer a draft, else ``(payment, waits, looked_up)``: the payment
            found (``None`` when the gateway gave none or none was asked), whether the attempt still waits for an
            answer (asked about a moment ago, or beyond the batch and never asked; ``None`` when the lookup settled it)
            and whether the gateway was asked now. An attempt beyond the batch that an earlier request asked about
            does not wait.
        """
        with self._liwan_charge_env() as env:
            tx = env['payment.transaction'].browse(transaction_id)
            if tx.state != 'draft':
                return None
            if self._liwan_charge_asked_lately(tx, fields.Datetime.now()):
                return None, True, False
            if not lookup:
                return None, not tx.liwan_gateway_checked_at, False
            provider_id, company_id, given_id = tx.provider_id.id, tx.company_id.id, tx.liwan_given_id
        gateway = self._liwan_charge_gateway(provider_id, company_id).with_context(**{REPLACEMENT_KEY: replacement_key})
        try:
            payment = gateway._liwan_moyasar_fetch_payment(given_id)
        except MoyasarError as error:
            _logger.info('Transaction %s stays open before a key change (HTTP %s).', transaction_id, error.status)
            payment = None
        else:
            self._liwan_charge_finish(transaction_id, payment=payment)
        with self._liwan_charge_env() as env:
            if env['payment.transaction'].browse(transaction_id).state != 'draft':
                return None, None, True
        return payment, False, True

    @api.model
    def _liwan_charge_stamp_asked(self, transaction_ids):
        """Record, on a cursor that commits at once, that the gateway was asked about these open attempts just now."""
        if not transaction_ids:
            return
        with self._liwan_charge_env() as env:
            asked = env['payment.transaction'].browse(transaction_ids).filtered(lambda tx: tx.state == 'draft')
            asked.liwan_gateway_checked_at = fields.Datetime.now()

    @api.model
    def _liwan_charge_end_for_key_change(self, endable, provider):
        """End the attempts ``_liwan_charge_clear_for_key_change`` left open past a day as ``key_replaced``.

        It runs on the caller's own cursor, right before the key is written, so the endings commit or roll back with
        the key. Each attempt is locked first and judged again there: a payment found by the lookup is settled under
        that lock (a lookup whose settlement found the row locked is not lost), one asked about a moment ago waits,
        and a locked row is left alone. Nothing is ended for an attempt that is no longer a draft, nor for an id that is
        not an off-session attempt of ``provider``. A payment settled as paid is handed to the post-processing cron,
        which records it even when the gateway is switched off with this change.

        :param endable: ``[(transaction id, payment found or None)]``.
        :param provider: the gateway whose key changes.
        :return: how many attempts could not be ended because they are locked or were asked about a moment ago.
        """
        now = fields.Datetime.now()
        blocked = 0
        settled = False
        for transaction_id, payment in endable:
            tx = self.env['payment.transaction'].browse(transaction_id).exists()
            if not tx or tx.operation != 'offline' or tx.provider_id != provider or not tx.liwan_given_id:
                continue
            try:
                tx.lock_for_update(allow_referencing=True)
            except LockError:
                blocked += 1
                continue
            if tx.state != 'draft':
                continue
            if self._liwan_charge_asked_lately(tx, now):
                blocked += 1
                continue
            if payment is not None:
                tx._liwan_moyasar_settle_charge(payment)
            if tx.state == 'draft':
                tx._liwan_charge_fail('key_replaced', self.env._("The gateway's key was replaced before the charge was resolved."))
            settled = settled or (tx.state == 'done' and not tx.is_post_processed)
        if settled:
            cron = self.env.ref('payment.cron_post_process_payment_tx')
            if not cron.active:  # Writing ``active`` fails while the stock cron is executing; the trigger still fires.
                self.env['payment.provider']._toggle_post_processing_cron()
            cron._trigger()
        return blocked

    @api.model
    def _liwan_cron_resolve_card_charges(self):
        """Ask the gateway about off-session attempts left open (an answer lost, a call that died, a payment that is
        still ``initiated``), longest unasked first, and, hourly for 30 days, about attempts ended for 3-D Secure."""
        if not self.env['payment.provider']._liwan_payments_may_inquire_outcome():
            return
        now = fields.Datetime.now()
        open_attempts = self.env['payment.transaction'].search(Domain([
            ('operation', '=', 'offline'), ('source_transaction_id', '=', False), ('liwan_given_id', '!=', False),
        ]) & (
            Domain([('state', '=', 'draft'), ('create_date', '<=', now - CRON_RESOLVE_AFTER)])
            | Domain([
                ('state', '=', 'error'), ('liwan_charge_reason', '=', 'authentication_required'),
                ('create_date', '>=', now - ENDED_RESOLVE_FOR),
            ]) & (
                Domain('liwan_gateway_checked_at', '=', False)
                | Domain('liwan_gateway_checked_at', '<=', now - ENDED_RESOLVE_EVERY)
            )
        ), order=INQUIRY_ORDER, limit=RECONCILE_BATCH)
        Cron = self.env['ir.cron']
        time_left = Cron._commit_progress()
        for transaction_id in open_attempts.ids:
            if not time_left:
                break
            result = self._liwan_charge_resolve(transaction_id)
            if result['state'] == PAID_STATE:
                _logger.info('Off-session charge of transaction %s settled by the cron: paid.', transaction_id)
            time_left = Cron._commit_progress(1)
