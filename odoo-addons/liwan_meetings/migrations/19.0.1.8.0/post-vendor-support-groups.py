# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, Command, api

SUPPORT_GROUPS = (
    'liwan_meetings.group_cap_meetings_read',
    'liwan_meetings.group_cap_meetings_create',
    'liwan_meetings.group_cap_meetings_manage',
    'liwan_meetings.group_cap_meetings_settings_manage',
)


def migrate(cr, version):
    """Vendor support administers meetings: its group implies every meetings capability group.

    An earlier script of a multi-version upgrade may unlink a group after the data load, so the links are written here.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    env.ref('liwan_core.group_vendor_support').write({
        'implied_ids': [Command.link(env.ref(xmlid).id) for xmlid in SUPPORT_GROUPS],
    })
