# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.fields import Domain

from .access_service import SETTINGS_MANAGE
from .purchase_approval_constants import KIND


class PurchaseApprovalIrRule(models.Model):
    """Who sees the purchase approval process, and nothing more of the shared engine.

    The settings manager sees the company's purchase process in any state, so a draft in the making is theirs to
    publish. A request stays visible to its requester and its participants alone (the engine's own fence): the order
    carries what its readers need of it, so no widening of the requests is made here.
    """

    _inherit = 'ir.rule'

    @api.model
    def _liwan_fresh_company_domain(self, model_name, mode):
        domain = super()._liwan_fresh_company_domain(model_name, mode)
        if self.env.su or model_name not in ('liwan.operation.process', 'liwan.operation.process.step'):
            return domain
        service = self.env['liwan.access.service']
        companies = sorted(set(service._liwan_operation_capability_company_ids(SETTINGS_MANAGE)) & set(service._liwan_scoped_company_ids()))
        prefix = 'process_id.' if model_name.endswith('.step') else ''
        return domain | (Domain(prefix + 'execution_kind', '=', KIND) & Domain('company_id', 'in', companies))
