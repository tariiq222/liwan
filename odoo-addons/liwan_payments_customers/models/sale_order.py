# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models
from odoo.exceptions import AccessError

from odoo.addons.liwan_core.models.protected_write import is_marked_write
from odoo.addons.liwan_customers.models.access_service import CUSTOMERS_ERASE

# Precommit marker set solely by ``liwan.customers.privacy.hooks._liwan_subject_erase`` while clearing personal
# signature fields on ``sale.order`` during PDPL customer erasure.
PRIVACY_ORDER_MARKER = 'liwan_payments_customers.privacy_order_ids'
ORDER_PERSONAL_FIELDS = frozenset({'signed_by', 'signature'})
ERASE_GROUP = 'liwan_customers.group_cap_customers_erase'


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    def write(self, vals):
        """Ensure ``group_cap_customers_erase`` never widens ``sale.order`` writes outside marked PDPL signature erasure."""
        if not self.env.is_superuser() and not self.env.user.has_group('base.group_system') and self:
            if PRIVACY_ORDER_MARKER in self.env.cr.precommit.data:
                service = self.env['liwan.access.service']
                if not (
                    is_marked_write(self, PRIVACY_ORDER_MARKER, ORDER_PERSONAL_FIELDS, vals)
                    and all(
                        service._liwan_has_capability(self.env.user, CUSTOMERS_ERASE, company=company)
                        for company in self.mapped('company_id')
                    )
                ):
                    msg = 'use_liwan_privacy_erase:sale_order_write:%s' % ','.join(sorted(vals))
                    raise AccessError(msg)
            elif self.env.user.has_group(ERASE_GROUP):
                allowed = set(self.env['ir.rule']._liwan_non_erase_sale_write_companies())
                if any(company.id not in allowed for company in self.mapped('company_id')):
                    msg = 'use_liwan_privacy_erase:sale_order_write:%s' % ','.join(sorted(vals))
                    raise AccessError(msg)
        return super().write(vals)
