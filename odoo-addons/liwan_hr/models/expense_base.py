# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.tools import SQL

from .expense_constants import WRITE_CONTEXT, WRITE_TOKEN
from odoo.addons.liwan_api.controllers.common import ApiError


class LiwanHrExpenseRevisioned(models.AbstractModel):
    """What the expense and custody records share: a revision a writer must read before saving, and the capability test."""

    _name = 'liwan.hr.expense.revisioned'
    _inherit = ['liwan.hr.revisioned']
    _description = 'LiwanOS HR expense record with a revision'

    @api.model
    def _liwan_can(self, key, company):
        return self.env.is_superuser() or self.env['liwan.access.service']._liwan_has_capability(
            self.env.user, key, company=company,
        )

    def _liwan_open(self):
        """The superuser, or an action method that holds the write token."""
        return self.env.is_superuser() or self.env.context.get(WRITE_CONTEXT) is WRITE_TOKEN

    def _liwan_lock(self):
        """Lock one saved row: an expense or custody action never runs on an empty record."""
        self.ensure_one()
        super()._liwan_lock()

    def _liwan_touch(self):
        """Lock this row and bump its revision, whatever the caller may write.

        A booking that relies on a row as it stands (a custody balance, an account mapping) touches it, so a concurrent
        change that read an older snapshot fails on the lock instead of passing a stale check.
        """
        self._liwan_lock()
        self.env.cr.execute(SQL('UPDATE %s SET revision = revision + 1 WHERE id = %s', SQL.identifier(self._table), self.id))
        self.invalidate_recordset(['revision'])

    def _liwan_save_or_touch(self, booked, revision, vals):
        """Save ``vals`` once the booking is done; a booking still waiting for finance only touches the row, so a stale
        snapshot cannot decide on it meanwhile."""
        return self._liwan_save(revision, vals) if booked else self._liwan_touch()

    def _liwan_save(self, revision, vals):
        """Write ``vals`` at ``revision`` and bump it; a stale revision is a 409."""
        self._liwan_lock()
        if revision != self.revision:
            raise ApiError(409, 'conflict', 'the record changed; reload before saving')
        self.write({**vals, 'revision': revision + 1})
        return self
