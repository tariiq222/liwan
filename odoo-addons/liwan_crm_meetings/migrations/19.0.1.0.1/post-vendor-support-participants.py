# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, Command, api


def _assign(records, name, value):
    """Set the field NAME of RECORDS to VALUE and log the change, without the checks of an ordinary write.

    Those judge the whole meeting: an attendee who has left the company since, or one recommendation still named, fails
    them, and a failure here would leave the database half upgraded.
    """
    field = records._fields[name]
    records._track_prepare([name])
    with records.env.protecting([field], records):
        records[name] = value


def _leave(meeting, support):
    """Take SUPPORT out of the open MEETING, after its organizer takes over the recommendations support answers for.

    Meetings asks every recommendation for a responsible person who takes part in the meeting. So one organized by
    support itself keeps support as that person, and one nobody organizes keeps support in its place too, until the
    customer names somebody else: nobody else there was asked to take the work. An empty organizer reaches this script as
    the superuser: Odoo fills the required column with its default while it loads the addon.
    """
    organizer = meeting.organizer_id
    held = meeting.resolution_ids.filtered(lambda resolution: resolution.responsible_id in support)
    if organizer - support - meeting.env.ref('base.user_root'):
        _assign(held, 'responsible_id', organizer)
    elif held and not organizer & support:
        return
    if meeting.secretary_id in support:
        _assign(meeting, 'secretary_id', False)
    if meeting.attendee_ids & support:
        _assign(meeting, 'attendee_ids', [Command.unlink(user.id) for user in support])
    event = meeting.calendar_event_id
    gone = (support - organizer).partner_id & event.partner_ids
    if gone:
        event.attendee_ids.filtered(lambda attendee: attendee.partner_id in gone).unlink()
        _assign(event, 'partner_ids', [Command.unlink(partner.id) for partner in gone])


def migrate(cr, version):
    """Vendor support takes no part in the meeting of an opportunity: an open one that names it as the secretary, an
    attendee or the responsible of a recommendation loses it, with its follower rows on the meeting and on its calendar
    event.

    A completed or cancelled meeting keeps its people: Meetings holds its record as it was.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    support = env['liwan.access.service']._liwan_vendor_support_users()
    meetings = env['liwan.meeting.minute'].search([
        ('lead_id', '!=', False), ('state', 'not in', ('done', 'cancelled')), '|', '|',
        ('secretary_id', 'in', support.ids), ('attendee_ids', 'in', support.ids),
        ('resolution_ids.responsible_id', 'in', support.ids),
    ])
    for meeting in meetings:
        _leave(meeting, support)
    for records in (meetings, meetings.calendar_event_id):
        env['mail.followers'].search([
            ('res_model', '=', records._name), ('res_id', 'in', records.ids), ('partner_id', 'in', support.partner_id.ids),
        ]).unlink()
