# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import UserError


def migrate(cr, version):
    """Stop before the ``CHECK(amount > 0)`` of ``liwan.finance.zakat.adjustment`` is added over a row that breaks it.

    The model refused such an amount before this version, so no row is expected. Odoo only logs a constraint it
    cannot add, which would leave the table unprotected: a row found here is named for the operator instead.
    """
    if not version:
        return
    cr.execute('SELECT id FROM liwan_finance_zakat_adjustment WHERE amount <= 0 ORDER BY id')
    ids = [row[0] for row in cr.fetchall()]
    if ids:
        message = (
            'liwan_finance 19.0.1.11.0: liwan.finance.zakat.adjustment rows %s have an amount that is not above '
            'zero. Correct or delete them, then run the upgrade again.' % ids
        )
        raise UserError(message)
