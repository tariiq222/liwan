# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging

from odoo import api, fields, models

from .login_code import PURPOSES

_logger = logging.getLogger(__name__)

# ``near``: the budget passed its warning share. ``reached``: a send was refused because it is spent.
NEAR = 'near'
REACHED = 'reached'


class LiwanLoginCodeAlert(models.Model):
    """What Liwan operations read about the tenant's daily SMS budgets: one row per day (UTC) and purpose.

    The row opens once, when the budget nears its end, and turns ``reached`` at the first refused send, counting
    every one after it. Core owns the row and the log line; ``deploy/alerts.py`` reads it and tells the team, and a
    rank-0 addon may not call a shared service to warn about itself.
    """
    _name = 'liwan.login.code.alert'
    _description = 'LiwanOS Sign-in Code Budget Alert'
    _liwan_scope = 'tenant'
    _order = 'id desc'
    _liwan_account_exempt = 'One counter of the tenant budget a day; it names no account.'

    day = fields.Date(required=True, index=True)
    purpose = fields.Selection(
        [(value, value.replace('_', ' ')) for value in PURPOSES], required=True, default='signin',
    )
    level = fields.Selection([(NEAR, 'Near the budget'), (REACHED, 'Budget spent')], required=True, default=REACHED)
    attempts = fields.Integer(default=0, required=True)

    _day_purpose_unique = models.Constraint('UNIQUE(day, purpose)', 'One alert per day and purpose.')

    @api.model
    def _liwan_today(self, purpose):
        # The UTC date, the day the sends are counted over.
        return self.search([('day', '=', fields.Date.today()), ('purpose', '=', purpose)], limit=1)

    @api.model
    def _liwan_log_level(self, purpose, level):
        _logger.warning('liwan sign-in codes: the daily %s SMS budget is %s', purpose, level)

    @api.model
    def _liwan_open(self, purpose, level, attempts):
        self._liwan_log_level(purpose, level)
        return self.create({'day': fields.Date.today(), 'purpose': purpose, 'level': level, 'attempts': attempts})

    @api.model
    def _liwan_warn(self, purpose):
        """Record that today's budget of PURPOSE nears its end; a day that already has its row keeps it."""
        return self._liwan_today(purpose) or self._liwan_open(purpose, NEAR, 0)

    @api.model
    def _liwan_raise(self, purpose):
        """Record one send refused today; the issuing request commits it with its own refusal."""
        alert = self._liwan_today(purpose)
        if not alert:
            return self._liwan_open(purpose, REACHED, 1)
        if alert.level != REACHED:
            self._liwan_log_level(purpose, REACHED)
        alert.write({'level': REACHED, 'attempts': alert.attempts + 1})
        return alert
