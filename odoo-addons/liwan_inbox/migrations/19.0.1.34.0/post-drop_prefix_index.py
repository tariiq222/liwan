# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Drop the message index the thread composite made redundant; Odoo keeps an index whose field flag was removed.

The same upgrade builds indexes on the conversation table (list), the message table (thread, body search) and the
contact table (customer, name and phone search); writes to each table are blocked while its indexes build.
"""


def migrate(cr, version):
    if not version:
        return
    cr.execute('DROP INDEX IF EXISTS liwan_inbox_message__conversation_id_index')
