# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, Command, api

SUPPORT_GROUPS = (
    'liwan_appointments.group_cap_appointments_bookings_read',
    'liwan_appointments.group_cap_appointments_bookings_write',
    'liwan_appointments.group_cap_appointments_bookings_manage',
    'liwan_products.group_cap_products_read',
    'liwan_products.group_cap_products_manage',
    'liwan_products.group_cap_products_prices_manage',
)


def migrate(cr, version):
    """Vendor support administers Appointments: its group implies the booking and product capability groups.

    An earlier script of a multi-version upgrade may unlink a group after the data load, so the links are written here.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    env.ref('liwan_core.group_vendor_support').write({
        'implied_ids': [Command.link(env.ref(xmlid).id) for xmlid in SUPPORT_GROUPS],
    })
