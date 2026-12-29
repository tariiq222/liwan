# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date

from odoo import fields

from odoo.addons.liwan_api.controllers.common import ApiError


def iso(dt, *, timespec='seconds'):
    """ISO-8601 UTC string (e.g. '2030-01-15T00:00:00Z') for a naive UTC
    odoo datetime/date field value, or None. Shared by task.py and
    timeline.py — anything both serializers need lives here rather than one
    importing a private helper from the other."""
    return fields.Datetime.to_datetime(dt).isoformat(timespec=timespec) + 'Z' if dt else None


def ref(record, *, label='name'):
    """The ``{id, name}`` reference of a related record, or None when it is
    empty. ``label`` names the field shown as ``name`` (``display_name`` for
    records whose label is computed)."""
    return {'id': record.id, 'name': record[label]} if record else None


def person_ref(user):
    """The person shape of one item of ``/api/v1/people``, or None without a user: ``id`` and ``user_id`` are both the
    ``res.users`` id."""
    return {'id': user.id, 'name': user.name, 'user_id': user.id} if user else None


def readable_ref(record):
    """``ref`` of a related record the caller may not be able to read, None then. The contact of a departed user is one: it
    follows its company's visibility once no active internal user holds it."""
    return ref(record) if record.has_access('read') else None


def parse_iso_date(value, field):
    """A ``YYYY-MM-DD`` calendar day as a date; None stays None, anything else is a 422 ``invalid`` on ``field``."""
    if value is None:
        return None
    if isinstance(value, str):
        try:
            day = date.fromisoformat(value)
        except ValueError:
            pass
        else:
            # ``fromisoformat`` also reads ISO week dates and the basic form.
            if day.isoformat() == value:
                return day
    raise ApiError(422, 'invalid', f'{field} must be YYYY-MM-DD or null', field=field)
