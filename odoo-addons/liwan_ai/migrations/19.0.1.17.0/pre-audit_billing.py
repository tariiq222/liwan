# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The message row that starts a run names how the run is billed (``liwan_ai_audit.billing``).

A usage receipt is taken only against a start row of its own billing. A row written before this version carries none, so it is
filled before the model loads its constraint (a message row names its billing, a tool row none):

* a ``setup`` or ``help`` row starts a free agent's run, paid by the vendor's assistance budget: ``setup``;
* a ``message`` row starts a paid run on the provider the tenant's settings name (``liwan_ai_settings.provider_mode``), the
  only record of that choice. A receipt is taken for 24 hours after its call, so only the runs of the last day depend on it.
"""
from odoo.tools.sql import column_exists, create_column


def migrate(cr, version):
    if not version:
        return
    if not column_exists(cr, 'liwan_ai_audit', 'billing'):
        create_column(cr, 'liwan_ai_audit', 'billing', 'varchar')
    cr.execute("UPDATE liwan_ai_audit SET billing = 'setup' WHERE kind IN ('setup', 'help') AND billing IS NULL")
    cr.execute("SELECT 1 FROM liwan_ai_audit WHERE kind = 'message' AND billing IS NULL LIMIT 1")
    if not cr.fetchone():
        return
    cr.execute('SELECT provider_mode FROM liwan_ai_settings')
    modes = {mode for (mode,) in cr.fetchall()}
    if len(modes) != 1:
        message = (
            f'liwan_ai_settings must hold one provider mode to bill the existing message rows, found {sorted(modes)}; '
            'set it before upgrading liwan_ai'
        )
        raise RuntimeError(message)
    cr.execute("UPDATE liwan_ai_audit SET billing = %s WHERE kind = 'message' AND billing IS NULL", [modes.pop()])
