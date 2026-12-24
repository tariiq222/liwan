# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class LiwanHrResGroups(models.Model):
    _inherit = 'res.groups'

    def _liwan_support_managed_groups(self):
        """The time-off responsible group, which stock gives to whoever an employee's manager becomes and takes back.

        Naming the manager is what the approval fence decides (``hr.employee``): support does it only while the customer
        allows it, or for a new employee whose department already has one. The group follows that choice, and stock
        writes it first, so it passes here.
        """
        responsible = self.env.ref('hr_holidays.group_hr_holidays_responsible', raise_if_not_found=False)
        return super()._liwan_support_managed_groups() | (self & (responsible or self.browse()))
