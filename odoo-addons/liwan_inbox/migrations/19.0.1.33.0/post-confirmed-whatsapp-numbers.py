# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Make an index clash visible instead of proceeding with the uniqueness check missing."""
from odoo.tools import SQL

from odoo.addons.liwan_inbox.models.channel import (
    CONFIRMED_PHONE_SQL,
    CONNECTED_WHATSAPP_SQL,
)


def migrate(cr, version):
    if not version:
        return
    cr.execute(SQL(
        '''
        WITH confirmed AS (
            SELECT id, %s AS number
              FROM liwan_inbox_channel
             WHERE %s
        )
        SELECT array_agg(id ORDER BY id)
          FROM confirmed
         WHERE number IS NOT NULL
         GROUP BY number
        HAVING count(*) > 1
        ''',
        SQL(CONFIRMED_PHONE_SQL), SQL(CONNECTED_WHATSAPP_SQL),
    ))
    clashes = cr.fetchall()
    if clashes:
        ids = ', '.join(str(group[0]) for group in clashes)
        message = (
            'liwan_inbox 19.0.1.33.0: connected WhatsApp channels share confirmed physical numbers. '
            'Keep one channel connected in each listed group and disable the other channels before retrying the upgrade. '
            f'Channel ID groups: {ids}'
        )
        raise ValueError(message)

    cr.execute(
        "SELECT indisunique AND indisvalid FROM pg_index WHERE indexrelid = to_regclass(%s)",
        ['liwan_inbox_channel_confirmed_number_unique'],
    )
    index = cr.fetchone()
    if not index or not index[0]:
        message = 'liwan_inbox 19.0.1.33.0: the unique index for confirmed WhatsApp numbers was not installed.'
        raise RuntimeError(message)

    cr.execute(
        '''
        SELECT indisunique AND indisvalid AND pg_get_expr(indpred, indrelid) LIKE %s
          FROM pg_index
         WHERE indexrelid = to_regclass(%s)
        ''',
        ['%disabled%', 'liwan_inbox_channel_meta_destination_unique'],
    )
    index = cr.fetchone()
    if not index or not index[0]:
        message = 'liwan_inbox 19.0.1.33.0: the unique index for non-disabled Meta destinations was not installed.'
        raise RuntimeError(message)
