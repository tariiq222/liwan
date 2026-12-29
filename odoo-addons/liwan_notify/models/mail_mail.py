# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.fields import Domain

from .mail_domain_provider import MailProviderError

_logger = logging.getLogger(__name__)

# Protection ceilings (owner decision D5): per tenant, counted over the contract rows of the database.
# The operator may change either through the parameter; 0 turns the ceiling off.
DAILY_CEILING = 2000
MINUTE_CEILING = 60
DAILY_CEILING_PARAM = 'liwan_notify.mail_daily_ceiling'
MINUTE_CEILING_PARAM = 'liwan_notify.mail_minute_ceiling'
# OCI counts one email per recipient and per 2 MB chunk of the message.
CHUNK_BYTES = 2 * 1024 * 1024
# One message goes to at most this many addresses: the relay's own default (deploy/odoo-mail/relay.py:112, ODOO_MAIL_MAX_RECIPIENTS).
MAX_RECIPIENTS = 50
# Above this encoded size a document goes as a download link, never as an attachment.
MAX_ENCODED_BYTES = 1_500_000
# The wait before the second and the third attempt; the number of waits fixes the attempt cap.
RETRY_DELAYS = (timedelta(minutes=5), timedelta(minutes=30))
MAX_ATTEMPTS = len(RETRY_DELAYS) + 1
RETRYABLE_FAILURES = ('mail_smtp', 'unknown')
RETENTION = timedelta(days=90)
# A stock row ``send`` cancelled is kept this long, then purged: it holds no business log.
BLOCKED_RETENTION = timedelta(days=1)
BLOCKED_REASON = 'stock_mail_blocked'
# A terminal, protected failure type, never free-text transport error authority.
RESTORE_QUARANTINE = 'liwan_restore_quarantine'
RESTORE_ACCOUNTING_FIELDS = frozenset({
    'state', 'failure_type', 'liwan_kind', 'liwan_weight', 'scheduled_date', 'create_date',
})
# The failure reasons ``send`` writes when it holds a row back: no attempt was made, so none is spent.
HOLD_REASONS = ('mail_domain_unverified', 'mail_paused', 'mail_sender_changed')
# The provider status of a row stops being asked once it is final, or once the row is older than this.
DELIVERY_STATUS_WINDOW = timedelta(days=14)
PROVIDER_STATUSES = [
    ('submitted', 'Submitted'),
    ('accepted', 'Accepted'),
    ('relayed', 'Relayed'),
    ('bounced', 'Bounced'),
    ('complained', 'Complained'),
    ('suppressed', 'Suppressed'),
]
FINAL_PROVIDER_STATUSES = ('relayed', 'bounced', 'complained', 'suppressed')
# Automatic pause (spec 6.4): over the window, with at least the minimum sent, a hard-bounce or complaint rate above
# its threshold pauses the tenant domain. The operator may change each through its parameter.
PAUSE_WINDOW = timedelta(days=7)
PAUSE_MIN_SENT = 50
PAUSE_BOUNCE_RATE = 0.05
PAUSE_COMPLAINT_RATE = 0.001
PAUSE_MIN_SENT_PARAM = 'liwan_notify.mail_pause_min_sent'
PAUSE_BOUNCE_RATE_PARAM = 'liwan_notify.mail_pause_bounce_rate'
PAUSE_COMPLAINT_RATE_PARAM = 'liwan_notify.mail_pause_complaint_rate'


class LiwanMailMail(models.Model):
    """The delivery log of tenant business mail lives on the stock outgoing row, as one source of truth.

    A contract row is one with ``liwan_kind`` set. A row without a kind is mail Odoo built itself (a template, a
    follower notification): ``send`` cancels it (owner decision 2026-12-06) and it never reaches the mail server.
    ``liwan_attempts`` counts the times the row was queued for sending (the first send is attempt 1).
    ``scheduled_date`` is the moment the contract lets the row leave, so every ceiling count reads it.
    """
    _inherit = 'mail.mail'

    # Redeclared for its index only: the ceiling counts and the queue cron both filter by this stock field.
    scheduled_date = fields.Datetime(index=True)
    liwan_kind = fields.Char('liwan Mail Kind', copy=False)
    liwan_attempts = fields.Integer('liwan Send Attempts', copy=False)
    liwan_weight = fields.Integer(
        'liwan Billed Weight', copy=False,
        help='One per recipient and per 2 MB chunk of the encoded message, fixed when the contract creates the row; the ceilings sum it.',
    )
    liwan_sensitive = fields.Boolean(
        'liwan Sensitive Mail', copy=False,
        help='The body and attachments are removed as soon as the row can no longer be sent (sent, cancelled, or '
             'failed for good); the row stays for its weight and its log.',
    )
    liwan_provider_status = fields.Selection(PROVIDER_STATUSES, 'liwan Provider Status', copy=False)
    liwan_provider_checked_at = fields.Datetime('liwan Provider Checked At', copy=False)
    failure_type = fields.Selection(
        selection_add=[(RESTORE_QUARANTINE, 'Quarantined by workspace restore')],
        ondelete={RESTORE_QUARANTINE: 'set null'},
    )

    @api.model_create_multi
    def create(self, vals_list):
        if (any(vals.get('failure_type') == RESTORE_QUARANTINE for vals in vals_list)
                or self.env.context.get('default_failure_type') == RESTORE_QUARANTINE
                or (any('failure_type' not in vals for vals in vals_list)
                    and self.default_get(['failure_type']).get('failure_type') == RESTORE_QUARANTINE)):
            raise AccessError(self.env._('Restore mail quarantine is written only by a trusted offline restore.'))
        return super().create(vals_list)

    def _liwan_restore_assert_removable(self):
        quarantined = self.filtered(lambda mail: mail.failure_type == RESTORE_QUARANTINE)
        if quarantined:
            send = self.env['liwan.mail.send']
            start, _end = send._liwan_day_bounds(fields.Datetime.now(), send._liwan_zone())
            if any(not mail.scheduled_date or mail.scheduled_date >= start for mail in quarantined):
                raise AccessError(self.env._('Quarantined mail accounting is retained until its ceiling windows have ended.'))

    def unlink(self):
        self._liwan_restore_assert_removable()
        return super().unlink()

    def _postprocess_sent_message(self, success_pids, success_emails, failure_reason=False, failure_type=None):
        """Odoo calls this once an attempt has ended, sent or failed: scrub the sensitive rows that cannot be sent again.

        When the relay connection fails, ``send`` writes only the state and passes the failure type as an argument.
        A contract row left in ``exception`` without a type takes that type here, before anything is wiped, so it
        is retried like any transient failure and only a final failure loses its content.
        """
        result = super()._postprocess_sent_message(
            success_pids, success_emails, failure_reason=failure_reason, failure_type=failure_type,
        )
        if failure_type:
            untyped = self.filtered(lambda mail: mail.liwan_kind and mail.state == 'exception' and not mail.failure_type)
            if untyped:
                self.env['liwan.mail.send']._liwan_outbox().browse(untyped.ids).write({'failure_type': failure_type})
        self._liwan_wipe_unsendable()
        return result

    def write(self, vals):
        """A cancelled sensitive row will never be sent: scrub it at the write, whichever caller cancels it."""
        if (vals.get('failure_type') == RESTORE_QUARANTINE
                or (RESTORE_ACCOUNTING_FIELDS.intersection(vals)
                    and any(mail.failure_type == RESTORE_QUARANTINE for mail in self))):
            raise AccessError(self.env._('Restore mail quarantine accounting cannot be changed.'))
        result = super().write(vals)
        if vals.get('state') == 'cancel':
            self._liwan_wipe_unsendable()
        return result

    @api.model
    def _liwan_retry_domain(self):
        """The failed contract rows ``_liwan_retry_failed`` queues again: a later send of each is still possible."""
        return [
            ('liwan_kind', '!=', False),
            ('state', '=', 'exception'),
            ('failure_type', 'in', RETRYABLE_FAILURES),
            ('liwan_attempts', '>=', 1),
            '|', ('failure_reason', 'in', HOLD_REASONS), ('liwan_attempts', '<', MAX_ATTEMPTS),
        ]

    def _liwan_wipe_unsendable(self):
        """Remove the body and attachments of sensitive contract rows that can no longer be sent.

        A row is final when it is sent or cancelled, or failed and outside ``_liwan_retry_domain`` (a failure that is
        not transient, or its attempts exhausted). A row still waiting for a retry, held ones included, keeps its
        content because the next send needs it. The row itself (weight, kind, state) stays for its log.
        """
        rows = self.env['liwan.mail.send']._liwan_outbox().browse(self.ids).exists().filtered(
            lambda mail: mail.liwan_kind and mail.liwan_sensitive and mail.state in ('sent', 'cancel', 'exception'),
        )
        final = rows - rows.filtered_domain(self._liwan_retry_domain())
        if final:
            attachments = final.attachment_ids
            final.write({'body_html': False, 'attachment_ids': [(5, 0, 0)]})
            attachments.unlink()

    def send(self, auto_commit=False, raise_exception=False, post_send_callback=None):
        """Send contract rows only, and hold back one whose sender the tenant may not use now (unverified, paused, or a changed domain).

        A waiting row without ``liwan_kind`` is marked cancelled (``stock_mail_blocked``), its email notifications marked
        cancelled, and is never passed on. It is not deleted: that would also remove its ``mail.message`` and the
        message's inbox notifications, and invalidate the whole cache in the middle of the caller's work.
        The sender rule is checked again at the moment of sending, so a row deferred by a ceiling cannot leave after its
        domain lost verification or was paused. A held row goes to ``exception`` with a ``HOLD_REASONS`` reason and
        spends no attempt; the retry cron sends it once the domain may send again. A row that no longer exists is
        skipped: ``send_after_commit`` queues ids, and a savepoint rolled back after it removes the row but not the queued send.
        A demo sends nothing, so its waiting contract rows are cancelled and none stays queued or failed.
        """
        if self.env['liwan.entitlement.service']._liwan_restore_hold_active():
            return True
        held = self.browse()
        existing = self.exists().filtered(lambda mail: mail.failure_type != RESTORE_QUARANTINE)
        contract = existing.filtered('liwan_kind')
        stock = (existing - contract).filtered(lambda mail: mail.state == 'outgoing')
        if stock:
            _logger.warning('stock mail blocked: %s row(s) without a kind cancelled', len(stock))
            blocked = self.env['liwan.mail.send']._liwan_outbox().browse(stock.ids)
            blocked.env['mail.notification'].search([
                ('notification_type', '=', 'email'), ('mail_mail_id', 'in', blocked.ids),
            ]).write({'notification_status': 'canceled'})
            blocked.write({'state': 'cancel', 'failure_reason': BLOCKED_REASON})
        if contract and not self.env['liwan.entitlement.service']._liwan_external_comms_allowed():
            held = contract
            self.env['liwan.mail.send']._liwan_outbox().browse(
                contract.filtered(lambda mail: mail.state == 'outgoing').ids,
            ).write({'state': 'cancel'})
        elif contract:
            sender, refusal = self.env['liwan.mail.send']._liwan_sender_or_refusal()
            held = contract.filtered(lambda mail: refusal or mail.email_from != sender)
            if held:
                self.env['liwan.mail.send']._liwan_outbox().browse(held.ids).write({
                    'state': 'exception', 'failure_type': 'unknown',
                    'failure_reason': refusal.code if refusal else 'mail_sender_changed',
                })
        return super(LiwanMailMail, contract - held).send(
            auto_commit=auto_commit, raise_exception=raise_exception, post_send_callback=post_send_callback,
        )

    def _send(self, auto_commit=False, raise_exception=False, smtp_session=None, alias_domain_id=False,
              mail_server=False, post_send_callback=None):
        # Odoo's send opens the connection before dispatch. Check again here so
        # direct dispatch and a batch prepared before the hold cannot proceed.
        if self.env['liwan.entitlement.service']._liwan_restore_hold_active():
            return True
        allowed = self.filtered(lambda mail: mail.failure_type != RESTORE_QUARANTINE)
        if not allowed:
            return True
        return super(LiwanMailMail, allowed)._send(
            auto_commit=auto_commit, raise_exception=raise_exception, smtp_session=smtp_session,
            alias_domain_id=alias_domain_id, mail_server=mail_server, post_send_callback=post_send_callback,
        )

    @api.model
    def _liwan_retry_failed(self):
        """Queue again the contract rows a transient failure left in ``exception``, up to the attempt cap.

        Each goes through the same slot logic as a new row, after its retry delay, so retries respect both ceilings,
        and takes the tenant's current sender. While the tenant may not send (unverified or paused domain) nothing is
        queued again and no attempt is spent. A row ``send`` held back (``HOLD_REASONS``) was never tried: it is
        queued at once, outside the attempt cap, and keeps its attempt count. An invalid or missing address is a final
        failure and is not in ``RETRYABLE_FAILURES``.
        """
        if self.env['liwan.entitlement.service']._liwan_restore_hold_active():
            return
        # Stock ``_send`` re-raises a dropped relay session or a MemoryError without the post-processing, so a row can
        # be left failed for good with its content. Sweep these first: the sweep must not depend on the tenant being
        # allowed to send. An attempt in flight is not seen here: its pre-attempt ``exception`` state is written
        # inside ``_send``'s own uncommitted transaction.
        # Rows a retry will still send are left out here, so a paused domain's held rows are not re-read with their
        # bodies every run; the helper keeps its own exclusion as the safety net.
        self.search(Domain([
            ('liwan_kind', '!=', False), ('liwan_sensitive', '=', True), ('state', '=', 'exception'),
            '|', ('body_html', '!=', False), ('attachment_ids', '!=', False),
        ]) & ~Domain(self._liwan_retry_domain()))._liwan_wipe_unsendable()
        send = self.env['liwan.mail.send']
        sender, refusal = send._liwan_sender_or_refusal()
        if refusal or not sender:
            return
        failed = self.search(self._liwan_retry_domain())
        now = fields.Datetime.now()
        send._liwan_lock_slots()
        for mail in failed:
            held = mail.failure_reason in HOLD_REASONS
            earliest = now if held else now + RETRY_DELAYS[mail.liwan_attempts - 1]
            mail.write({
                'state': 'outgoing',
                'email_from': sender,
                'failure_type': False,
                'failure_reason': False,
                'scheduled_date': send._liwan_slot(mail.liwan_weight, earliest, mail),
                'liwan_attempts': mail.liwan_attempts + (0 if held else 1),
            })
        if failed:
            self.env.ref('mail.ir_cron_mail_scheduler_action')._trigger(
                at=min(failed.mapped('scheduled_date')) + timedelta(seconds=59),
            )

    @api.model
    def _liwan_purge_old(self):
        """Remove the contract rows past the retention, whatever their state, with the attachments the contract made for them.

        Stock rows ``send`` cancelled go after the shorter ``BLOCKED_RETENTION``; their attachments are left alone.
        """
        if self.env['liwan.entitlement.service']._liwan_restore_hold_active():
            return
        old = self.search([
            ('liwan_kind', '!=', False),
            ('create_date', '<', fields.Datetime.now() - RETENTION),
        ])
        send = self.env['liwan.mail.send']
        start, _end = send._liwan_day_bounds(fields.Datetime.now(), send._liwan_zone())
        old = old.filtered(lambda mail: mail.failure_type != RESTORE_QUARANTINE
                           or (mail.scheduled_date and mail.scheduled_date < start))
        old.attachment_ids.unlink()
        old.unlink()
        self.search([
            ('liwan_kind', '=', False), ('state', '=', 'cancel'), ('failure_reason', '=', BLOCKED_REASON),
            ('create_date', '<', fields.Datetime.now() - BLOCKED_RETENTION),
        ]).unlink()

    @api.model
    def _liwan_fetch_delivery_status(self):
        """Hourly: ask the provider the delivery status of recent contract rows not final yet, by our Message-Id, then pause if needed.

        A demo asks no provider.
        """
        if self.env['liwan.entitlement.service']._liwan_restore_hold_active():
            return
        if not self.env['liwan.entitlement.service']._liwan_external_comms_allowed():
            return
        domain = self.env['liwan.mail.domain']._liwan_tenant_domain()
        if not domain or not domain._liwan_provider_configured():
            return
        since = fields.Datetime.now() - DELIVERY_STATUS_WINDOW
        rows = self.search([
            ('liwan_kind', '!=', False),
            ('state', '=', 'sent'),
            ('message_id', '!=', False),
            ('scheduled_date', '>=', since),
            '|', ('liwan_provider_status', '=', False), ('liwan_provider_status', 'not in', FINAL_PROVIDER_STATUSES),
        ])
        if rows:
            try:
                statuses = domain._liwan_provider().fetch_delivery_status(domain, rows.mapped('message_id'), since)
            except MailProviderError as error:
                _logger.warning('mail domain %s: delivery status not read: %s', domain.id, type(error).__name__)
                return
            now = fields.Datetime.now()
            for mail in rows:
                status = statuses.get(mail.message_id)
                mail.write({'liwan_provider_status': status or mail.liwan_provider_status or 'submitted',
                            'liwan_provider_checked_at': now})
        self._liwan_pause_if_needed(domain)

    @api.model
    def _liwan_rate_param(self, param, default, cast):
        value = self.env['ir.config_parameter']._get_param(param)
        if value is None:
            return default
        try:
            number = cast(value)
        except ValueError:
            number = -1
        if number < 0:
            raise ValidationError(self.env._('liwan_notify: the parameter %(param)s must be a number of 0 or more.', param=param))
        return number

    @api.model
    def _liwan_pause_if_needed(self, domain):
        """Pause the tenant domain when its hard-bounce or complaint rate over the window passes its threshold."""
        if domain.paused or domain.state != 'verified':
            return
        start = max(fields.Datetime.now() - PAUSE_WINDOW, domain.resumed_at or fields.Datetime.now() - PAUSE_WINDOW)
        groups = dict(self._read_group(
            [('liwan_kind', '!=', False), ('state', '=', 'sent'), ('scheduled_date', '>=', start)],
            ['liwan_provider_status'], ['__count'],
        ))
        sent = sum(groups.values())
        if sent < self._liwan_rate_param(PAUSE_MIN_SENT_PARAM, PAUSE_MIN_SENT, int):
            return
        bounce_rate = groups.get('bounced', 0) / sent
        complaint_rate = groups.get('complained', 0) / sent
        if bounce_rate > self._liwan_rate_param(PAUSE_BOUNCE_RATE_PARAM, PAUSE_BOUNCE_RATE, float):
            reason = self.env._('Too many messages bounced (%(rate)s%% over 7 days).', rate=round(bounce_rate * 100, 1))
        elif complaint_rate > self._liwan_rate_param(PAUSE_COMPLAINT_RATE_PARAM, PAUSE_COMPLAINT_RATE, float):
            reason = self.env._('Too many recipients reported spam (%(rate)s%% over 7 days).', rate=round(complaint_rate * 100, 2))
        else:
            return
        domain.write({'paused': True, 'pause_reason': reason, 'paused_at': fields.Datetime.now()})
