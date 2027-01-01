# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tools.sql import column_exists


def migrate(cr, version):
    """An intake counts one thing a minute now: the visitors past the fiftieth are counted with the website's key. A counter
    means nothing once its minute has passed, so the rows are dropped, and the unique constraint of the kind goes with its
    column; the model adds the new one."""
    if not version:
        return
    if column_exists(cr, 'liwan_crm_lead_intake_bucket', 'kind'):
        cr.execute('DELETE FROM liwan_crm_lead_intake_bucket')
        cr.execute('ALTER TABLE liwan_crm_lead_intake_bucket DROP COLUMN kind')
