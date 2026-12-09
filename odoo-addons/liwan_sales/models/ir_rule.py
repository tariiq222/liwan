# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.fields import Domain


class LiwanSalesIrRule(models.Model):
    _inherit = 'ir.rule'

    @api.model
    def _liwan_non_erase_sale_order_write_domains(self):
        """Preserve ``rule_sales_order_assign_write`` when stripping ``customers.erase`` on ordinary writes."""
        parent = getattr(super(), '_liwan_non_erase_sale_order_write_domains', None)
        domains = list(parent()) if parent else []
        if self.env.user.has_group('liwan_sales.group_cap_sales_documents_assign'):
            domains.append(Domain('company_id', 'in', self.env.user.liwan_sales_assign_company_ids.ids))
        return domains
