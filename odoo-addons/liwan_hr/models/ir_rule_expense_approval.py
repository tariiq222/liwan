# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.fields import Domain

from .expense_constants import KIND

STAFF_CAPABILITIES = ('hr.expenses.approve', 'hr.expenses.config')


class LiwanHrExpenseApprovalIrRule(models.Model):
    _inherit = 'ir.rule'

    @api.model
    def _liwan_fresh_company_domain(self, model_name, mode):
        domain = super()._liwan_fresh_company_domain(model_name, mode)
        if self.env.su or model_name not in ('liwan.operation.process', 'liwan.operation.process.step', 'liwan.operation.request'):
            return domain
        service = self.env['liwan.access.service']
        scoped = set(service._liwan_scoped_company_ids())
        prefix = 'process_id.' if model_name.endswith('.step') else ''
        if model_name != 'liwan.operation.request':
            # Whoever configures expenses sees the company's expense processes in any state.
            companies = sorted(set(service._liwan_operation_capability_company_ids('hr.expenses.config')) & scoped)
            domain |= Domain(prefix + 'execution_kind', '=', KIND) & Domain('company_id', 'in', companies)
        if mode != 'read' or model_name != 'liwan.operation.request':
            return domain
        # The approvers read the company's expense approval requests, as they read its claims. Read only: the
        # widening grants no write on a request, whose decisions the engine's own guard authorizes.
        staff = set()
        for key in STAFF_CAPABILITIES:
            staff.update(service._liwan_operation_capability_company_ids(key))
        return domain | (Domain('execution_kind', '=', KIND) & Domain('company_id', 'in', sorted(staff & scoped)))
