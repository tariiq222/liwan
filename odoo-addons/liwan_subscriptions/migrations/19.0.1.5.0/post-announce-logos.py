# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Raise once the revision of every subscription whose customer has an image: its snapshot now names the logo, and a
    receiver refuses another body under a revision it already holds.

    No event leaves: the feature of a module that is being upgraded counts as closed, so nothing is stored in the outbox. A
    receiver gets the raised snapshots by its ``updated_since`` pull, which reads the moment of the revision.

    Only the revisions made before this upgrade are raised, so a second call in the same upgrade changes nothing.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    customers = env['res.partner'].search([('liwan_subscription_ids', '!=', False), ('image_1920', '!=', False)])
    if customers:
        env['liwan.subscription']._liwan_bump_where(
            'partner_id IN %s AND revised_at < %s', (tuple(customers.ids), cr.now().replace(microsecond=0)),
        )
