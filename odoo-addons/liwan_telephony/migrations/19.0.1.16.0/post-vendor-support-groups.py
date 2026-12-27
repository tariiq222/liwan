# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, Command, api

SUPPORT_GROUPS = (
    'liwan_telephony.group_cap_telephony_use',
    'liwan_telephony.group_cap_telephony_calls_read_all',
    'liwan_telephony.group_cap_telephony_supervise',
    'liwan_telephony.group_cap_telephony_manage',
)


def migrate(cr, version):
    """Vendor support administers Telephony: its group implies the matching capability groups.

    An earlier script of a multi-version upgrade may unlink a group after the data load, so the links are written here.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    env.ref('liwan_core.group_vendor_support').write({
        'implied_ids': [Command.link(env.ref(xmlid).id) for xmlid in SUPPORT_GROUPS],
    })
