# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class LiwanHrResGroups(models.Model):
    _inherit = 'res.groups'

    def _liwan_support_managed_groups(self):
        """The time-off responsible group, which stock gives to whoever an employee's manager becomes and takes back.

        Support still names managers as it always did, although that adds a group to another person's account. Open
        question to the owner: whether support may name one. Closing it means removing this method.
        """
        responsible = self.env.ref('hr_holidays.group_hr_holidays_responsible', raise_if_not_found=False)
        return super()._liwan_support_managed_groups() | (self & (responsible or self.browse()))
