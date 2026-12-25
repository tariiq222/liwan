# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, Command, api

SUPPORT_GROUPS = (
    'liwan_helpdesk.group_cap_helpdesk_tickets_read',
    'liwan_helpdesk.group_cap_helpdesk_tickets_write',
    'liwan_helpdesk.group_cap_helpdesk_tickets_assign',
    'liwan_helpdesk.group_cap_helpdesk_tickets_close',
    'liwan_helpdesk.group_cap_helpdesk_tickets_merge',
    'liwan_helpdesk.group_cap_helpdesk_requests_read',
    'liwan_helpdesk.group_cap_helpdesk_requests_create',
    'liwan_helpdesk.group_cap_helpdesk_reports_read',
    'liwan_helpdesk.group_cap_helpdesk_settings_read',
    'liwan_helpdesk.group_cap_helpdesk_settings_manage',
)


def migrate(cr, version):
    """Vendor support administers the Support Desk: its group implies the matching capability groups.

    An earlier script of a multi-version upgrade may unlink a group after the data load, so the links are written here.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    env.ref('liwan_core.group_vendor_support').write({
        'implied_ids': [Command.link(env.ref(xmlid).id) for xmlid in SUPPORT_GROUPS],
    })
