# Part of Odoo. See LICENSE file for full copyright and licensing details.
import hashlib
import json
import logging
from datetime import timedelta

from dateutil.relativedelta import relativedelta
from psycopg2.errors import UniqueViolation

from odoo import api, fields, models
from odoo.exceptions import UserError

from .batch import attempt, is_conflict, process_each
from .constants import (
    BACKOFF_MINUTES,
    EVENT_BATCH,
    EVENT_CRON,
    MAX_ATTEMPTS,
    PROCESSED_EVENT_DAYS,
    PURGE_BATCH,
    TIKTOK_ECHO_SETTLE,
)
from odoo.addons.liwan_inbox.adapters import tiktok, twilio, whatsapp

_logger = logging.getLogger(__name__)
ERROR_TEXT_LENGTH = 200


class LiwanInboxEvent(models.Model):
    """The verified payload of one webhook delivery, kept until it is processed.

    A delivery is stored once per channel: `dedupe_key` is the SHA-256 of the channel and the raw body, so a
    provider's replay of an already accepted delivery creates no second row and therefore no second side effect
    (a consent change, a message). The key lives as long as the row does (`_liwan_purge_processed` keeps a
    processed event for `PROCESSED_EVENT_DAYS`), which is the documented replay window.
    """
    _name = 'liwan.inbox.event'
    _description = 'Customer Messages webhook event'
    _order = 'id'
    # Tenant scope with an owning company, for the same reason as the channel: the webhook identity
    # creates events for channels of any company.
    _liwan_scope = 'tenant'

    owner_company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade',
                                       default=lambda self: self.env.company)
    channel_id = fields.Many2one('liwan.inbox.channel', required=True, index=True, ondelete='cascade')
    payload = fields.Text(required=True)
    # Derived from the channel and the raw body by `_liwan_store`, the only writer of a delivery.
    dedupe_key = fields.Char(required=True, copy=False)
    state = fields.Selection(
        [('pending', 'Pending'), ('done', 'Done'), ('failed', 'Failed')], required=True, default='pending', index=True,
    )
    error = fields.Char()
    attempts = fields.Integer(default=0)
    # A failed event waits until this time for its next attempt; empty means it is due.
    next_attempt_at = fields.Datetime(copy=False)
    processed_at = fields.Datetime()

    _dedupe_unique = models.UniqueIndex('(dedupe_key)', 'A webhook delivery is stored once per channel.')

    @api.model
    def _liwan_dedupe_key(self, channel, raw):
        """The SHA-256 of one channel's raw body: the same delivery always derives the same key."""
        return hashlib.sha256(b'%d:' % channel.id + raw).hexdigest()

    @api.model
    def _liwan_store(self, channel, raw, *, routed_payload=None):
        """Store one verified delivery for ``channel``, or nothing when it was already stored.

        Idempotent by construction: the unique key turns a replay (or a concurrent duplicate) into a
        UniqueViolation the savepoint absorbs, so the caller reports success and no second side effect runs.
        A routed payload records the inbox actions authorized when the raw delivery was accepted. The
        deduplication fingerprint always comes from the original bytes, even when it has a routed payload.
        """
        try:
            with self.env.cr.savepoint():
                event = self.create({
                    'channel_id': channel.id,
                    'owner_company_id': channel.owner_company_id.id,
                    'payload': raw.decode() if routed_payload is None else json.dumps(routed_payload, ensure_ascii=False),
                    'dedupe_key': self._liwan_dedupe_key(channel, raw),
                })
        except UniqueViolation:
            return self.browse()
        # A TikTok event is skipped until `TIKTOK_ECHO_SETTLE` has passed, so its wake-up waits for that too.
        self._liwan_wake_events(fields.Datetime.now() + TIKTOK_ECHO_SETTLE if channel.kind == 'tiktok' else None)
        return event

    @api.model
    def _liwan_wake_events(self, at=None):
        """Ask the event cron to run now, or at ``at``, instead of at its next scheduled run."""
        self.env['ir.cron'].browse(self.env['ir.model.data']._xmlid_to_res_id(EVENT_CRON))._trigger(at)

    @api.model
    def _liwan_run_events(self):
        """Process a batch of pending (or retryable failed) events that are due, committing after each one.

        A TikTok event younger than `TIKTOK_ECHO_SETTLE` waits for the next run: the outbox may still be sending
        the message TikTok echoes, and processing the echo first would store the same message twice (D6).

        An event that loses a database conflict is replayed: processing one only reads from the providers, and the
        replies it queues leave through the outbox.
        """
        events = self.search([
            ('state', 'in', ('pending', 'failed')), ('attempts', '<', MAX_ATTEMPTS),
            '|', ('next_attempt_at', '=', False), ('next_attempt_at', '<=', fields.Datetime.now()),
            '|', ('channel_id.kind', '!=', 'tiktok'),
            ('create_date', '<=', fields.Datetime.now() - TIKTOK_ECHO_SETTLE),
        ], limit=EVENT_BATCH)
        process_each(events, lambda event: event._liwan_process(), self._liwan_record_failure, replay_conflicts=True)

    @api.model
    def _liwan_record_failure(self, event, error):
        event._liwan_fail(self._liwan_error_text(error))

    @api.model
    def _liwan_error_text(self, error):
        return str(error) if isinstance(error, UserError) else type(error).__name__

    def _liwan_fail(self, text):
        """Count one failed attempt and wait before the next; the attempt that exhausts the retries tells the channel
        managers, once.
        """
        self.ensure_one()
        attempts = self.attempts + 1
        retry_at = attempts < MAX_ATTEMPTS and fields.Datetime.now() + timedelta(minutes=BACKOFF_MINUTES[attempts - 1])
        self.write({
            'state': 'failed', 'attempts': attempts, 'next_attempt_at': retry_at, 'error': text[:ERROR_TEXT_LENGTH],
        })
        if retry_at:
            self._liwan_wake_events(retry_at)
        if attempts == MAX_ATTEMPTS:
            self.channel_id._liwan_notify_event_failed()

    def _liwan_reprocess(self):
        """Give the failed events a fresh set of attempts; the event cron picks them up.

        A message already stored is skipped by its provider id, so a retry never duplicates one, and the good items of
        the same delivery are not applied again.
        """
        failed = self.filtered(lambda event: event.state == 'failed')
        failed.write({'state': 'pending', 'attempts': 0, 'next_attempt_at': False, 'error': False})
        if failed:
            self._liwan_wake_events()
        return failed

    def _liwan_process(self):
        """Apply every item of the delivery in its own savepoint, so one bad item loses none of the others.

        An event with a failed item ends `failed` and names the items; the retry skips what is already stored. An item that
        lost a database conflict did not fail: the conflict is raised, so the whole delivery runs again on a fresh snapshot.
        """
        self.ensure_one()
        channel = self.channel_id
        payload = json.loads(self.payload)
        inbound = self.env['liwan.inbox.inbound']
        if channel.kind == 'tiktok':
            # An echo is applied after the customer messages of its delivery: it names no customer of its own.
            items = sorted(
                tiktok.parse_event(payload, channel.connection_id.external_id), key=lambda item: getattr(item, 'echo', False),
            )
            ingest = inbound._liwan_ingest_tiktok
        elif channel._liwan_is_twilio():
            destination = twilio.event_destination(payload)
            current = (channel.connection_id.external_id, channel.phone_number_id)
            item = twilio.parse_event(payload, self.create_date) if destination == current else None
            items = [item] if item else []
            ingest = inbound._liwan_ingest
        else:
            items = whatsapp.parse_events(
                payload, channel.phone_number_id, channel.connection_id.external_id, channel.display_phone_number,
            )
            ingest = inbound._liwan_ingest
        applied = []
        failures = []
        for number, item in enumerate(items, 1):
            # Kept apart until the savepoint has closed: its exit flush can still undo the item.
            changed = []
            error = attempt(self.env, lambda item=item, changed=changed: changed.append(ingest(channel, [item])))
            if is_conflict(error):
                raise error
            if error:
                _logger.warning('%s %s item %d failed: %s', self._name, self.id, number, type(error).__name__)
                failures.append(f'item {number}: {self._liwan_error_text(error)}')
            else:
                applied.extend(changed)
        channel.last_event_at = self.create_date
        if failures:
            self._liwan_fail('; '.join(failures))
        else:
            self.write({'state': 'done', 'processed_at': fields.Datetime.now(), 'next_attempt_at': False, 'error': False})
        self.env['liwan.inbox.conversation'].union(*applied)._liwan_notify_bus()

    @api.model
    def _liwan_purge_processed(self, now):
        self.search([
            ('state', '=', 'done'), ('processed_at', '<', now - relativedelta(days=PROCESSED_EVENT_DAYS)),
        ], limit=PURGE_BATCH).unlink()

    @api.model
    def _liwan_purge_unprocessed(self, company, cutoff):
        """Delete the company's events that never succeeded and are older than `cutoff`; they hold customer text."""
        self.search([
            ('owner_company_id', '=', company.id), ('state', '!=', 'done'), ('create_date', '<', cutoff),
        ], limit=PURGE_BATCH).unlink()
