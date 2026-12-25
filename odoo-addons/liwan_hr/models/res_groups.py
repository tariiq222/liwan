# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models

from .hr_employee import LEAVE_MANAGER_MARKER


class LiwanHrResGroups(models.Model):
    _inherit = 'res.groups'

    def _liwan_support_managed_groups(self, users):
        """The time-off responsible group, which stock gives to whoever an employee's time-off approver becomes and takes
        from who no longer is one.

        Only while stock does that: ``hr.employee`` and ``hr.department`` mark the approver or manager their write names,
        which the approval fence allows support or not, and ``res.users`` marks the ones stock's own clean-up looks at. Any
        other change of a member is refused, whatever the customer's switch says.
        """
        managed = super()._liwan_support_managed_groups(users)
        marked_ids = self.env.cr.precommit.data.get(LEAVE_MANAGER_MARKER, ())
        if any(user.id not in marked_ids for user in users):
            return managed
        responsible = self.env.ref('hr_holidays.group_hr_holidays_responsible', raise_if_not_found=False)
        return managed | (self & (responsible or self.browse()))
