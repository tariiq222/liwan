# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, Command, api


def migrate(cr, version):
    """Vendor support takes no part in the meeting of an opportunity: an open one that names it as the secretary or an
    attendee loses it, with its follower rows on the meeting and on its calendar event.

    A completed or cancelled meeting keeps its people: Meetings holds its record as it was.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    support = env['liwan.access.service']._liwan_vendor_support_users()
    meetings = env['liwan.meeting.minute'].search([
        ('lead_id', '!=', False), ('state', 'not in', ('done', 'cancelled')),
        '|', ('secretary_id', 'in', support.ids), ('attendee_ids', 'in', support.ids),
    ])
    meetings.filtered(lambda meeting: meeting.secretary_id in support).write({'secretary_id': False})
    meetings.filtered(lambda meeting: meeting.attendee_ids & support).write({
        'attendee_ids': [Command.unlink(user.id) for user in support],
    })
    for records in (meetings, meetings.calendar_event_id):
        env['mail.followers'].search([
            ('res_model', '=', records._name), ('res_id', 'in', records.ids), ('partner_id', 'in', support.partner_id.ids),
        ]).unlink()
