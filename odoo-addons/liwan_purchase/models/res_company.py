# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .purchase_approval_process import FEATURE

SEED_ARABIC = 'ar_001'


class LiwanPurchaseCompany(models.Model):
    _inherit = 'res.company'
    # Stock's own second approval of an order and its amount, which confirming an order still asks.
    _liwan_approval_fields = frozenset({'po_double_validation', 'po_double_validation_amount'})

    @api.model_create_multi
    def create(self, vals_list):
        companies = super().create(vals_list)
        companies._purchase_seed_default_process()
        return companies

    def write(self, vals):
        returning = self.filtered(lambda company: not company.active) if self.env.su and vals.get('active') is True else self.browse()
        result = super().write(vals)
        returning._purchase_seed_default_process()
        return result

    def _purchase_seed_default_process(self):
        """Publish the default purchase approval process where a company starts, or comes back, without one while the policy
        sends orders to it.

        Only provisioning (the superuser environment) seeds; the settings manager creates any other company's process. A
        read-only branch takes no process until it is reopened, and a read-only account that reopens one writes none.
        """
        service = self.env['liwan.entitlement.service']
        if (
            not self or not self.env.su or not service._liwan_feature_write(FEATURE)
            or self.env['liwan.purchase.settings']._liwan_current().order_approval == 'off'
            or service._liwan_actor_read_only(self.env.user)
        ):
            return
        processes = self.env['liwan.operation.process']
        values, steps = processes.with_context(lang=self.env['res.lang']._get_code(SEED_ARABIC) or 'en_US')._purchase_default_process()
        for company in self:
            if company.active and not company.liwan_read_only and not processes._purchase_governing_process(company):
                processes._operations_seed(company, values, steps)


class LiwanPurchaseTenantBranch(models.Model):
    _inherit = 'liwan.tenant.branch'

    def write(self, vals):
        reopening = self.filtered('read_only') if vals.get('read_only') is False else self.browse()
        result = super().write(vals)
        reopening.company_id._purchase_seed_default_process()
        return result
