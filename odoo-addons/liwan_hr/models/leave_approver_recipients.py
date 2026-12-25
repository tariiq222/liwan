# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Stock asks and tells the approvers an employee or a leave type names; vendor support is never one of them."""
from odoo import models


def _followers_without_support(records, partner_ids):
    """Stock makes the named approvers followers, who then hear of every step of the leave or the allocation."""
    support = records.env['liwan.access.service']._liwan_vendor_support_users().partner_id
    return [partner_id for partner_id in partner_ids or [] if partner_id not in support.ids]


class HrLeave(models.Model):
    _inherit = 'hr.leave'

    def _get_responsible_for_approval(self):
        service = self.env['liwan.access.service']
        return super()._get_responsible_for_approval().filtered(lambda user: not service._liwan_is_vendor_support(user))

    def message_subscribe(self, partner_ids=None, subtype_ids=None):
        return super().message_subscribe(
            partner_ids=_followers_without_support(self, partner_ids), subtype_ids=subtype_ids,
        )

    def message_notify(self, *, partner_ids=False, **kwargs):
        """Stock tells the named approvers of a refusal or a cancellation here, past `_get_responsible_for_approval`."""
        named = self.employee_id.leave_manager_id | self.holiday_status_id.responsible_ids
        support = named.filtered(self.env['liwan.access.service']._liwan_is_vendor_support).partner_id
        recipients = [partner_id for partner_id in partner_ids or [] if partner_id not in support.ids]
        if partner_ids and not recipients:
            return self.env['mail.message']
        return super().message_notify(partner_ids=recipients, **kwargs)


class HrLeaveAllocation(models.Model):
    _inherit = 'hr.leave.allocation'

    def _get_responsible_for_approval(self):
        service = self.env['liwan.access.service']
        return super()._get_responsible_for_approval().filtered(lambda user: not service._liwan_is_vendor_support(user))

    def message_subscribe(self, partner_ids=None, subtype_ids=None):
        return super().message_subscribe(
            partner_ids=_followers_without_support(self, partner_ids), subtype_ids=subtype_ids,
        )
