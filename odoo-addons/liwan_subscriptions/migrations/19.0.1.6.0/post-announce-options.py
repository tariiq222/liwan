# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Raise once the revision of every subscription, ended ones included: each line of its snapshot now carries ``options``, and
    a receiver refuses another body under a revision it already holds. The column itself needs no step: the update fills it with
    its default, ``[]``.

    No event leaves: the feature of a module that is being upgraded counts as closed, so nothing is stored in the outbox. A
    receiver gets the raised snapshots by its ``updated_since`` pull, which reads the moment of the revision.

    Only the revisions made before this upgrade are raised, so a second call in the same upgrade changes nothing.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['liwan.subscription']._liwan_bump_where('revised_at < %s', (cr.now().replace(microsecond=0),))
