# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, Command, api

SUPPORT_GROUPS = (
    'liwan_approval_service.group_cap_operations_requests_read',
    'liwan_approval_service.group_cap_operations_requests_create',
    'liwan_approval_service.group_cap_operations_monitoring_read',
    'liwan_approval_service.group_cap_operations_processes_manage',
)


def migrate(cr, version):
    """The vendor support group implies the capability groups of this application."""
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    env.ref('liwan_core.group_vendor_support').write({
        'implied_ids': [Command.link(env.ref(xmlid).id) for xmlid in SUPPORT_GROUPS],
    })
