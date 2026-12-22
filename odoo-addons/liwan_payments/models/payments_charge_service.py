# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging
from contextlib import contextmanager
from datetime import timedelta
from uuid import uuid4

from psycopg2.extensions import TRANSACTION_STATUS_IDLE

from odoo import api, fields, models
from odoo.exceptions import LockError

from .payer_service import (
    OPEN_CHECKOUT,
    RECONCILE_BATCH,
    awaiting_gateway,
    checkout_open,
)
from .payment_provider_moyasar import MoyasarError
from .payment_transaction import INQUIRY_ORDER

_logger = logging.getLogger(__name__)

# An off-session attempt this young may still be on its way to the gateway or back: nothing asks about it, and a
# new attempt waits. Longer than the gateway request's own timeout (10 s) by a wide margin.
FRESH_ATTEMPT = timedelta(seconds=120)
# The cron asks the gateway about an open attempt only after this long, so a call that is still working is left alone.
CRON_RESOLVE_AFTER = timedelta(minutes=5)
# How long recording a received payment on its invoice may wait for a row another transaction holds.
POST_PROCESS_LOCK_MS = 5000
# A call settles at most this many older open attempts before it gives up and answers ``in_progress``.
MAX_RESOLVES = 3
# A refusal with one of these statuses says nothing about the payment: the outcome is unknown, like a server error.
RETRYABLE_STATUSES = (408, 425, 429)
# The states of an answer; ``refused`` means nothing was attempted.
REFUSED_STATE, PAID_STATE, IN_PROGRESS_STATE, FAILED_STATE, UNKNOWN_STATE = (
    'refused', 'paid', 'in_progress', 'failed', 'unknown',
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
        return self._liwan_cards_for(self.env, partner, self.env.company)

    @api.model
    def _liwan_cards_for(self, env, partner, company):
        tokens = env['payment.token'].search([
            ('partner_id', 'in', (partner | partner.commercial_partner_id).ids), ('company_id', '=', company.id),
        ], order='id desc')
        return tokens.filtered(lambda token: token.provider_id._liwan_supports_saved_cards())

    @contextmanager
    def _liwan_charge_env(self):
        """An environment on a cursor of its own that commits when the block ends, read committed.

        Each statement then sees every attempt another call has committed, so what a call reads after it took the
        locks is current. The caller's own transaction never carries a gateway call and never loses the record of
        an attempt by rolling back.
        """
        with self.env.registry.cursor() as cursor:
            if cursor.connection.info.transaction_status == TRANSACTION_STATUS_IDLE:
                cursor.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
            yield self.env(cr=cursor)

    @api.model
    def _liwan_charge_invoice(self, invoice, token=None):
        """Charge ``invoice`` to a saved card of its customer, now.

        The answer is ``{'state', 'reason', 'transaction_id'}`` (plus ``response_code`` on a decline that names one):
        ``paid``; ``in_progress`` (``in_progress``); ``failed`` (``declined``, ``authentication_required``,
        ``gateway_refused``); ``unknown`` (``unreachable``: the outcome is not known, an attempt stays open and a later
        call or the cron asks the gateway; nothing is charged twice); ``refused``, nothing attempted (``no_card``,
        ``not_supported``, ``not_payable``, ``already_paid``, ``busy``, ``token_other_owner``). A failure leaves the
        invoice open and a retry makes a new attempt. The work commits on cursors of its own: commit what you changed
        on the invoice first, and read the invoice in a new transaction afterwards.

        :param invoice: a posted customer invoice.
        :param token: the card to charge; by default the customer's newest active one.
        """
        invoice.ensure_one()
        token_id = token.id if token else None
        self.env.flush_all()
        for _attempt in range(MAX_RESOLVES + 1):
            plan = self._liwan_charge_prepare(invoice.id, token_id)
            if 'result' in plan:
                return plan['result']
            if 'resolve' in plan:
                result = self._liwan_charge_resolve(plan['resolve'])
                if result is not None:
                    return result
                continue  # The older attempt never reached the gateway: look again, then charge anew.
            return self._liwan_charge_send(plan['send'])
        return _result(IN_PROGRESS_STATE, 'in_progress')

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
            if move.currency_id not in token.provider_id._get_supported_currencies():
                return {'result': _result(REFUSED_STATE, 'not_supported')}
            earlier = self._liwan_charge_earlier(env, move)
            if earlier:
                return earlier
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

        A card is eligible when it is active, its gateway is live and keeps cards, and it belongs to the invoice's
        company and to the invoice's partner or that partner's commercial partner (never a sibling contact, nor a
        contact later moved elsewhere): a caller can never charge another customer's or company's card.
        """
        company = move.company_id
        if not token_id:
            cards = self._liwan_cards_for(env, move.partner_id, company).filtered(
                lambda card: card.provider_id.state == 'enabled',
            )
            return (cards[:1], None) if cards else (None, 'no_card')
        card = env['payment.token'].browse(token_id).exists()
        if not card or not card.active or card.provider_id.state != 'enabled':
            return None, 'no_card'
        if not card.provider_id._liwan_supports_saved_cards():
            return None, 'not_supported'
        if card.company_id != company or card.partner_id not in move.partner_id | move.partner_id.commercial_partner_id:
            return None, 'token_other_owner'
        return card, None

    @api.model
    def _liwan_charge_earlier(self, env, move):
        """What the invoice's earlier attempts decide: a plan to return, or ``None`` to charge anew.

        A hosted checkout of the invoice that is open, or has no answer yet, blocks the charge as well: the payer
        may be paying it now.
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
        now = fields.Datetime.now()
        hosted = move.transaction_ids.filtered(lambda tx: tx.operation != 'offline')
        if (
            env['liwan.payments.payer']._liwan_status(move) == 'processing'
            or checkout_open(hosted, now - OPEN_CHECKOUT) or awaiting_gateway(hosted, now)
        ):
            return {'result': _result(IN_PROGRESS_STATE, 'in_progress')}
        drafts = attempts.filtered(lambda tx: tx.state == 'draft')
        fresh = drafts.filtered(lambda tx: tx.create_date >= now - FRESH_ATTEMPT)
        if fresh:
            return {'result': _result(IN_PROGRESS_STATE, 'in_progress', fresh[0].id)}
        if drafts:
            return {'resolve': drafts[0].id}
        return None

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
        when its card is gone, archived or its gateway no longer live."""
        token = tx.token_id
        provider = token.provider_id
        if not token.active or provider.state != 'enabled' or not provider._liwan_supports_saved_cards():
            return None
        return {
            'transaction_id': tx.id,
            'provider_id': provider.id,
            'company_id': tx.company_id.id,
            'reference': tx.reference,
            'payload': tx._liwan_moyasar_charge_payload(token.provider_ref, tx._liwan_moyasar_return_url()),
        }

    @api.model
    def _liwan_charge_send(self, plan):
        """Step two: the one gateway request, with no database lock held; step three records what came back.

        A refusal (HTTP 4xx, but 408, 425 and 429) ends the attempt. No answer, an HTTP 5xx, those three statuses or a
        body that cannot be read leave the outcome unknown: the attempt stays open and is asked about; it is sent again
        only with the same key, when the gateway answers that it has no such payment.
        """
        provider = self.env['payment.provider'].browse(plan['provider_id']).with_company(plan['company_id'])
        try:
            payment = provider._liwan_moyasar_create_payment(plan['payload'], plan['reference'])
        except MoyasarError as error:
            refused = error.status is not None and 400 <= error.status < 500 and error.status not in RETRYABLE_STATUSES
            return self._liwan_charge_finish(
                plan['transaction_id'], refusal='gateway_refused' if refused else None, first=True,
            )
        except ValueError:
            return self._liwan_charge_finish(plan['transaction_id'], first=True)
        return self._liwan_charge_finish(plan['transaction_id'], payment=payment, first=True)

    @api.model
    def _liwan_charge_finish(self, transaction_id, payment=None, refusal=None, first=False):
        """Step three, on a cursor of its own: settle the open attempt from the gateway's answer, and report it.

        An attempt another call or the cron already settled is only reported. An answer that is not this attempt's
        payment settles nothing. ``first`` says the answer is the one to the request this call just sent.
        """
        with self._liwan_charge_env() as env:
            tx = env['payment.transaction'].browse(transaction_id)
            try:
                tx.lock_for_update(allow_referencing=True)
            except LockError:
                return _result(IN_PROGRESS_STATE, 'in_progress', transaction_id)
            if tx.state == 'draft':
                if refusal:
                    tx._liwan_charge_fail(refusal, env._("The gateway refused the charge."))
                elif payment is not None:
                    tx._liwan_moyasar_settle_charge(payment)
                    if tx.state == 'done':
                        tx._liwan_post_process_now(lock_timeout_ms=POST_PROCESS_LOCK_MS)
            result = self._liwan_charge_report(tx, first)
            if result['reason'] == 'declined' and payment is not None:
                code = tx._liwan_moyasar_decline_code(payment)
                if code:
                    result['response_code'] = code
            return result

    @api.model
    def _liwan_charge_report(self, tx, first=False):
        """The answer for an attempt in its present state.

        A payment that waits for 3-D Secure is reported as ``authentication_required`` once, to the call whose request
        got that answer (``first``); it is not final, so every later call finds it ``in_progress``.
        """
        if tx.state == 'draft' and tx.liwan_charge_reason == 'authentication_required':
            if first:
                return _result(FAILED_STATE, 'authentication_required', tx.id)
            return _result(IN_PROGRESS_STATE, 'in_progress', tx.id)
        if tx.state == 'done':
            return _result(PAID_STATE, None, tx.id)
        if tx.state in ('pending', 'authorized'):
            return _result(IN_PROGRESS_STATE, 'in_progress', tx.id)
        if tx.state in ('error', 'cancel'):
            return _result(FAILED_STATE, tx.liwan_charge_reason or 'gateway_refused', tx.id)
        return _result(UNKNOWN_STATE, 'unreachable', tx.id)

    @api.model
    def _liwan_charge_resolve(self, transaction_id):
        """Ask the gateway what became of an open attempt, by its idempotency key, and settle it.

        A gateway that has no such payment (404) proves nothing: the request may be on its way, so the same request is
        sent again with the same key and the gateway answers the first result if the original landed, else processes it
        once. When the card is gone the attempt ends as ``gateway_refused``.

        :return: the answer for the attempt, or ``None`` when it ended as ``authentication_required`` (a payment that
            stayed ``initiated`` past ``UNRESOLVED_CHARGE``) and a new attempt may start.
        """
        with self._liwan_charge_env() as env:
            tx = env['payment.transaction'].browse(transaction_id)
            if tx.state != 'draft' or not tx.liwan_given_id:
                return self._liwan_charge_report(tx)
            tx.liwan_gateway_checked_at = fields.Datetime.now()
            resend = self._liwan_charge_request(tx)
            provider_id, company_id, given_id = tx.provider_id.id, tx.company_id.id, tx.liwan_given_id
        provider = self.env['payment.provider'].browse(provider_id).with_company(company_id)
        try:
            payment = provider._liwan_moyasar_fetch_payment(given_id)
        except MoyasarError as error:
            if error.status != 404:
                return _result(UNKNOWN_STATE, 'unreachable', transaction_id)
            if resend is None:
                return self._liwan_charge_finish(transaction_id, refusal='gateway_refused')
            return self._liwan_charge_send(resend)
        except ValueError:
            return _result(UNKNOWN_STATE, 'unreachable', transaction_id)
        result = self._liwan_charge_finish(transaction_id, payment=payment)
        if (result['state'], result['reason']) == (FAILED_STATE, 'authentication_required'):
            return None
        return result

    @api.model
    def _liwan_cron_resolve_card_charges(self):
        """Ask the gateway about off-session attempts left open (an answer lost, a call that died), longest unasked first."""
        open_attempts = self.env['payment.transaction'].search([
            ('operation', '=', 'offline'), ('state', '=', 'draft'), ('source_transaction_id', '=', False),
            ('liwan_given_id', '!=', False), ('create_date', '<=', fields.Datetime.now() - CRON_RESOLVE_AFTER),
        ], order=INQUIRY_ORDER, limit=RECONCILE_BATCH)
        Cron = self.env['ir.cron']
        time_left = Cron._commit_progress()
        for transaction_id in open_attempts.ids:
            if not time_left:
                break
            result = self._liwan_charge_resolve(transaction_id)
            if result is not None and result['state'] in (FAILED_STATE, PAID_STATE):
                _logger.info('Off-session charge of transaction %s settled by the cron: %s.', transaction_id, result['state'])
            time_left = Cron._commit_progress(1)
