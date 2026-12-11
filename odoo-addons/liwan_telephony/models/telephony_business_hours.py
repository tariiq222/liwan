# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Company-owned inbound schedule. Empty settings never opt an existing DID in."""
import re
from functools import lru_cache
from zoneinfo import available_timezones

from odoo import api, fields, models

from .telephony_queue import ANNOUNCEMENTS
from odoo.addons.liwan_api.controllers.common import ApiError

CLOSED_TYPES = (('extension', 'Extension'), ('queue', 'Queue'), ('announcement', 'Announcement'), ('hangup', 'Hang up'))


TIMEZONE_IDENTIFIER = re.compile(r'^[A-Za-z][A-Za-z0-9_+.-]*(?:/[A-Za-z0-9_+.-]+)*$')
PSEUDO_TIMEZONES = frozenset({'Factory', 'localtime', 'posixrules'})


@lru_cache(maxsize=1)
def customer_timezones():
    """System IANA catalog, cached per worker, without operator-only pseudo-zones."""
    return frozenset(available_timezones()) - PSEUDO_TIMEZONES


def valid_timezone(value):
    return (
        isinstance(value, str) and 1 <= len(value) <= 100
        and TIMEZONE_IDENTIFIER.fullmatch(value) is not None
        and all(part not in {'.', '..'} for part in value.split('/'))
        and value in customer_timezones()
    )


def default_timezone(env):
    candidate = env.company.partner_id.tz
    return candidate if valid_timezone(candidate) else 'Asia/Riyadh'


def check_windows(windows, field, env):
    """The same half-open ranges for weekly and dated windows; adjacent windows are valid."""
    previous_end = -1
    for start, end in sorted(windows):
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= 1440 or start < previous_end:
            raise ApiError(422, 'invalid', env._('Windows must be increasing local minutes without overlap.'), field=field)
        previous_end = end


class LiwanTelephonyBusinessHours(models.Model):
    _name = 'liwan.telephony.business.hours'
    _description = 'Telephony company business hours'
    _liwan_scope = 'company'
    _check_company_auto = True

    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    timezone = fields.Char(required=True, default=lambda self: default_timezone(self.env))
    revision = fields.Integer(required=True, default=1)
    weekly_ids = fields.One2many('liwan.telephony.hours.weekly', 'hours_id')
    exception_ids = fields.One2many('liwan.telephony.hours.exception', 'hours_id')
    closed_type = fields.Selection(CLOSED_TYPES)
    closed_extension_id = fields.Many2one('liwan.telephony.extension', ondelete='restrict', check_company=True)
    closed_queue_id = fields.Many2one('liwan.telephony.queue', ondelete='restrict', check_company=True)
    closed_announcement = fields.Selection(ANNOUNCEMENTS)

    _company_unique = models.Constraint('UNIQUE(company_id)', 'Each company has one telephony schedule.')
    _revision_positive = models.Constraint('CHECK(revision > 0)', 'A schedule revision is positive.')
    _closed_target = models.Constraint(
        "CHECK((closed_extension_id IS NOT NULL) = (closed_type IS NOT DISTINCT FROM 'extension')"
        " AND (closed_queue_id IS NOT NULL) = (closed_type IS NOT DISTINCT FROM 'queue')"
        " AND (closed_announcement IS NOT NULL) = (closed_type IS NOT DISTINCT FROM 'announcement'))",
        'The closed destination must match its type.',
    )

    @api.constrains('timezone', 'closed_type', 'closed_extension_id', 'closed_queue_id')
    def _check_configuration(self):
        for hours in self:
            if not valid_timezone(hours.timezone):
                raise ApiError(422, 'invalid', self.env._('timezone must be an IANA timezone.'), field='timezone')
            for target in (hours.closed_extension_id, hours.closed_queue_id):
                if target and (target.company_id != hours.company_id or not target.active):
                    raise ApiError(422, 'invalid', self.env._('The closed destination must be active and belong to this company.'), field='closedDestination')
            if not hours.closed_type and self.env['liwan.telephony.line.number'].search_count([
                ('company_id', '=', hours.company_id.id), ('follow_business_hours', '=', True),
            ]):
                raise ApiError(422, 'invalid', self.env._('A number follows these hours. Configure its closed destination first.'), field='closedDestination')

    def write(self, vals):
        # Odoo's write lock serializes concurrent edits; competing snapshots must not share a revision.
        for hours in self:
            hours.lock_for_update()
            hours.invalidate_recordset(['revision'])
            super(LiwanTelephonyBusinessHours, hours).write({**vals, 'revision': hours.revision + 1})
        return True

    @api.ondelete(at_uninstall=False)
    def _unlink_except_followed(self):
        if self.env['liwan.telephony.line.number'].search_count([
            ('company_id', 'in', self.company_id.ids), ('follow_business_hours', '=', True),
        ]):
            raise ApiError(422, 'invalid', self.env._('A number follows these business hours. Change the number first.'))

    def _liwan_agent_payload(self):
        self.ensure_one()
        target = None
        if self.closed_type == 'extension':
            target = self.closed_extension_id.number
        elif self.closed_type == 'queue':
            target = str(self.closed_queue_id.id)
        elif self.closed_type == 'announcement':
            target = self.closed_announcement
        return {
            'database': self.env.cr.dbname, 'revision': self.revision, 'timezone': self.timezone,
            'weekly': [{'day': row.day, 'start_minute': row.start_minute, 'end_minute': row.end_minute} for row in self.weekly_ids],
            'exceptions': [{'date': row.date.isoformat(), 'windows': [{'start_minute': window.start_minute, 'end_minute': window.end_minute} for window in row.window_ids]} for row in self.exception_ids],
            'closed_destination': {'type': self.closed_type, 'target': target} if self.closed_type else None,
        }

    def _liwan_queue_agent_push(self):
        self.ensure_one()
        if self.closed_extension_id:
            self.closed_extension_id._liwan_queue_agent_push()
        if self.closed_queue_id:
            self.closed_queue_id._liwan_queue_agent_push()
        self.env['liwan.telephony.agent']._liwan_request_after_commit('PUT', f'/routing/hours/{self.company_id.id}', self._liwan_agent_payload())


class LiwanTelephonyHoursWeekly(models.Model):
    _name = 'liwan.telephony.hours.weekly'
    _description = 'Telephony weekly business window'
    _liwan_scope = 'company'
    _order = 'day, start_minute'

    hours_id = fields.Many2one('liwan.telephony.business.hours', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='hours_id.company_id', store=True, index=True)
    day = fields.Integer(required=True)
    start_minute = fields.Integer(required=True)
    end_minute = fields.Integer(required=True)
    _window_range = models.Constraint('CHECK(day BETWEEN 0 AND 6 AND start_minute >= 0 AND start_minute < end_minute AND end_minute <= 1440)', 'A weekly window must be a valid weekday and local minute range.')

    @api.constrains('hours_id', 'day', 'start_minute', 'end_minute')
    def _check_overlap(self):
        for row in self:
            check_windows([(window.start_minute, window.end_minute) for window in row.hours_id.weekly_ids if window.day == row.day], 'weekly', self.env)


class LiwanTelephonyHoursException(models.Model):
    _name = 'liwan.telephony.hours.exception'
    _description = 'Telephony dated business hours exception'
    _liwan_scope = 'company'
    _order = 'date'

    hours_id = fields.Many2one('liwan.telephony.business.hours', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='hours_id.company_id', store=True, index=True)
    date = fields.Date(required=True)
    window_ids = fields.One2many('liwan.telephony.hours.exception.window', 'exception_id')
    _date_unique = models.Constraint('UNIQUE(hours_id, date)', 'A date has one exception.')


class LiwanTelephonyHoursExceptionWindow(models.Model):
    _name = 'liwan.telephony.hours.exception.window'
    _description = 'Telephony dated business window'
    _liwan_scope = 'company'
    _order = 'start_minute'

    exception_id = fields.Many2one('liwan.telephony.hours.exception', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='exception_id.company_id', store=True, index=True)
    start_minute = fields.Integer(required=True)
    end_minute = fields.Integer(required=True)
    _window_range = models.Constraint('CHECK(start_minute >= 0 AND start_minute < end_minute AND end_minute <= 1440)', 'A dated window must be a valid local minute range.')

    @api.constrains('exception_id', 'start_minute', 'end_minute')
    def _check_overlap(self):
        for row in self:
            check_windows([(window.start_minute, window.end_minute) for window in row.exception_id.window_ids], 'exceptions', self.env)
