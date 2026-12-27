# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, Command, api

SUPPORT_GROUPS = (
    'liwan_pmo.group_cap_pmo_projects_read',
    'liwan_pmo.group_cap_pmo_projects_create',
    'liwan_pmo.group_cap_pmo_projects_manage',
    'liwan_pmo.group_cap_pmo_finance_read',
    'liwan_pmo.group_cap_pmo_settings_manage',
    'liwan_pmo.group_cap_pmo_tasks_read',
    'liwan_pmo.group_cap_pmo_tasks_create',
    'liwan_pmo.group_cap_pmo_tasks_write',
    'liwan_pmo.group_cap_pmo_tasks_approve',
)


def migrate(cr, version):
    """Vendor support administers projects: its group implies every PMO capability group.

    An earlier script of a multi-version upgrade may unlink a group after the data load, so the links are written here.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    env.ref('liwan_core.group_vendor_support').write({
        'implied_ids': [Command.link(env.ref(xmlid).id) for xmlid in SUPPORT_GROUPS],
    })
