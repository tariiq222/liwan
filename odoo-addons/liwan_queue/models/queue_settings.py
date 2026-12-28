# Part of Odoo. See LICENSE file for full copyright and licensing details.
import secrets
from datetime import UTC, timedelta
from zoneinfo import ZoneInfo, available_timezones

from odoo import api, fields, models
from odoo.exceptions import ValidationError

POINT_WORDS = {
    'window': ('شباك', 'Window'),
    'clinic': ('عيادة', 'Clinic'),
    'room': ('غرفة', 'Room'),
    'desk': ('مكتب', 'Desk'),
    'counter': ('كاونتر', 'Counter'),
}
POINT_WORD_CHOICES = tuple((key, en) for key, (_ar, en) in POINT_WORDS.items()) + (('custom', 'Custom'),)
DEFAULT_TIMEZONE = 'Asia/Riyadh'
# The zones a branch may choose: the system catalogue without its entries that name no customer's clock.
TIMEZONES = frozenset(available_timezones()) - {'Factory', 'localtime', 'posixrules'}
# Inclusive (min, max) of every numeric setting of the branch, a service or a priority; the database CHECKs read it.
INTEGER_RANGES = {
    'recall_limit': (1, 5),
    'booked_ratio': (1, 10),
    'window_before_minutes': (0, 120),
    'window_after_minutes': (0, 120),
    'long_wait_minutes': (0, 240),
    'weight': (1, 100),
}
# The branch settings while the company has saved no row.
DEFAULTS = {
    'timezone': False,
    'default_point_word': 'window',
    'point_word_custom_ar': False,
    'point_word_custom_en': False,
    'recall_limit': 3,
    'transfer_position': 'keep_time',
    'closing_policy': 'serve_remaining',
    'numbering_reset': 'daily',
    'numbering_reset_from': False,
    'display_identity': 'number',
    'show_estimated_wait': False,
    'kiosk_walk_in': 'allowed',
    'mobile_issuing': False,
    'announcement_language': 'ar',
    'ticket_heading_ar': False,
    'ticket_heading_en': False,
    'ticket_footer_ar': False,
    'ticket_footer_en': False,
    'ticket_paper': '80mm',
    'ticket_output': 'print',
}


def _range_check(name):
    low, high = INTEGER_RANGES[name]
    return models.Constraint('CHECK(%s BETWEEN %d AND %d)' % (name, low, high), '%s must be between %d and %d' % (name, low, high))


class LiwanQueueSettings(models.Model):
    """One company's (branch's) queue policy.

    ``numbering_reset`` applies from the branch day ``numbering_reset_from``; the other value applies before it, so a
    change never renumbers the day it is made on.
    """

    _name = 'liwan.queue.settings'
    _description = 'LiwanOS queue settings'
    _liwan_scope = 'company'
    _liwan_approval_exempt = 'How tickets are issued, called and shown: nobody approves through it.'

    company_id = fields.Many2one(
        'res.company', required=True, index=True, ondelete='cascade', default=lambda self: self.env.company,
    )
    revision = fields.Integer(required=True, default=1)
    public_token = fields.Char(required=True, copy=False, default=lambda self: secrets.token_urlsafe(24))
    timezone = fields.Char()
    default_point_word = fields.Selection(POINT_WORD_CHOICES, required=True, default=DEFAULTS['default_point_word'])
    point_word_custom_ar = fields.Char()
    point_word_custom_en = fields.Char()
    recall_limit = fields.Integer(required=True, default=DEFAULTS['recall_limit'])
    transfer_position = fields.Selection(
        [('keep_time', 'Keep time'), ('end', 'End of the queue')],
        required=True, default=DEFAULTS['transfer_position'],
    )
    closing_policy = fields.Selection(
        [('serve_remaining', 'Serve remaining'), ('cancel_at_close', 'Cancel at close')],
        required=True, default=DEFAULTS['closing_policy'],
    )
    numbering_reset = fields.Selection(
        [('daily', 'Daily'), ('never', 'Never')], required=True, default=DEFAULTS['numbering_reset'],
    )
    numbering_reset_from = fields.Date(readonly=True, copy=False)
    display_identity = fields.Selection(
        [('number', 'Number'), ('label', 'Label')], required=True, default=DEFAULTS['display_identity'],
    )
    show_estimated_wait = fields.Boolean(default=DEFAULTS['show_estimated_wait'])
    kiosk_walk_in = fields.Selection(
        [('forbidden', 'Forbidden'), ('allowed', 'Allowed')], required=True, default=DEFAULTS['kiosk_walk_in'],
    )
    mobile_issuing = fields.Boolean(default=DEFAULTS['mobile_issuing'])
    announcement_language = fields.Selection(
        [('ar', 'Arabic'), ('en', 'English'), ('both', 'Both')],
        required=True, default=DEFAULTS['announcement_language'],
    )
    ticket_heading_ar = fields.Char()
    ticket_heading_en = fields.Char()
    ticket_footer_ar = fields.Char()
    ticket_footer_en = fields.Char()
    ticket_paper = fields.Selection(
        [('80mm', '80mm'), ('58mm', '58mm')], required=True, default=DEFAULTS['ticket_paper'],
    )
    ticket_output = fields.Selection(
        [('print', 'Print'), ('qr', 'QR'), ('both', 'Both')], required=True, default=DEFAULTS['ticket_output'],
    )

    _company_unique = models.Constraint('UNIQUE(company_id)', 'a company has one queue settings record')
    _public_token_unique = models.Constraint('UNIQUE(public_token)', 'a public token belongs to one branch')
    _revision_positive = models.Constraint('CHECK(revision > 0)', 'a saved revision must be positive')
    _recall_limit_range = _range_check('recall_limit')

    @api.constrains('default_point_word', 'point_word_custom_ar', 'point_word_custom_en')
    def _check_custom_point_word(self):
        for row in self:
            if row.default_point_word == 'custom' and not (row.point_word_custom_ar and row.point_word_custom_en):
                raise ValidationError(self.env._('A custom point word needs both Arabic and English.'))

    @api.constrains('timezone')
    def _check_timezone(self):
        for row in self:
            if row.timezone and row.timezone not in TIMEZONES:
                raise ValidationError(self.env._('Unknown time zone.'))

    @api.model
    def _liwan_for(self, company):
        return self.search([('company_id', '=', company.id)], limit=1)

    @api.model
    def _liwan_value(self, company, name):
        row = self._liwan_for(company)
        return row[name] if row else DEFAULTS[name]

    @api.model
    def _liwan_timezone(self, company):
        return self._liwan_value(company, 'timezone') or company.partner_id.tz or DEFAULT_TIMEZONE

    @api.model
    def _liwan_local_now(self, company, now=None):
        """NOW (naive UTC, default the current time) on the clock of the branch."""
        now = now or fields.Datetime.now()
        return now.replace(tzinfo=UTC).astimezone(ZoneInfo(self._liwan_timezone(company)))

    @api.model
    def _liwan_today(self, company, now=None):
        return self._liwan_local_now(company, now).date()

    @api.model
    def _liwan_numbering_mode(self, company, day):
        row = self._liwan_for(company)
        if not row:
            return DEFAULTS['numbering_reset']
        if row.numbering_reset_from and day < row.numbering_reset_from:
            return 'never' if row.numbering_reset == 'daily' else 'daily'
        return row.numbering_reset

    @api.model_create_multi
    def create(self, vals_list):
        rows = super().create(vals_list)
        for row in rows:
            if row.numbering_reset != DEFAULTS['numbering_reset']:
                row.numbering_reset_from = self._liwan_today(row.company_id) + timedelta(days=1)
        return rows

    def write(self, vals):
        if 'numbering_reset' not in vals:
            return super().write(vals)
        for row in self:
            values = dict(vals)
            if values['numbering_reset'] != row.numbering_reset:
                today = self._liwan_today(row.company_id)
                # Going back to the mode in force today only drops the pending change.
                pending = values['numbering_reset'] != self._liwan_numbering_mode(row.company_id, today)
                values['numbering_reset_from'] = today + timedelta(days=1) if pending else False
            super(LiwanQueueSettings, row).write(values)
        return True
