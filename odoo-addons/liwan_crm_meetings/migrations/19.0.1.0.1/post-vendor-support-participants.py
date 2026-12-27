# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging

from odoo import SUPERUSER_ID, Command, api

from odoo.addons.liwan_crm.models.visibility import ASSIGN_CAPABILITY

_logger = logging.getLogger(__name__)
# Meetings opens a meeting to nobody without it, its own participants included.
OPEN_CAPABILITY = 'meetings.read'


def _assign(records, name, value):
    """Set the field NAME of RECORDS to VALUE and log the change, without the checks of an ordinary write.

    Those judge the whole meeting: an attendee who has left the company since, or one recommendation still named, fails
    them, and a failure here would leave the database half upgraded.
    """
    field = records._fields[name]
    records._track_prepare([name])
    with records.env.protecting([field], records):
        records[name] = value


def _successor(meeting, support):
    """Who takes over the recommendations SUPPORT answers for in MEETING: its organizer, secretary or first attendee who still
    works in its company, else the first person there who assigns opportunities, each only if they can open the meeting;
    empty when nobody does."""
    company = meeting.company_id
    access = meeting.env['liwan.access.service'].with_context(active_test=True).with_company(company)

    def opens(user):
        return access._liwan_has_capability(user, OPEN_CAPABILITY, company=company)
    for user in meeting.organizer_id | meeting.secretary_id | meeting.attendee_ids:
        if user.active and not user.share and company in user.company_ids and user not in support and opens(user):
            return user
    return access._liwan_users_with_capability(company, ASSIGN_CAPABILITY).filtered(opens)[:1]


def _join(meeting, user):
    """Make USER an attendee of MEETING and of its calendar event, without an invitation."""
    _assign(meeting, 'attendee_ids', [Command.link(user.id)])
    event = meeting.calendar_event_id
    if event and user.partner_id not in event.partner_ids:
        _assign(event, 'partner_ids', [Command.link(user.partner_id.id)])
        event.env['calendar.attendee'].create({'event_id': event.id, 'partner_id': user.partner_id.id})


def _leave(meeting, support):
    """Take SUPPORT out of the open MEETING, after somebody of the customer takes over the recommendations it answers for.

    Meetings asks every recommendation for a responsible person who takes part in the meeting. So whoever takes them over
    joins it, and where nobody can, support keeps them and its place until the customer names somebody. An empty organizer
    reaches this script as the superuser, who is archived: Odoo fills the required column with its default while it loads
    the addon.
    """
    organizer = meeting.organizer_id
    held = meeting.resolution_ids.filtered(lambda resolution: resolution.responsible_id in support)
    if held:
        successor = _successor(meeting, support)
        if not successor:
            _logger.warning('liwan_crm_meetings: nobody can take over the recommendations of vendor support in meeting %d', meeting.id)
            return
        if successor not in meeting._liwan_participant_users():
            _join(meeting, successor)
        _assign(held, 'responsible_id', successor)
        _logger.info('liwan_crm_meetings: user %d answers for the recommendations of vendor support in meeting %d', successor.id, meeting.id)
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
