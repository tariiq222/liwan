# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, api

OLD_CONSTRAINT = 'liwan_telephony_call_linkedid_company_unique'


def migrate(cr, version):
    """A call's ``linkedid`` is unique across the tenant, not per company: the per-company key is dropped.

    Removing its ``ir.model.constraint`` row through the ORM drops the PostgreSQL constraint with it, so the database
    keeps only the tenant-wide key the model declares. A linkedid already stored in two companies is one call split
    by a race of its first events; which row keeps the call's history is not guessable here, so the upgrade stops and
    names the linkedids for the operator to merge before upgrading again.
    """
    if not version:
        return
    cr.execute(
        'SELECT linkedid FROM liwan_telephony_call GROUP BY linkedid HAVING count(*) > 1 ORDER BY linkedid',
    )
    split = [linkedid for (linkedid,) in cr.fetchall()]
    if split:
        raise RuntimeError(
            'liwan_telephony: these linkedids are stored as more than one call; merge each into one row, '
            f'then upgrade again: {", ".join(split)}',
        )
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['ir.model.constraint'].search([
        ('name', '=', OLD_CONSTRAINT), ('module.name', '=', 'liwan_telephony'),
    ]).unlink()
