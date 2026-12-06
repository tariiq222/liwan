# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, api

from odoo.addons.liwan_notify.models.stock_mail_cleanup import clean_stock_mail_identity


def migrate(cr, version):
    """Shed the stock Odoo mail identity from an existing database (digest mail, reminder cron, OdooBot partner)."""
    if not version:
        return
    clean_stock_mail_identity(api.Environment(cr, SUPERUSER_ID, {}))
