# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Store on each campaign message the campaign that sent it, read from the recipient that still points at it.

A message its recipient already let go of stays without one: nothing says which campaign sent it.
"""


def migrate(cr, version):
    if not version:
        return
    cr.execute(
        """
        UPDATE liwan_inbox_message AS message
           SET campaign_id = recipient.campaign_id
          FROM liwan_inbox_campaign_recipient AS recipient
         WHERE recipient.message_id = message.id AND message.campaign_id IS NULL
        """,
    )
