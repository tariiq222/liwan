# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class LiwanHrResGroups(models.Model):
    _inherit = 'res.groups'

    def _liwan_support_managed_groups(self):
        """The time-off responsible group, which stock gives to whoever an employee's manager becomes and takes back.

        Stock writes it as a side effect of naming the manager, which the approval fence decides (``hr.employee``), so the
        account fence always lets it pass. The exemption looks at nothing else: support can also add or remove a member
        of this group directly through the ORM, without naming a manager and whatever the customer's switch says.
        """
        responsible = self.env.ref('hr_holidays.group_hr_holidays_responsible', raise_if_not_found=False)
        return super()._liwan_support_managed_groups() | (self & (responsible or self.browse()))
