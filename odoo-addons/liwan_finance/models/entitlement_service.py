# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .res_company import ZATCA_ROOT_COPY_CONTEXT, ZATCA_ROOT_COPY_TOKEN


class LiwanFinanceEntitlementService(models.AbstractModel):
    _inherit = 'liwan.entitlement.service'

    @api.model
    def _liwan_read_only_allowances(self):
        # A read-only branch follows its root into another ZATCA environment, its journals included.
        allowances = super()._liwan_read_only_allowances()
        return {**allowances, 'seed': {**allowances['seed'], ZATCA_ROOT_COPY_CONTEXT: ZATCA_ROOT_COPY_TOKEN}}
