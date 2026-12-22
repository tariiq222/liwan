# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .constants import INTEGRATION_USER
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

PERMISSIONS = frozenset({'integrations.read', 'integrations.manage'})
# The message and call logs hold customer numbers and message text: no built-in role and no legacy group carries
# these, an administrator grants them through a role (owner decision 2026-11-20). They depend on nothing and nothing
# implies them.
LOG_PERMISSIONS = frozenset({'integrations.log.read'})
PERMISSION_DEPENDENCIES = {
    'integrations.manage': {'integrations.read'},
}


class LiwanIntegrationsAccessService(models.AbstractModel):
    _inherit = 'liwan.access.service'

    @api.model
    def _liwan_capability_definitions(self):
        return super()._liwan_capability_definitions() + tuple(
            {'key': key, 'owner': 'liwan_integrations_sa'} for key in sorted(PERMISSIONS | LOG_PERMISSIONS)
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
        role = 'liwan_core.role_system_admin'
        grants[role] = grants.get(role, set()) | PERMISSIONS
        return grants

    @api.model
    def _liwan_legacy_capability_keys(self, user):
        keys = super()._liwan_legacy_capability_keys(user)
        if user.has_group('liwan_core.group_access_admin'):
            keys |= PERMISSIONS
        return keys

    @api.model
    def _liwan_integration_user_id(self):
        return self.env['ir.model.data']._xmlid_to_res_id(INTEGRATION_USER, raise_if_not_found=False)

    @api.model
    def _liwan_acting_integration_user(self):
        """The request acts as the inactive machine identity of integration keys itself."""
        user = self.env.user
        return not self.env.su and not user.active and user.id == self._liwan_integration_user_id()

    @api.model
    def _liwan_technical_user_ids(self):
        """The machine identity of integration keys: out of every administrator's reach and listed nowhere."""
        ids = super()._liwan_technical_user_ids()
        user_id = self._liwan_integration_user_id()
        return ids | {user_id} if user_id else ids

    @api.model
    def _liwan_membership_company_ids(self, user=None):
        """The machine identity's companies come from its record: it holds no read access to users or companies.

        ``api_handler`` resolves the working company of an integration request through this, so the request runs in
        its key's company (``models/ir_http.py``).
        """
        if (user or self.env.user) == self.env.user and self._liwan_acting_integration_user():
            return self.env.user.company_ids.filtered('active').ids
        return super()._liwan_membership_company_ids(user)

    @api.model
    def _liwan_assert_user_scope(self, user):
        """The machine identity is out of every access administrator's reach: a request about it answers like a
        missing user."""
        if user and user.id == self._liwan_integration_user_id():
            code, msg = 'not_found', 'user does not exist'
            raise LiwanAccessRule(code, msg, status=404)
        return super()._liwan_assert_user_scope(user)

    @api.model
    def _liwan_assert_account_reactivation(self, user):
        if user.id == self._liwan_integration_user_id():
            code, msg = 'protected_user', 'this account cannot be reactivated'
            raise LiwanAccessRule(code, msg, status=403)
        return super()._liwan_assert_account_reactivation(user)

    @api.model
    def _liwan_account_user_domain(self, filters):
        domain = super()._liwan_account_user_domain(filters)
        user_id = self._liwan_integration_user_id()
        return [*domain, ('id', '!=', user_id)] if user_id else domain

    @api.model
    def _liwan_model_company_ids(self, model_name, operation):
        """The machine identity of integration keys holds its native ACLs in the companies of its request.

        The fresh company fence projects capability groups per company, and keeps an identity's native ACLs in its
        home company only; the machine identity holds no capability and serves every company. Its group's ACL rows
        (and those its owning applications add) therefore apply in ``env.companies``: every company while the auth
        method looks a key up, then only the key's company once the request is pinned to it. Nothing else changes:
        a model without an ACL row for the identity's groups stays closed in every company.
        """
        if not self._liwan_acting_integration_user():
            return super()._liwan_model_company_ids(model_name, operation)
        access = self.env['ir.model.access']._get_access_groups(model_name, operation)
        return self.env.companies.ids if access.matches(set(self.env.user._get_group_ids())) else []
