# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The capabilities of the Support Desk application and the built-in roles that hold them.

An agent answers the tickets their visibility policy shows, a supervisor also dispatches and closes
them, and a manager owns the settings. Every employee may open a request of their own and follow it
(``helpdesk.requests.create`` and ``helpdesk.requests.read``), which is the self-service half of an
internal helpdesk. The vendor support account administers the application with every key while the tenant
keeps support access on, and is never one of the desk's people: no assignee, team member or leader.

The catalog grows with the pull request that first uses a key; SLA, ratings, merging and reports add
theirs when their routes exist.
"""
from odoo import api, models

READ = 'helpdesk.tickets.read'
WRITE = 'helpdesk.tickets.write'
ASSIGN = 'helpdesk.tickets.assign'
CLOSE = 'helpdesk.tickets.close'
MERGE = 'helpdesk.tickets.merge'
REQUESTS_READ = 'helpdesk.requests.read'
REQUESTS_CREATE = 'helpdesk.requests.create'
REPORTS = 'helpdesk.reports.read'
SETTINGS_READ = 'helpdesk.settings.read'
SETTINGS_MANAGE = 'helpdesk.settings.manage'

PERMISSIONS = frozenset({
    READ, WRITE, ASSIGN, CLOSE, MERGE, REPORTS, REQUESTS_READ, REQUESTS_CREATE, SETTINGS_READ, SETTINGS_MANAGE,
})
AGENT_PERMISSIONS = frozenset({READ, WRITE, REQUESTS_READ, REQUESTS_CREATE})
SELF_SERVICE_PERMISSIONS = frozenset({REQUESTS_READ, REQUESTS_CREATE})
SUPERVISOR_PERMISSIONS = AGENT_PERMISSIONS | {ASSIGN, CLOSE, MERGE, REPORTS, SETTINGS_READ}
# A transition is a write of the ticket, a request is read before it is created, and a setting is read
# before it is changed.
PERMISSION_DEPENDENCIES = {
    WRITE: {READ},
    ASSIGN: {READ},
    CLOSE: {READ, WRITE},
    MERGE: {READ, WRITE},
    REPORTS: {READ},
    REQUESTS_CREATE: {REQUESTS_READ},
    SETTINGS_MANAGE: {SETTINGS_READ},
}

# The sub-feature of a key whose routes need one that the key itself does not begin with.
PERMISSION_FEATURES = {MERGE: 'helpdesk.merge'}


class LiwanHelpdeskAccessService(models.AbstractModel):
    _inherit = 'liwan.access.service'

    @api.model
    def _liwan_capability_definitions(self):
        return super()._liwan_capability_definitions() + tuple(
            {'key': key, 'owner': 'liwan_helpdesk', 'feature': PERMISSION_FEATURES.get(key)} for key in sorted(PERMISSIONS)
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
            ('liwan_helpdesk.role_helpdesk_agent', AGENT_PERMISSIONS),
            ('liwan_helpdesk.role_helpdesk_supervisor', SUPERVISOR_PERMISSIONS),
            ('liwan_helpdesk.role_helpdesk_manager', PERMISSIONS),
            ('liwan_core.role_employee', SELF_SERVICE_PERMISSIONS),
            ('liwan_core.role_vendor_support', PERMISSIONS),
        ):
            grants[role_xmlid] = grants.get(role_xmlid, set()) | keys
        return grants

    @api.model
    def _liwan_legacy_admin_roles(self):
        return [*super()._liwan_legacy_admin_roles(), 'helpdesk_manager']
