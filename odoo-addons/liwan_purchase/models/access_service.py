# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from odoo.addons.liwan_customers.models.access_service import (
    CUSTOMERS_MANAGE,
    CUSTOMERS_READ,
)

READ = 'purchase.orders.read'
ORDERS_MANAGE = 'purchase.orders.manage'
ORDERS_APPROVE = 'purchase.orders.approve'
RECEIPTS_MANAGE = 'purchase.receipts.manage'
SETTINGS_MANAGE = 'purchase.settings.manage'

BUYER_PERMISSIONS = frozenset({READ, ORDERS_MANAGE})
RECEIVER_PERMISSIONS = frozenset({READ, RECEIPTS_MANAGE})
PERMISSIONS = BUYER_PERMISSIONS | RECEIVER_PERMISSIONS | {ORDERS_APPROVE, SETTINGS_MANAGE}
# The manager also adds and edits vendors, which are parties of the customers service, so the right covers customers too
# (owner decision 2026-12-27). Neither the buyer, the receiver nor vendor support holds it through this application.
MANAGER_GRANTS = PERMISSIONS | {CUSTOMERS_READ, CUSTOMERS_MANAGE}
PERMISSION_DEPENDENCIES = {
    key: {READ} for key in (ORDERS_MANAGE, ORDERS_APPROVE, RECEIPTS_MANAGE, SETTINGS_MANAGE)
}
# The capabilities whose holder acts on an order in the ORM (a write), whatever the action: the buyer writes it, the
# receiver records what arrived (and the chatter of that), the approver decides it.
WRITE_PERMISSIONS = frozenset({ORDERS_MANAGE, ORDERS_APPROVE, RECEIPTS_MANAGE})
# The capabilities whose holder changes the lines of an order: the approver decides an order, never what it holds.
LINE_WRITE_PERMISSIONS = frozenset({ORDERS_MANAGE, RECEIPTS_MANAGE})


class LiwanPurchaseAccessService(models.AbstractModel):
    _inherit = 'liwan.access.service'

    @api.model
    def _liwan_capability_definitions(self):
        return super()._liwan_capability_definitions() + tuple(
            {'key': key, 'owner': 'liwan_purchase'} for key in sorted(PERMISSIONS)
        )

    @api.model
    def _liwan_permission_dependencies(self):
        dependencies = super()._liwan_permission_dependencies()
        for key, required in PERMISSION_DEPENDENCIES.items():
            dependencies[key] = dependencies.get(key, set()) | required
        return dependencies

    @api.model
    def _liwan_builtin_role_grants(self):
        grants = super()._liwan_builtin_role_grants()
        for role_xmlid, keys in (
            ('liwan_purchase.role_purchase_buyer', BUYER_PERMISSIONS),
            ('liwan_purchase.role_purchase_receiver', RECEIVER_PERMISSIONS),
            ('liwan_purchase.role_purchase_manager', MANAGER_GRANTS),
            ('liwan_core.role_vendor_support', PERMISSIONS),
        ):
            grants[role_xmlid] = grants.get(role_xmlid, set()) | keys
        return grants

    @api.model
    def _liwan_legacy_admin_roles(self):
        return [*super()._liwan_legacy_admin_roles(), 'purchase_manager']
