# Part of Odoo. See LICENSE file for full copyright and licensing details.
from zoneinfo import available_timezones

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_queue.models.access_service import SETTINGS_MANAGE
from odoo.addons.liwan_queue.models.queue_settings import DEFAULTS, INTEGER_RANGES
from odoo.addons.liwan_queue.serializers.payload import (
    parse_choice,
    parse_flag,
    parse_text,
    parse_whole_number,
    reject_unknown,
)

# The day a numbering change applies from is computed by the model.
WRITABLE_FIELDS = tuple(name for name in DEFAULTS if name != 'numbering_reset_from')
TEXT_FIELDS = (
    'point_word_custom_ar', 'point_word_custom_en',
    'ticket_heading_ar', 'ticket_heading_en', 'ticket_footer_ar', 'ticket_footer_en',
)
BOOLEAN_FIELDS = ('show_estimated_wait', 'mobile_issuing')


def dump_settings(company, viewer):
    """The saved settings, or the defaults (revision 0) while the company has no row.

    ``mobile_entry`` carries the branch token, so only a ``viewer`` who manages the settings gets it.
    """
    Settings = company.env['liwan.queue.settings']
    row = Settings._liwan_for(company)
    values = {name: row[name] if row else DEFAULTS[name] for name in DEFAULTS}
    values.update({name: values[name] or None for name in TEXT_FIELDS})
    day = values['numbering_reset_from']
    manages = company.env['liwan.access.service']._liwan_has_capability(viewer, SETTINGS_MANAGE, company=company)
    return {
        **values,
        'revision': row.revision if row else 0,
        'timezone': Settings._liwan_timezone(company),
        'numbering_reset_from': day.isoformat() if day else None,
        'mobile_entry': {'branch_id': company.id, 'token': row.public_token} if row and manages else None,
    }


def parse_settings(payload, model):
    """Validate a PATCH body into ``{'revision': n, 'values': {...}}``; ``model`` is the settings record set."""
    reject_unknown(payload, (*WRITABLE_FIELDS, 'revision'))
    revision = payload.get('revision')
    if type(revision) is not int or revision < 0:
        raise ApiError(422, 'invalid', 'revision must be a nonnegative integer', field='revision')
    values = {name: _parse_value(name, value, model) for name, value in payload.items() if name != 'revision'}
    return {'revision': revision, 'values': values}


def _parse_value(name, value, model):
    if name in INTEGER_RANGES:
        return parse_whole_number(value, name, INTEGER_RANGES[name])
    if name in BOOLEAN_FIELDS:
        return parse_flag(value, name)
    if name in TEXT_FIELDS:
        return parse_text(value, name, required=False)
    if name == 'timezone':
        if not isinstance(value, str) or value not in available_timezones():
            raise ApiError(422, 'invalid', 'unknown time zone', field=name)
        return value
    return parse_choice(value, name, model)
