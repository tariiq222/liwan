# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

PROVIDERS_MANAGE = 'payments.providers.manage'
LINKS_MANAGE = 'payments.links.manage'
# A pay link needs, besides LINKS_MANAGE, the finance capability to read invoices in the document's company
# (checked by `holds_link_authority`; the payments addon names the key and does not import Finance), or
# the right of a system administrator there (`administers_links`).
INVOICES_READ = 'finance.invoices.read'
SYSTEM_ADMIN = 'access.roles.manage'
SETTINGS_MANAGE = 'payments.settings.manage'
ORDERS_READ = 'payments.orders.read'
# Recording a refund moves the tenant's money: no other capability implies it and no built-in role
# holds it; a system admin gives it to a role (owner decision 2026-10-29).
REFUND = 'payments.refund'
ADMIN_PERMISSIONS = frozenset({PROVIDERS_MANAGE, LINKS_MANAGE, SETTINGS_MANAGE, ORDERS_READ})
PERMISSIONS = ADMIN_PERMISSIONS | {REFUND}
# A refund is recorded from the order it refunds.
PERMISSION_DEPENDENCIES = {REFUND: {ORDERS_READ}}


def administers_links(access, company):
    """Whether the caller, in the session of ``access``, is a system administrator whom ``company`` lets create links without
    invoice access: both capabilities and the setting (``system_admin_links``) are those of ``company``, whatever company
    the session works in.
    """
    settings = access.env['liwan.payments.settings']
    return (
        access._liwan_has_capability(access.env.user, SYSTEM_ADMIN, company=company)
        and access._liwan_has_capability(access.env.user, SETTINGS_MANAGE, company=company)
        # An administrator not yet managed by roles holds the capability without the group that opens the settings row.
        and settings.has_access('read') and settings._liwan_system_admin_links(company)
    )


class LiwanPaymentsAccessService(models.AbstractModel):
    _inherit = 'liwan.access.service'

    @api.model
    def _liwan_capability_definitions(self):
        return super()._liwan_capability_definitions() + tuple(
            {'key': key, 'owner': 'liwan_payments'} for key in sorted(PERMISSIONS)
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
        grants[role] = grants.get(role, set()) | ADMIN_PERMISSIONS
        return grants

    @api.model
    def _liwan_legacy_capability_keys(self, user):
        keys = super()._liwan_legacy_capability_keys(user)
        if user.has_group('liwan_core.group_access_admin'):
            keys |= ADMIN_PERMISSIONS
        return keys
