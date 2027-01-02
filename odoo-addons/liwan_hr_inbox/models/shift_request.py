# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models

from .notification_types import SHIFT_OUTCOME_KIND
from odoo.addons.liwan_inbox.models.access_service import MANAGE_SETTINGS

SHIFTS_READ = 'hr.shifts.read'


class LiwanHrShiftRequest(models.Model):
    _inherit = 'liwan.hr.shift.request'

    def _liwan_decision_bell_kind(self, requester):
        """A settings manager who does not read HR's shifts is told in the inbox, where they asked."""
        access = self.env['liwan.access.service']
        if (not access._liwan_has_capability(requester, SHIFTS_READ, company=self.company_id)
                and access._liwan_has_capability(requester, MANAGE_SETTINGS, company=self.company_id)):
            return SHIFT_OUTCOME_KIND
        return super()._liwan_decision_bell_kind(requester)
