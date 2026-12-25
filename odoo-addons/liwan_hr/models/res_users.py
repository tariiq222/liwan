# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .hr_employee import LEAVE_MANAGER_MARKER
from odoo.addons.liwan_core.models.protected_write import marked


class LiwanHrResUsers(models.Model):
    _inherit = 'res.users'

    @api.model
    def _get_on_leave_ids(self, partner=False):
        """Nobody is on leave for a tenant that may not read the leave module.

        R9: the stock method turns the presence of a user and, with ``partner``, of a partner into ``leave_online`` or
        ``leave_offline`` from raw SQL on ``hr_leave``, past every record rule, and other applications return that
        presence. It is the one place both computations ask, so the module's lock belongs here.
        """
        if not self.env['liwan.entitlement.service']._liwan_leave_readable():
            return []
        return super()._get_on_leave_ids(partner=partner)

    def _clean_leave_responsible_users(self):
        """Stock's clean-up after an employee's approver changes: only who approves for nobody any more leaves the group.

        Marked here and not around the employee's write: the savepoints of that write may clear the marks.
        """
        with marked(self.env, {LEAVE_MANAGER_MARKER: self.ids}):
            return super()._clean_leave_responsible_users()
