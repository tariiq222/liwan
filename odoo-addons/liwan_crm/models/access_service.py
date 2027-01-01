# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_products.models.access_service import (
    PRODUCTS_MANAGE,
    PRODUCTS_PRICES_MANAGE,
    PRODUCTS_READ,
)

SETTINGS_MANAGE = 'crm.settings.manage'
MANAGER_PRODUCT_PERMISSIONS = frozenset({PRODUCTS_READ, PRODUCTS_MANAGE, PRODUCTS_PRICES_MANAGE})
AGENT_PERMISSIONS = frozenset({'crm.leads.read', 'crm.leads.work'})
PERMISSIONS = AGENT_PERMISSIONS | {
    'crm.leads.assign',
    'crm.leads.import',
    'crm.leads.export',
    'crm.discount.approve',
    'crm.settings.read',
    'crm.settings.manage',
    'crm.audit.read',
}
# Settings managers and importers always hold crm.leads.assign: a settings manager sees every opportunity
# of the company when judging stages, and an importer assigns the leads it distributes.
PERMISSION_DEPENDENCIES = {
    **{
        key: {'crm.leads.read'}
        for key in PERMISSIONS - {'crm.leads.read', 'crm.settings.read', 'crm.settings.manage', 'crm.leads.import'}
    },
    'crm.leads.import': {'crm.leads.read', 'crm.leads.assign'},
    'crm.settings.read': set(),
    'crm.settings.manage': {'crm.settings.read', 'crm.leads.assign'},
}

# The sub-feature of a key whose routes need one that the key itself does not begin with.
PERMISSION_FEATURES = {'crm.leads.import': 'crm.import', 'crm.leads.export': 'crm.export'}


class LiwanCrmAccessService(models.AbstractModel):
    _inherit = 'liwan.access.service'

    @api.model
    def _liwan_can_manage_tenant_lists(self):
        """Whether the caller holds ``crm.settings.manage`` in the working company and in the root company.

        The pipeline stages, call outcomes, lost reasons and sources bind every branch of the tenant while the
        capability is checked per company, so the manager of one branch only reads them.
        """
        root = self.env['liwan.entitlement.service']._liwan_profile().root_company_id
        return all(
            self._liwan_has_capability(self.env.user, SETTINGS_MANAGE, company=company)
            for company in (self.env.company, root)
        )

    @api.model
    def _liwan_require_tenant_lists_manage(self):
        """403 ``forbidden`` unless ``_liwan_can_manage_tenant_lists``; a refusal changes nothing."""
        if not self._liwan_can_manage_tenant_lists():
            code = 'forbidden'
            raise LiwanAccessRule(code, 'the tenant-wide CRM lists belong to the managers of the root company', status=403)

    @api.model
    def _liwan_capability_definitions(self):
        return super()._liwan_capability_definitions() + tuple(
            {'key': key, 'owner': 'liwan_crm', 'feature': PERMISSION_FEATURES.get(key)} for key in sorted(PERMISSIONS)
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
        # The manager creates and prices the products it offers as packages, through the products service (D4): the
        # built-in role keeps what the removed package routes gave it, with the read capability both require (a built-in
# role grant does not complete dependencies). A custom role must be given them.
        for role_xmlid, keys in (
            ('liwan_crm.role_crm_agent', AGENT_PERMISSIONS),
            ('liwan_crm.role_crm_manager', PERMISSIONS | MANAGER_PRODUCT_PERMISSIONS),
            ('liwan_core.role_vendor_support', PERMISSIONS | MANAGER_PRODUCT_PERMISSIONS),
        ):
            grants[role_xmlid] = grants.get(role_xmlid, set()) | keys
        return grants

    @api.model
    def _liwan_legacy_admin_roles(self):
        return [*super()._liwan_legacy_admin_roles(), 'crm_manager']
