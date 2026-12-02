# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tools.sql import table_exists


def migrate(cr, version):
    """Drop stored rows for the removed ``sector`` setup step before the selection narrows."""
    if not version:
        return
    if table_exists(cr, 'liwan_setup_step'):
        cr.execute("DELETE FROM liwan_setup_step WHERE step_key = 'sector'")
