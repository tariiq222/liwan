# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

# The expense officer books claims and custody, so with finance installed the role also reads and posts the entries
# and payments those bookings make. Only here do the HR and finance capabilities meet.
EXPENSE_OFFICER_FINANCE_PERMISSIONS = frozenset({
    'finance.journals.read', 'finance.invoices.read', 'finance.entries.read', 'finance.entries.manage',
    'finance.entries.post', 'finance.payments.read', 'finance.payments.manage', 'finance.payments.post',
})


class LiwanAccessService(models.AbstractModel):
    _inherit = 'liwan.access.service'

    @api.model
    def _liwan_builtin_role_grants(self):
        grants = super()._liwan_builtin_role_grants()
        role_xmlid = 'liwan_hr.role_expense_officer'
        grants[role_xmlid] = grants.get(role_xmlid, set()) | EXPENSE_OFFICER_FINANCE_PERMISSIONS
        return grants
