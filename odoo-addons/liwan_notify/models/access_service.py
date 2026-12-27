# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

# Changing the sending domain changes the identity of every outgoing email (spec 6.1): no other capability implies it
# and no built-in role holds it, system_admin included; a system admin gives it to a role.
MAIL_DOMAIN_MANAGE = 'mail.domain.manage'
MAIL_TEMPLATES_MANAGE = 'mail.templates.manage'


class LiwanNotifyAccessService(models.AbstractModel):
    _inherit = 'liwan.access.service'

    @api.model
    def _liwan_capability_definitions(self):
        return super()._liwan_capability_definitions() + (
            {'key': MAIL_DOMAIN_MANAGE, 'owner': 'liwan_notify'},
            {'key': MAIL_TEMPLATES_MANAGE, 'owner': 'liwan_notify'},
        )

    @api.model
    def _liwan_builtin_role_grants(self):
        grants = super()._liwan_builtin_role_grants()
        role = 'liwan_core.role_system_admin'
        grants[role] = grants.get(role, set()) | {MAIL_TEMPLATES_MANAGE}
        return grants

    @api.model
    def _liwan_legacy_capability_keys(self, user):
        keys = set(super()._liwan_legacy_capability_keys(user))
        if (
            user.has_group('liwan_core.group_access_admin')
            or user.has_group('liwan_core.group_customer_admin')
        ):
            keys.add(MAIL_TEMPLATES_MANAGE)
        return keys
