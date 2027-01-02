# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tools.sql import table_exists


def migrate(cr, version):
    """The counters of an integration key are now one set per budget. A counter means nothing once its minute has passed,
    so the rows are dropped instead of being given a budget, and the unique index without the budget goes with them; the
    model adds the column and its new index."""
    if not version:
        return
    # A database older than 19.0.1.4.0 has no integration keys yet: the model creates the table in its new layout.
    if table_exists(cr, 'liwan_integration_key_bucket'):
        cr.execute('DELETE FROM liwan_integration_key_bucket')
    cr.execute('DROP INDEX IF EXISTS liwan_integration_key_bucket_key_minute_client_unique')
