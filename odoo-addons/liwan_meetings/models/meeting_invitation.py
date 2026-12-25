# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The e-mail invitation of a meeting, sent through the tenant mail contract.

The stock calendar mail is blocked by liwan_notify (it names the Odoo calendar and links to ``/odoo``), so the calendar
events of a meeting are created and written with ``no_mail_to_attendees`` and this model sends the LiwanOS mail instead:
one bilingual message per attendee, Arabic then English, in the attendee's own timezone, with the event's ``.ics``.
"""
import logging

import vobject
from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools.mail import email_normalize

from .local_day import local_datetime
from .support_recipients import without_vendor_support
from odoo.addons.liwan_notify.models.mail_domain import LiwanMailRefused

_logger = logging.getLogger(__name__)

FEATURE = 'meetings.enabled'
MAIL_KIND_INVITATION = 'meetings.invitation'
MAIL_KIND_UPDATE = 'meetings.update'
STOCK_MAIL_OFF = {'no_mail_to_attendees': True}
ICS_NAME = 'invitation.ics'
TIME_FORMAT = '%Y-%m-%d %H:%M'
COPY = {
    MAIL_KIND_INVITATION: {
        'subject': ('دعوة إلى اجتماع: {name}', 'Meeting invitation: {name}'),
        'lead': ('دعاك {organizer} إلى اجتماع.', '{organizer} invited you to a meeting.'),
    },
    MAIL_KIND_UPDATE: {
        'subject': ('تحديث موعد الاجتماع: {name}', 'Meeting updated: {name}'),
        'lead': ('غيّر {organizer} موعد اجتماع أنت مدعو إليه.', '{organizer} changed a meeting you are invited to.'),
    },
}
LABELS = {'when': ('الموعد', 'When'), 'where': ('المكان', 'Where'), 'online': ('رابط الاجتماع', 'Online link'),
          'open': ('فتح الاجتماع', 'Open the meeting')}


class LiwanMeetingInvitation(models.AbstractModel):
    """Caller gate: the callers are the meeting's own schedule methods, which have checked the caller's right to edit it."""

    _name = 'liwan.meeting.invitation'
    _description = 'LiwanOS meeting invitation mail'
    _liwan_scope = 'global'

    @api.model
    def _liwan_send(self, meeting, event, partners, kind, link=None, series=False):
        """Queue the ``kind`` mail of ``event`` to each of ``partners`` that has a usable address; return the rows.

        The organizer, the acting user and vendor support are never mailed, and neither is anyone once a single event has
        started. Without the meetings feature, a sender or a valid address nothing is queued for that part and the meeting
        is untouched.
        """
        rows = self.env['mail.mail']
        if not (event and partners and self.env['liwan.entitlement.service']._liwan_feature_write(FEATURE)):
            return rows
        # ``series``: the invitation names the whole recurrence, so a first occurrence already past does not make it late.
        if not series and event.start <= fields.Datetime.now():
            return rows
        send = self.env['liwan.mail.send']
        if not send._liwan_sender_or_refusal()[0]:
            return rows
        recipients = without_vendor_support(partners - event.user_id.partner_id - self.env.user.partner_id)
        ics = self._liwan_ics(event, series)
        registry = self.env['liwan.message.template.registry']
        for partner in recipients:
            address = email_normalize(partner.email)
            if not address:
                continue
            when = self._liwan_when(event, partner)
            rendered = registry._liwan_render_email(
                kind,
                {
                    'name': event.name or '',
                    'organizer': event.user_id.name or '',
                    'when': when,
                },
                company=meeting.company_id,
            )
            subject = rendered['subject'] if rendered is not None else self._liwan_subject(event, kind)
            body = self._liwan_body(meeting, event, partner, kind, link, rendered=rendered, when=when)
            try:
                rows |= send._liwan_send(
                    meeting._name, meeting.id, kind, [address], subject, body,
                    attachments=[(ICS_NAME, ics)] if ics else (),
                )
            except (ValidationError, LiwanMailRefused) as error:
                _logger.warning('meeting %s invitation to partner %s skipped: %s', meeting.id, partner.id, error)
        return rows

    @api.model
    def _liwan_ics(self, event, series):
        """The ``.ics`` of ``event`` (None when the stock builder returns none); an occurrence outside a series invitation has no RRULE.

        The stock builder writes the rule of the event's whole recurrence into every occurrence, which would make a
        calendar client add the entire series for one invitation. It has no switch for that, and rebuilding the file
        would copy it, so the rule is dropped from its output with the iCalendar library it is built on.
        """
        data = event._get_ics_file().get(event.id)
        if not data or series:
            return data
        calendar = vobject.readOne(data.decode())
        calendar.vevent.contents.pop('rrule', None)
        return calendar.serialize().encode()

    @api.model
    def _liwan_subject(self, event, kind):
        ar, en = COPY[kind]['subject']
        return f'{ar.format(name=event.name)} / {en.format(name=event.name)}'

    @api.model
    def _liwan_when(self, event, partner):
        """The event's time in ``partner``'s timezone (else the company's): the date only for an all-day event."""
        if event.allday:
            return str(event.start_date if event.start_date == event.stop_date else f'{event.start_date} - {event.stop_date}')
        user = partner.user_ids[:1] or partner
        start = local_datetime(user, self.env.company, event.start)
        stop = local_datetime(user, self.env.company, event.stop)
        end = stop.strftime('%H:%M') if start.date() == stop.date() else stop.strftime(TIME_FORMAT)
        return f'{start.strftime(TIME_FORMAT)} - {end} ({start.tzname()})'

    @api.model
    def _liwan_body(self, meeting, event, partner, kind, link, *, rendered=None, when=None):
        """The bilingual HTML: Arabic block, then English block, each with the schedule and the LiwanOS page link."""
        link = link or f'{self.env.user.get_base_url().rstrip("/")}/meetings/{meeting.id}'
        organizer = event.user_id.name or ''
        when = self._liwan_when(event, partner) if when is None else when
        online = meeting.meeting_url or event.videocall_location

        def schedule_rows(index):
            rows = [(LABELS['when'][index], when)]
            if event.location:
                rows.append((LABELS['where'][index], event.location))
            if online:
                rows.append((LABELS['online'][index], online))
            return Markup('').join(
                Markup('<p>{label}: {value}</p>').format(label=label, value=value) for label, value in rows
            )

        blocks = []
        for index, direction in enumerate(('rtl', 'ltr')):
            if rendered is not None:
                lead = rendered.get('body_ar_html') if index == 0 else rendered.get('body_en_html')
                if not (lead and str(lead).strip()):
                    continue
            else:
                lead = Markup('<p>{lead}</p>').format(lead=COPY[kind]['lead'][index].format(organizer=organizer))
            blocks.append(Markup(
                '<div dir="{direction}">{lead}<p><b>{name}</b></p>{rows}<p><a href="{link}">{open}</a></p></div>',
            ).format(
                direction=direction, name=event.name, link=link, open=LABELS['open'][index],
                lead=lead, rows=schedule_rows(index),
            ))
        if rendered is not None and not blocks:
            blocks.append(Markup(
                '<div dir="rtl"><p><b>{name}</b></p>{rows}<p><a href="{link}">{open}</a></p></div>',
            ).format(
                name=event.name, link=link, open=LABELS['open'][0], rows=schedule_rows(0),
            ))
        return Markup('<hr/>').join(blocks)
