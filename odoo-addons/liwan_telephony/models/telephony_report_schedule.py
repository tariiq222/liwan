# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Owner-managed internal schedules and idempotent, recipient-bound delivery attempts."""
import logging
import re
from functools import cache
from urllib.parse import urlencode
from zoneinfo import available_timezones

from markupsafe import Markup

from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.tools import email_normalize

from .feature_registry import EVENTS_FEATURE, QUEUES_FEATURE
from .telephony_report_calendar import next_run, report_period
from .telephony_report_mail import ATTEMPT_MODEL, REPORT_KIND
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_notify.models.mail_domain import LiwanMailRefused
from odoo.addons.liwan_notify.models.mail_mail import RETENTION

_logger = logging.getLogger(__name__)
FREQUENCIES = [('daily', 'Daily'), ('weekly', 'Weekly'), ('monthly', 'Monthly')]
STATUSES = [('never', 'Never run'), ('queued', 'Queued'), ('partial', 'Partially queued'), ('skipped', 'Skipped'), ('failed', 'Failed')]
EDITABLE = frozenset({'name', 'frequency', 'time', 'timezone', 'queue_id', 'recipient_ids', 'active'})
CLOCK = re.compile(r'(?:[01]\d|2[0-3]):[0-5]\d')
BATCH_SIZE = 50
# ``Factory`` is the one name the tz database lists that the contract's ``Intl`` check rejects (verified against every
# ``available_timezones()`` name); the server must never store a zone the contract cannot read back.
NON_IANA_ZONES = frozenset({'Factory'})


@cache
def valid_timezones():
    return frozenset(available_timezones()) - NON_IANA_ZONES


class LiwanOSTelephonyReportSchedule(models.Model):
    _name = 'liwan.telephony.report.schedule'
    _description = 'Internal telephony report schedule'
    _liwan_scope = 'company'
    _order = 'id desc'

    name = fields.Char(required=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True, ondelete='cascade')
    owner_id = fields.Many2one('res.users', required=True, default=lambda self: self.env.user, index=True, ondelete='cascade', copy=False)
    frequency = fields.Selection(FREQUENCIES, required=True, default='daily')
    time = fields.Char(required=True, default='08:00')
    timezone = fields.Char(required=True, default=lambda self: self.env.user.tz or 'Asia/Riyadh')
    queue_id = fields.Many2one('liwan.telephony.queue', ondelete='cascade')
    recipient_ids = fields.Many2many('res.users', 'liwan_telephony_report_schedule_user_rel', 'schedule_id', 'user_id', context={'active_test': False})
    active = fields.Boolean(default=False)
    revision = fields.Integer(default=1, required=True, readonly=True)
    next_run_at = fields.Datetime(index=True, readonly=True)
    last_run_at = fields.Datetime(readonly=True)
    last_status = fields.Selection(STATUSES, required=True, default='never', readonly=True)

    _name_length = models.Constraint('CHECK(char_length(btrim(name)) BETWEEN 1 AND 80)', 'A schedule name is 1 to 80 characters.')
    _clock_format = models.Constraint("CHECK(time ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$')", 'Use a time in HH:mm format.')
    _revision_positive = models.Constraint('CHECK(revision > 0)', 'A schedule revision is positive.')

    def _liwan_queue_visible(self, user):
        self.ensure_one()
        if not self.queue_id:
            return True
        queues = self.env['liwan.telephony.queue'].with_user(user).with_context(allowed_company_ids=[self.company_id.id]).with_company(self.company_id)
        return bool(queues.search_count([('id', '=', self.queue_id.id), ('company_id', '=', self.company_id.id), ('active', '=', True)]))

    @api.model
    def _liwan_assert_write(self):
        self.env['liwan.telephony.report.service']._liwan_check_access()
        for key in (EVENTS_FEATURE, QUEUES_FEATURE):
            self.env['liwan.entitlement.service'].require(key)

    @api.model
    def _liwan_check_format(self, vals):
        """The one value check for name, clock and timezone. It runs before the insert or update, so the database
        CHECK constraints stay a backstop and a bad value reaches the client as a structured 422."""
        valid = {
            'name': lambda value: isinstance(value, str) and 1 <= len(value.strip()) <= 80,
            'time': lambda value: isinstance(value, str) and bool(CLOCK.fullmatch(value)),
            'timezone': lambda value: isinstance(value, str) and value in valid_timezones(),
        }
        for field, is_valid in valid.items():
            if field in vals and not is_valid(vals[field]):
                raise ApiError(422, 'invalid', self.env._('Choose a valid report schedule value.'), field=field)

    @api.constrains('frequency', 'queue_id', 'recipient_ids', 'company_id', 'owner_id')
    def _liwan_validate(self):
        service = self.env['liwan.telephony.report.service']
        for row in self:
            if not service._liwan_recipient_allowed(row.owner_id, row.company_id, require_email=False):
                raise AccessError(self.env._('Queue supervision is required in the current company.'))
            if not row._liwan_queue_visible(row.owner_id):
                raise ApiError(422, 'invalid', self.env._('Choose a queue in the current company.'), field='queueId')
            if not 1 <= len(row.recipient_ids) <= 20 or not all(service._liwan_recipient_allowed(user, row.company_id) for user in row.recipient_ids):
                raise ApiError(422, 'invalid', self.env._('Choose authorized internal report recipients in this company.'), field='recipientIds')

    @api.constrains('active')
    def _liwan_validate_activation(self):
        # active-only ORM reactivation must recheck the current queue and every recipient too.
        self.filtered('active')._liwan_validate()

    def _liwan_is_pause(self, vals):
        """A true deactivation may keep an archived queue or a recipient whose access was withdrawn."""
        self.ensure_one()
        if not self.active or vals.get('active') is not False or set(vals) - EDITABLE:
            return False
        for name in (set(vals) & EDITABLE) - {'active', 'recipient_ids'}:
            current = self.queue_id.id or False if name == 'queue_id' else self[name]
            if vals[name] != current:
                return False
        if 'recipient_ids' in vals:
            commands = vals['recipient_ids']
            if (not isinstance(commands, (list, tuple)) or len(commands) != 1
                    or not isinstance(commands[0], (list, tuple)) or len(commands[0]) != 3
                    or commands[0][0] != Command.SET):
                return False
            recipient_ids = commands[0][2]
            if (not isinstance(recipient_ids, (list, tuple))
                    or any(type(value) is not int for value in recipient_ids)
                    or len(set(recipient_ids)) != len(recipient_ids)
                    or set(recipient_ids) != set(self.recipient_ids.ids)):
                return False
        return True

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._liwan_check_format(vals)
        if not self.env.su:
            self._liwan_assert_write()
            for vals in vals_list:
                if set(vals) - EDITABLE:
                    raise AccessError(self.env._('Schedule ownership and delivery state cannot be changed.'))
        rows = super().create(vals_list)
        for row in rows:
            row._liwan_set_next(fields.Datetime.now())
        return rows

    def write(self, vals):
        self._liwan_check_format(vals)
        if not self.env.su:
            self._liwan_assert_write()
            if set(vals) - EDITABLE:
                raise AccessError(self.env._('Schedule ownership and delivery state cannot be changed.'))
            self.check_access('write')
        if set(vals) & EDITABLE:
            # Lock before reading revision; edits and queue processing cannot race one another.
            locked = self.try_lock_for_update()
            if locked != self:
                raise ValidationError(self.env._('This schedule is being processed. Try again shortly.'))
            self.invalidate_recordset()
            for row in self:
                # Drop only verified-identical values from a true pause. Config edits still run all constraints.
                values = {'active': False} if row._liwan_is_pause(vals) else vals
                super(LiwanOSTelephonyReportSchedule, row).write({**values, 'revision': row.revision + 1})
                row._liwan_set_next(fields.Datetime.now())
            return True
        return super().write(vals)

    def unlink(self):
        if not self.env.su:
            self._liwan_assert_write()
        return super().unlink()

    def _liwan_set_next(self, now):
        self.ensure_one()
        super().write({'next_run_at': next_run(self.frequency, self.time, self.timezone, now) if self.active else False})

    @api.model
    def _liwan_process_due(self, now=None):
        """Root cron only: lock one bounded batch; recipient reports always run in unelevated reader envs."""
        if not self.env.su:
            raise AccessError(self.env._('Only the scheduler may process report schedules.'))
        now = now or fields.Datetime.now()
        # Attempts only guard one occurrence against a double send; their mail rows go after the same retention.
        self.env[ATTEMPT_MODEL].search([('create_date', '<', now - RETENTION)]).unlink()
        rows = self.search([('active', '=', True), ('next_run_at', '<=', now)], order='next_run_at,id', limit=BATCH_SIZE).try_lock_for_update()
        for row in rows:
            row.invalidate_recordset()
            if not row.active or not row.next_run_at or row.next_run_at > now:
                continue
            try:
                with self.env.cr.savepoint():
                    row._liwan_queue_due(now)
            except (ApiError, AccessError, ValidationError, LiwanMailRefused):
                # Never store transport/provider text or business content in the public status.
                _logger.warning('telephony report schedule %s failed to queue', row.id)
                row._liwan_set_next(now)
                super(LiwanOSTelephonyReportSchedule, row).write({'last_run_at': now, 'last_status': 'failed'})
        return len(rows)

    def _liwan_queue_due(self, now):
        self.ensure_one()
        due = self.next_run_at
        self._liwan_set_next(now)
        service = self.env['liwan.telephony.report.service']
        if not service._liwan_recipient_allowed(self.owner_id, self.company_id, require_email=False) or not self._liwan_queue_visible(self.owner_id):
            super().write({'last_run_at': now, 'last_status': 'skipped'})
            return
        start, end = report_period(self.frequency, due, self.timezone)
        queued = 0
        for user in self.recipient_ids:
            if not service._liwan_recipient_allowed(user, self.company_id) or not self._liwan_queue_visible(user):
                continue
            attempt = self.env[ATTEMPT_MODEL].create({'schedule_id': self.id, 'revision': self.revision, 'run_at': due, 'recipient_id': user.id, 'period_from': start, 'period_to': end})
            effective = service.with_user(user).with_context(allowed_company_ids=[self.company_id.id], lang=user.lang).with_company(self.company_id)
            # No aggregate snapshot is queued. Dispatch creates a fresh reader-scoped summary.
            mail = effective.env['liwan.mail.send']._liwan_send(ATTEMPT_MODEL, attempt.id, REPORT_KIND, [email_normalize(user.email)], effective.env._('Scheduled call queue report'), effective.env._('<p>A scheduled call queue report is ready.</p>'), sensitive=True)
            if mail:
                attempt.mail_id = mail.id
                queued += 1
        status = 'queued' if queued and queued == len(self.recipient_ids) else 'partial' if queued else 'skipped'
        super().write({'last_run_at': now, 'last_status': status})


class LiwanOSTelephonyReportAttempt(models.Model):
    _name = ATTEMPT_MODEL
    _description = 'Scheduled report recipient attempt'
    _liwan_scope = 'company'
    _order = 'id desc'

    schedule_id = fields.Many2one('liwan.telephony.report.schedule', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='schedule_id.company_id', store=True, index=True)
    revision = fields.Integer(required=True)
    run_at = fields.Datetime(required=True)
    recipient_id = fields.Many2one('res.users', required=True, ondelete='cascade', index=True)
    period_from = fields.Date(required=True)
    period_to = fields.Date(required=True)
    mail_id = fields.Many2one('mail.mail', ondelete='set null', index=True)

    _occurrence_unique = models.Constraint('UNIQUE(schedule_id, run_at, recipient_id)', 'A recipient receives one report per scheduled occurrence.')
    _mail_unique = models.Constraint('UNIQUE(mail_id)', 'An outgoing report belongs to one recipient attempt.')

    def _liwan_body(self, report, reader_env):
        self.ensure_one()
        summary = report['summary']
        schedule = self.schedule_id
        base = reader_env.user.get_base_url().rstrip('/')
        query = {'from': self.period_from.isoformat(), 'to': self.period_to.isoformat(), 'timeZone': schedule.timezone, 'companyId': schedule.company_id.id}
        if schedule.queue_id:
            query['queueId'] = schedule.queue_id.id
        link = f'{base}/calls/reports?{urlencode(query)}'
        return Markup('<p>{}</p><p>{} – {} ({})</p><p>{}: {} · {}: {} · {}: {}</p><p><a href="{}">{}</a></p>').format(
            reader_env._('Scheduled call queue report'), self.period_from.isoformat(), self.period_to.isoformat(), schedule.timezone,
            reader_env._('Total'), summary['total'], reader_env._('Answered'), summary['answered'], reader_env._('Abandoned'), summary['abandoned'], link, reader_env._('Open protected report'),
        )
