# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models
from odoo.exceptions import LockError

from odoo.addons.liwan_api.controllers.common import ApiError


class LiwanHrRevisioned(models.AbstractModel):
    """A record with a revision its writer must have read, and the row lock taken before the two are compared."""

    _name = 'liwan.hr.revisioned'
    _description = 'LiwanOS HR record with a revision'

    revision = fields.Integer(required=True, default=1)

    _revision_positive = models.Constraint('CHECK(revision > 0)', 'a saved revision must be positive')

    def _liwan_lock(self):
        """Lock this row and re-read it; a row another request holds answers 409.

        An empty record (nothing saved yet) has no row to lock.
        """
        try:
            self.lock_for_update(allow_referencing=True)
        except LockError:
            raise ApiError(409, 'conflict', 'another change to this record is in progress; try again') from None
        self.invalidate_recordset()


class LiwanHrPayrollRevisioned(models.AbstractModel):
    """A payroll record whose writer or approver must have read it as it stands: every write raises its revision."""

    _name = 'liwan.hr.payroll.revisioned'
    _inherit = ['liwan.hr.revisioned']
    _description = 'LiwanOS HR payroll record with a revision'

    def write(self, vals):
        """Raise the revision of each record with the write itself, so no route or method changes one silently."""
        if not vals:
            return super().write(vals)
        for record in self:
            super(LiwanHrPayrollRevisioned, record).write({**vals, 'revision': record.revision + 1})
        return True
