# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, Command, api

SUPPORT_GROUPS = (
    'liwan_sales.group_cap_sales_read',
    'liwan_sales.group_cap_sales_quotations_manage',
    'liwan_sales.group_cap_sales_orders_confirm',
    'liwan_sales.group_cap_sales_discounts_approve',
    'liwan_sales.group_cap_sales_documents_assign',
    'liwan_sales.group_cap_sales_reports_read',
    'liwan_sales.group_cap_sales_settings_manage',
)


def migrate(cr, version):
    """The vendor support group implies the capability groups of this application."""
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    env.ref('liwan_core.group_vendor_support').write({
        'implied_ids': [Command.link(env.ref(xmlid).id) for xmlid in SUPPORT_GROUPS],
    })
