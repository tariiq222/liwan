# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The approvals of an HR module the tenant does not hold stay out of the shared approval engine's lists.

The operations application is always included and reads every request the caller may see, so without this fence it would
still name the leaves and the expense claims of a module that is off.
"""
from odoo import api, models
from odoo.fields import Domain

from .entitlement_service import LEAVE_FEATURES
from .expense_constants import KIND as EXPENSE_KIND
from .leave_approval_constants import KIND as LEAVE_KIND

# The features an execution kind belongs to: the ones its own routes ask for.
KIND_FEATURES = {LEAVE_KIND: LEAVE_FEATURES, EXPENSE_KIND: ('hr.enabled', 'hr.expenses')}
# The approval engine's models, with the path from each to its execution kind.
KIND_PATHS = {
    'liwan.operation.process': 'execution_kind',
    'liwan.operation.process.step': 'process_id.execution_kind',
    'liwan.operation.request': 'execution_kind',
    'liwan.operation.event': 'request_id.execution_kind',
}


class LiwanHrModuleApprovalsIrRule(models.Model):
    _inherit = 'ir.rule'

    @api.model
    def _liwan_fresh_company_domain(self, model_name, mode):
        # Loaded after the leave and expense rules, so nothing they open by capability is left out of the fence.
        domain = super()._liwan_fresh_company_domain(model_name, mode)
        if self.env.su or model_name not in KIND_PATHS:
            return domain
        entitlement = self.env['liwan.entitlement.service']
        closed = [
            kind for kind, features in KIND_FEATURES.items()
            if not all(entitlement._liwan_feature_read(key) for key in features)
        ]
        return domain & Domain(KIND_PATHS[model_name], 'not in', closed) if closed else domain
