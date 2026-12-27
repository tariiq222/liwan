# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class HrOperationsAccessService(models.AbstractModel):
    _inherit = 'liwan.access.service'

    @api.model
    def _liwan_builtin_role_grants(self):
        # Leave requests are worked on their workflow page, which the operations application opens by read.
        grants = super()._liwan_builtin_role_grants()
        for role in ('liwan_hr.role_hr_manager', 'liwan_core.role_vendor_support'):
            grants[role] = grants.get(role, set()) | {'operations.requests.read'}
        return grants
