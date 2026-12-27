# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tools.sql import table_exists


def fill_received_on(cr):
    """The privacy log requires the day a request was received: a row that predates the field takes the day it was logged,
    which is the UTC day of its ``create_date``."""
    cr.execute('ALTER TABLE liwan_customers_privacy_request ADD COLUMN IF NOT EXISTS received_on date')
    cr.execute('UPDATE liwan_customers_privacy_request SET received_on = create_date::date WHERE received_on IS NULL')


def migrate(cr, version):
    if not version:
        return
    if table_exists(cr, 'liwan_customers_privacy_request'):
        fill_received_on(cr)
