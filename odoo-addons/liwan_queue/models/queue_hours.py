# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models

# Inclusive (min, max) of each column of an interval; the database CHECKs read it.
HOURS_RANGES = {'weekday': (0, 6), 'from_minute': (0, 1439), 'to_minute': (1, 1440)}


class LiwanQueueHours(models.Model):
    """A weekly issuing interval of a branch, or of one service of it; a night interval is two rows.

    A service with rows of its own ignores the branch rows. No rows at all means always open.
    """

    _name = 'liwan.queue.hours'
    _description = 'LiwanOS queue issuing hours'
    _liwan_scope = 'company'
    _order = 'weekday, from_minute, id'
    _check_company_auto = True

    company_id = fields.Many2one(
        'res.company', required=True, index=True, ondelete='cascade', default=lambda self: self.env.company,
    )
    queue_id = fields.Many2one('liwan.queue.queue', index=True, ondelete='cascade', check_company=True)
    weekday = fields.Integer(required=True, help='0 is Monday.')
    from_minute = fields.Integer(required=True)
    to_minute = fields.Integer(required=True)

    _weekday_range = models.Constraint('CHECK(weekday BETWEEN %d AND %d)' % HOURS_RANGES['weekday'], 'the weekday is 0 to 6')
    _minute_range = models.Constraint(
        'CHECK(from_minute BETWEEN %d AND %d AND to_minute BETWEEN %d AND %d)'
        % (*HOURS_RANGES['from_minute'], *HOURS_RANGES['to_minute']),
        'the minutes are within one day',
    )
    _ends_after_start = models.Constraint('CHECK(to_minute > from_minute)', 'the interval must end after it starts')

    @api.model
    def _liwan_day(self, queue, now=None):
        """The rows that govern QUEUE, those of them for the branch's today, and the minute of the day there."""
        company = queue.company_id
        rows = (
            self.search([('company_id', '=', company.id), ('queue_id', '=', queue.id)])
            or self.search([('company_id', '=', company.id), ('queue_id', '=', False)])
        )
        local = self.env['liwan.queue.settings']._liwan_local_now(company, now)
        today = rows.filtered(lambda row: row.weekday == local.weekday())
        return rows, today, local.hour * 60 + local.minute

    @api.model
    def _liwan_issuing_open(self, queue, now=None):
        rows, today, minute = self._liwan_day(queue, now)
        return not rows or any(row.from_minute <= minute < row.to_minute for row in today)

    @api.model
    def _liwan_closing_minute(self, queue, now=None):
        """The minute of today at which the hours of QUEUE ended, or None while they have not."""
        _rows, today, minute = self._liwan_day(queue, now)
        closing = max(today.mapped('to_minute'), default=None)
        return closing if closing is not None and minute >= closing else None
