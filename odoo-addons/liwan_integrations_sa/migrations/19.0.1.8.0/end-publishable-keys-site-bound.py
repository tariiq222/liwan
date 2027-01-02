# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import UserError

from odoo.addons.liwan_integrations_sa.models.constants import SITE_MODEL


def migrate(cr, version):
    """Every publishable key belongs to a website. The applications that bound one to a record of their own moved it in
    their own version, before this script; a key left behind would be refused silently, so the upgrade stops instead."""
    if not version:
        return
    cr.execute(
        '''
        SELECT id, name
          FROM liwan_integration_key
         WHERE kind = 'publishable' AND bound_model IS DISTINCT FROM %s
         ORDER BY id
        ''',
        [SITE_MODEL],
    )
    left = ', '.join(f'{key_id} ({name})' for key_id, name in cr.fetchall())
    if left:
        message = f'Publishable integration keys {left} are bound to no website: move or delete them, then upgrade again.'
        raise UserError(message)
