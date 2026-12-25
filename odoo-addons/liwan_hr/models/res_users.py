# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models

from .hr_employee import LEAVE_MANAGER_MARKER
from odoo.addons.liwan_core.models.protected_write import marked


class LiwanHrResUsers(models.Model):
    _inherit = 'res.users'

    def _clean_leave_responsible_users(self):
        """Stock's clean-up after an employee's approver changes: only who approves for nobody any more leaves the group.

        Marked here and not around the employee's write: the savepoints of that write may clear the marks.
        """
        with marked(self.env, {LEAVE_MANAGER_MARKER: self.ids}):
            return super()._clean_leave_responsible_users()
