# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging
import random
import secrets
from collections import Counter

from psycopg2 import errors

from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .constants import (
    CLAIM_STALE_AFTER,
    DELIVERY_BATCH,
    DELIVERY_ENDPOINT_RUN_CAP,
    DELIVERY_RETENTION,
    DISPATCH_STATES,
    RECORD_TRIES,
    RETRY_DELAYS,
    RETRY_JITTER_MAX,
    RETRY_WINDOW,
    RETRY_WINDOW_GRACE,
)
from .webhook_sender import Outcome
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

_logger = logging.getLogger(__name__)

DELIVERY_CRON = 'liwan_integrations_sa.ir_cron_integration_event_delivery'
# A commit that conflicts with a transaction that was open across the network call (REPEATABLE READ).
CONCURRENCY_ERRORS = (errors.SerializationFailure, errors.DeadlockDetected, errors.LockNotAvailable)


class LiwanIntegrationDispatch(models.Model):
    """The work item of one event for one endpoint (spec section 5): its state and its automatic retry schedule.

    One row per (event, endpoint), written by ``liwan.integration.event._liwan_emit`` and kept with its event for 30
    days. The delivery cron claims a due row with one conditional update and commits the claim before the network call,
    so two workers never send the same attempt; delivery is at-least-once across a crash and a receiver deduplicates on
    the event id. Every attempt, automatic or manual, leaves a ``liwan.integration.delivery`` row.
    """
    _name = 'liwan.integration.dispatch'
    _description = 'LiwanOS outbound event dispatch'
    _liwan_scope = 'company'
    _order = 'id desc'

    event_id = fields.Many2one('liwan.integration.event', required=True, index=True, ondelete='cascade')
    endpoint_id = fields.Many2one('liwan.integration.endpoint', required=True, index=True, ondelete='cascade')
    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade')
    state = fields.Selection(DISPATCH_STATES, required=True, default='pending', index=True)
    # The automatic attempts made so far; manual ones only add log rows.
    attempts = fields.Integer(required=True, default=0)
    first_attempt_at = fields.Datetime(copy=False)
    next_attempt_at = fields.Datetime(copy=False)
    claim_token = fields.Char(copy=False)
    claimed_at = fields.Datetime(copy=False)

    _event_endpoint_unique = models.Constraint('UNIQUE(event_id, endpoint_id)', 'An event is dispatched once per endpoint.')
    _due_idx = models.Index("(next_attempt_at) WHERE state = 'pending'")

    # --- the delivery cron (root user) ---

    @api.model
    def _liwan_run_deliveries(self, now=None):
        """Send what is due: ``pending`` rows whose ``next_attempt_at`` has come, an endpoint's rows in sequence order.

        While the tenant may not act outward the queue is left untouched. The run stops when the cron's time budget is
        used up, and takes at most ``DELIVERY_ENDPOINT_RUN_CAP`` rows of one endpoint, so a black-holed endpoint cannot
        use the whole run; what is left stays due and the cron is triggered again.
        """
        if not self.env['liwan.entitlement.service']._liwan_may_act_outward():
            return
        due = self.search([
            ('state', '=', 'pending'), ('claim_token', '=', False),
            ('next_attempt_at', '<=', now or fields.Datetime.now()),
        ], order='next_attempt_at, id', limit=DELIVERY_BATCH)
        ordered = due.sorted(key=lambda dispatch: (dispatch.endpoint_id.id, dispatch.event_id.sequence, dispatch.id))
        cron = self.env['ir.cron']
        cron._commit_progress(remaining=len(ordered))
        taken = Counter()
        left_over = len(due) == DELIVERY_BATCH
        for dispatch in ordered:
            endpoint_id = dispatch.endpoint_id.id
            if taken[endpoint_id] >= DELIVERY_ENDPOINT_RUN_CAP:
                left_over = True
                continue
            taken[endpoint_id] += 1
            dispatch._liwan_attempt_due(now)
            if cron._commit_progress(1) <= 0:
                left_over = True
                break
        if left_over:
            self._liwan_wake_deliveries()

    @api.model
    def _liwan_wake_deliveries(self):
        cron_id = self.env['ir.model.data']._xmlid_to_res_id(DELIVERY_CRON, raise_if_not_found=False)
        if cron_id:
            self.env['ir.cron'].browse(cron_id)._trigger()

    def _liwan_attempt_due(self, now=None):
        """One automatic attempt of a due row: cancel, exhaust or claim, send, record."""
        self.ensure_one()
        attempted_at = now or fields.Datetime.now()
        endpoint = self.endpoint_id
        if endpoint.state != 'active':
            self.write({'state': 'cancelled', 'next_attempt_at': False})
            return
        if attempted_at > self._liwan_window_end() + RETRY_WINDOW_GRACE:
            # Sending was blocked past the whole window: no attempt is made and the endpoint is not at fault.
            self.write({'state': 'exhausted', 'next_attempt_at': False})
            return
        if not self._liwan_claim(attempted_at):
            return
        try:
            call = self._liwan_call(attempted_at)
            # The claim is durable before the endpoint is called, and the transaction that read the call ends here, so
            # the snapshot does not span the network: a crash from here on settles as a failed attempt, and what the
            # attempt leaves is written on a fresh snapshot.
            self.env['ir.cron']._commit_progress(0)
            outcome = self.env['liwan.integration.webhook']._liwan_send(*call)
            self._liwan_record_settled(outcome, attempted_at)
        except Exception as error:  # noqa: BLE001 - one bad row must not block the queue; its claim settles it
            _logger.warning('integration dispatch %s failed: %s', self.id, type(error).__name__)

    @api.model
    def _liwan_settle_stale_claims(self, now=None):
        """A claim with no result after 5 minutes was a crashed attempt: it settles as a failed ``timeout`` attempt."""
        now = now or fields.Datetime.now()
        stuck = self.search([
            ('claim_token', '!=', False), '|', ('claimed_at', '=', False), ('claimed_at', '<', now - CLAIM_STALE_AFTER),
        ], limit=DELIVERY_BATCH)
        for dispatch in stuck:
            if dispatch.state != 'pending':
                dispatch.write({'claim_token': False, 'claimed_at': False})
                continue
            waited = int((now - dispatch.claimed_at).total_seconds() * 1000) if dispatch.claimed_at else 0
            dispatch._liwan_record(Outcome(False, None, 'timeout', waited), now, manual=False)

    # --- claim, send, record ---

    def _liwan_claim(self, now=None, *, manual=False):
        """The token of this row's claim for one attempt, or None when another worker holds it or it is not due.

        One conditional update that skips a row another transaction has locked, so two workers never claim the same
        attempt. A manual attempt claims any unclaimed row; an automatic one only a due ``pending`` row.
        """
        self.ensure_one()
        now = now or fields.Datetime.now()
        self.flush_recordset()
        token = secrets.token_hex(16)
        due = '' if manual else "AND state = 'pending' AND next_attempt_at <= %s "
        params = [token, now, self.id] + ([] if manual else [now])
        self.env.cr.execute(
            'UPDATE liwan_integration_dispatch SET claim_token = %s, claimed_at = %s WHERE id = ('
            'SELECT id FROM liwan_integration_dispatch WHERE id = %s AND claim_token IS NULL '
            + due + 'FOR UPDATE OF liwan_integration_dispatch SKIP LOCKED) RETURNING id',
            params,
        )
        claimed = bool(self.env.cr.fetchone())
        self.invalidate_recordset(['claim_token', 'claimed_at'])
        return token if claimed else None

    def _liwan_call(self, now):
        """What one attempt sends: the endpoint's URL, the exact event body and the signing secrets, newest first."""
        endpoint = self.endpoint_id
        return endpoint.url, self.event_id.body.encode('utf-8'), endpoint._liwan_signing_secrets(now)

    def _liwan_record_settled(self, outcome, attempted_at):
        """Record an automatic attempt that was sent; only the recording is repeated, never the send.

        The attempt ran outside any transaction, so a commit that landed meanwhile on the endpoint (an edit, a manual
        redeliver) can make the write fail with a serialization error. Each try runs on a fresh snapshot.
        """
        for tries_left in range(RECORD_TRIES - 1, -1, -1):
            try:
                with self.env.cr.savepoint():
                    self._liwan_record(outcome, attempted_at, manual=False)
                break
            except CONCURRENCY_ERRORS as error:
                if not tries_left:
                    raise
                _logger.info('integration dispatch %s: recording retried after %s', self.id, type(error).__name__)
                self._liwan_restart_transaction()

    def _liwan_restart_transaction(self):
        """End the transaction so the next statement starts a new snapshot; the claim is already committed."""
        self.env.cr.rollback()

    def _liwan_window_end(self):
        """The last moment of the automatic schedule: 24 hours after the first attempt (after the emit before it)."""
        self.ensure_one()
        return (self.first_attempt_at or self.create_date) + RETRY_WINDOW

    def _liwan_next_attempt(self, first_attempt_at, attempts, attempted_at):
        """``next_attempt_at`` after the ``attempts``-th failed automatic attempt, or None when it was the last one.

        The delays 1 min, 5 min, 30 min, 2 h, 6 h, 12 h (each 0 to 10 percent longer) run from the attempt before; the
        last attempt is at exactly 24 hours after the first, without jitter. An attempt made at or after that moment
        is the last one whatever its number.
        """
        window_end = first_attempt_at + RETRY_WINDOW
        if attempted_at >= window_end:
            return None
        if attempts > len(RETRY_DELAYS):
            return window_end
        delay = RETRY_DELAYS[attempts - 1] * (1 + random.uniform(0, RETRY_JITTER_MAX))
        return min(attempted_at + delay, window_end)

    def _liwan_record(self, outcome, attempted_at, *, manual):
        """Write what an attempt leaves: the log row, the row's schedule, the endpoint's counters; return the log row."""
        self.ensure_one()
        number = self.env['liwan.integration.delivery'].search_count([('dispatch_id', '=', self.id)]) + 1
        values = {'claim_token': False, 'claimed_at': False}
        exhausted = False
        if not manual:
            first_attempt_at = self.first_attempt_at or attempted_at
            attempts = self.attempts + 1
            values.update({'attempts': attempts, 'first_attempt_at': first_attempt_at})
        if outcome.delivered:
            values.update({'state': 'delivered', 'next_attempt_at': False})
        elif not manual and self.state == 'pending':
            following = self._liwan_next_attempt(first_attempt_at, attempts, attempted_at)
            values['next_attempt_at'] = following or False
            if following is None:
                values['state'] = 'exhausted'
                exhausted = True
        self.write(values)
        delivery = self.env['liwan.integration.delivery'].create({
            'dispatch_id': self.id, 'endpoint_id': self.endpoint_id.id, 'company_id': self.company_id.id,
            'event_uuid': self.event_id.event_uuid, 'event_type': self.event_id.event_type, 'attempt': number,
            'manual': manual, 'attempted_at': attempted_at, 'status': 'delivered' if outcome.delivered else 'failed',
            'http_status': outcome.http_status or False, 'duration_ms': outcome.duration_ms,
            'error': outcome.error or False, 'next_attempt_at': self.next_attempt_at or False,
        })
        self._liwan_count_attempt(outcome, attempted_at)
        if exhausted:
            self._liwan_disable_when_failing(self.endpoint_id)
        return delivery

    def _liwan_count_attempt(self, outcome, attempted_at):
        endpoint = self.endpoint_id
        if outcome.delivered:
            endpoint.write({'consecutive_failures': 0, 'last_success_at': attempted_at})
        else:
            endpoint.write({'consecutive_failures': endpoint.consecutive_failures + 1})

    def _liwan_disable_when_failing(self, endpoint):
        """The last automatic attempt failed: an endpoint that delivered nothing in the window is disabled, once."""
        delivered = endpoint.last_success_at and endpoint.last_success_at >= self.first_attempt_at
        if endpoint.state != 'active' or delivered:
            return
        endpoint._liwan_set_state('disabled_failing')
        endpoint._liwan_notify_endpoint_disabled()

    # --- the erase of a customer ---

    @api.model
    def _liwan_serialize_deliveries(self, events):
        """Make this transaction and every attempt that sends ``events`` conflict on their dispatch rows, and refuse with
        409 ``conflict`` while one of them is being sent.

        It is a real update that changes nothing: after a row lock alone, a cron or a redeliver could still claim the row
        with the snapshot it had before, and send the old body. A claim older than ``CLAIM_STALE_AFTER`` is a crashed
        attempt and blocks nothing.
        """
        if not events:
            return
        self.flush_model(['claim_token', 'claimed_at'])
        self.env.cr.execute(
            'UPDATE liwan_integration_dispatch SET write_date = write_date WHERE event_id = ANY(%s) '
            'RETURNING claim_token, claimed_at',
            (events.ids,),
        )
        stale_before = fields.Datetime.now() - CLAIM_STALE_AFTER
        if any(token and claimed_at and claimed_at >= stale_before for token, claimed_at in self.env.cr.fetchall()):
            code = 'conflict'
            raise LiwanAccessRule(code, 'an event about this customer is being sent: try again', status=409)

    # --- manual redeliver ---

    def _liwan_redeliver(self, now=None):
        """Send this event to its endpoint now and return the new log row (``manual``, a fresh ``t``).

        Allowed within the 30 days an event is kept, also after the 24 hour window; refused when the tenant may not act
        outward, when the endpoint is not active, or while another attempt of the row is running. A delivery marks the
        row delivered. The claim is taken in the caller's transaction, so its row lock also holds the cron off, and the
        endpoint row is locked before the send: a concurrent change to it fails here, before anything is sent, and none
        can commit while the attempt runs (an edit of the endpoint waits at most the send timeout).
        """
        self.ensure_one()
        now = now or fields.Datetime.now()
        if not self.env['liwan.entitlement.service']._liwan_may_act_outward():
            raise ValidationError(self.env._('Sending is paused for this workspace.'))
        if self.endpoint_id.state != 'active':
            raise ValidationError(self.env._('The endpoint is not active.'))
        if self.event_id.occurred_at < now - DELIVERY_RETENTION:
            raise ValidationError(self.env._('The event is older than 30 days.'))
        if not self._liwan_claim(now, manual=True):
            raise ValidationError(self.env._('Another attempt of this event is running.'))
        self._liwan_lock_endpoint()
        call = self._liwan_call(now)
        return self._liwan_record(self.env['liwan.integration.webhook']._liwan_send(*call), now, manual=True)

    def _liwan_lock_endpoint(self):
        self.ensure_one()
        self.env.cr.execute('SELECT id FROM liwan_integration_endpoint WHERE id = %s FOR UPDATE', (self.endpoint_id.id,))
