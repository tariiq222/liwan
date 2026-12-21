# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, api

from odoo.addons.payment import setup_provider


def migrate(cr, version):
    """Give every root company its Moyasar provider and drop the Paymob-only reconciliation cron.

    The upgrade loads the Moyasar provider record of the main company; stock's setup copies it to every other root
    company and creates its accounting payment method, as the install hook does. The generic reconciliation cron
    replaces ``ir_cron_reconcile_paymob``. Both steps are safe to run again.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    setup_provider(env, 'moyasar')
    paymob_cron = env.ref('liwan_payments.ir_cron_reconcile_paymob', raise_if_not_found=False)
    if paymob_cron:
        paymob_cron.unlink()
