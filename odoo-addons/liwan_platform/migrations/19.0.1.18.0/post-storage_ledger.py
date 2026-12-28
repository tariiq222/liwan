# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Start the storage ledger from the attachment table and drop the counter it replaces.

The old counter is not copied: it could have drifted, and the attachment table is the fact.
"""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['liwan.entitlement.service']._liwan_recount_storage()
    cr.execute('ALTER TABLE liwan_tenant_profile DROP COLUMN IF EXISTS storage_used_bytes')
