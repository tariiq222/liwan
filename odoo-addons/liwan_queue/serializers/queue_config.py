# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re

from odoo.addons.liwan_api.controllers.common import ApiError, parse_positive_int
from odoo.addons.liwan_api.serializers.common import iso
from odoo.addons.liwan_queue.models.queue_hours import HOURS_RANGES
from odoo.addons.liwan_queue.models.queue_queue import PREFIX_PATTERN
from odoo.addons.liwan_queue.models.queue_settings import INTEGER_RANGES
from odoo.addons.liwan_queue.serializers.payload import (
    parse_choice,
    parse_flag,
    parse_id_list,
    parse_text,
    parse_whole_number,
    reject_unknown,
    require_fields,
)

SEQUENCE_RANGE = (-2147483648, 2147483647)

SERVICE_REQUIRED = ('name_ar', 'name_en', 'public_label', 'prefix')
SERVICE_OPTIONAL_TEXTS = ('point_word_custom_ar', 'point_word_custom_en')
SERVICE_CHOICES = ('point_word', 'call_order', 'no_show_action')
SERVICE_NUMBERS = ('booked_ratio', 'window_before_minutes', 'window_after_minutes', 'long_wait_minutes')
SERVICE_WRITABLE = (
    *SERVICE_REQUIRED, *SERVICE_OPTIONAL_TEXTS, *SERVICE_CHOICES, *SERVICE_NUMBERS, 'sequence', 'active',
)
POINT_REQUIRED = ('label',)
POINT_WRITABLE = ('label', 'queue_ids', 'active')
PRIORITY_REQUIRED = ('name_ar', 'name_en')
PRIORITY_WRITABLE = ('name_ar', 'name_en', 'weight', 'kiosk_selectable', 'active')
HOURS_REQUIRED = tuple(HOURS_RANGES)
HOURS_WRITABLE = ('queue_id', *HOURS_RANGES)


def dump_service(queue):
    return {
        'id': queue.id,
        'name_ar': queue.name_ar,
        'name_en': queue.name_en,
        'public_label': queue.public_label,
        'prefix': queue.prefix,
        'sequence': queue.sequence,
        'active': queue.active,
        'point_word': queue.point_word,
        'point_word_custom_ar': queue.point_word_custom_ar or None,
        'point_word_custom_en': queue.point_word_custom_en or None,
        'call_order': queue.call_order,
        'booked_ratio': queue.booked_ratio,
        'window_before_minutes': queue.window_before_minutes,
        'window_after_minutes': queue.window_after_minutes,
        'no_show_action': queue.no_show_action,
        'long_wait_minutes': queue.long_wait_minutes,
    }


def dump_operator(point):
    """``{id, name}`` of who operates POINT, or None; the name comes through the point, as the reader may not read them."""
    return {'id': point.operator_id.id, 'name': point.operator_name} if point.operator_id else None


def dump_point(point):
    return {
        'id': point.id,
        'label': point.label,
        # An archived service stays linked, so a save of what was read does not drop it.
        'queue_ids': point.with_context(active_test=False).queue_ids.ids,
        'active': point.active,
        'operator': dump_operator(point),
        'opened_at': iso(point.opened_at),
    }


def dump_priority(priority):
    return {
        'id': priority.id,
        'name_ar': priority.name_ar,
        'name_en': priority.name_en,
        'weight': priority.weight,
        'kiosk_selectable': priority.kiosk_selectable,
        'active': priority.active,
    }


def dump_hours(hours):
    return {
        'id': hours.id,
        'queue_id': hours.queue_id.id or None,
        'weekday': hours.weekday,
        'from_minute': hours.from_minute,
        'to_minute': hours.to_minute,
    }


def parse_service(payload, model, *, create=False):
    """The ORM values of a service create or patch body; ``model`` is the service record set."""
    reject_unknown(payload, SERVICE_WRITABLE)
    if create:
        require_fields(payload, SERVICE_REQUIRED)
    values = {}
    for name, value in payload.items():
        if name in SERVICE_REQUIRED:
            values[name] = parse_text(value, name)
        elif name in SERVICE_OPTIONAL_TEXTS:
            values[name] = parse_text(value, name, required=False)
        elif name in SERVICE_CHOICES:
            values[name] = parse_choice(value, name, model)
        elif name in SERVICE_NUMBERS:
            values[name] = parse_whole_number(value, name, INTEGER_RANGES[name])
        elif name == 'sequence':
            values[name] = parse_whole_number(value, name, SEQUENCE_RANGE)
        else:
            values[name] = parse_flag(value, name)
    if 'prefix' in values and not re.fullmatch(PREFIX_PATTERN, values['prefix']):
        raise ApiError(422, 'invalid', 'must be 1 to 3 of A-Z', field='prefix')
    return values


def parse_point(payload, *, create=False):
    """``queue_ids`` stays a list of ids: the controller owns the company check."""
    reject_unknown(payload, POINT_WRITABLE)
    if create:
        require_fields(payload, POINT_REQUIRED)
    parsers = {'label': parse_text, 'queue_ids': parse_id_list, 'active': parse_flag}
    return {name: parsers[name](value, name) for name, value in payload.items()}


def parse_priority(payload, *, create=False):
    reject_unknown(payload, PRIORITY_WRITABLE)
    if create:
        require_fields(payload, PRIORITY_REQUIRED)
    values = {}
    for name, value in payload.items():
        if name in PRIORITY_REQUIRED:
            values[name] = parse_text(value, name)
        elif name == 'weight':
            values[name] = parse_whole_number(value, name, INTEGER_RANGES[name])
        else:
            values[name] = parse_flag(value, name)
    return values


def parse_hours(payload, *, create=False):
    """``queue_id`` is False for the branch's hours: the controller owns the company check."""
    reject_unknown(payload, HOURS_WRITABLE)
    if create:
        require_fields(payload, HOURS_REQUIRED)
    values = {}
    for name, value in payload.items():
        if name == 'queue_id':
            values[name] = False if value is None else parse_positive_int(value, name)
        else:
            values[name] = parse_whole_number(value, name, HOURS_RANGES[name])
    return values
