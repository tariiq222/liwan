# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.controllers.common import ApiError, parse_number
from odoo.addons.liwan_purchase.models.purchase_presets import (
    SECTOR_PRESETS,
    preset_matches,
    preset_values,
)
from odoo.addons.liwan_purchase.models.purchase_settings import (
    MAX_THRESHOLD,
    ORDER_APPROVAL_MODES,
)

WRITABLE_KEYS = ('order_approval', 'order_threshold', 'receipt_mode')


def dump_currency(currency):
    return {'id': currency.id, 'name': currency.name, 'symbol': currency.symbol}


def dump_settings(settings, can_manage):
    """The settings wire shape; ``can_manage`` is whether the caller passes the authorization of a settings write."""
    return {
        'order_approval': settings.order_approval,
        'order_threshold': settings.order_threshold,
        'currency': dump_currency(settings._liwan_currency()),
        'receipt_mode': settings.receipt_mode,
        'receipt_mode_effective': settings._liwan_effective_receipt_mode(),
        **settings._liwan_wire_extras(),
        'approval': settings._liwan_approval_wire(),
        'can_manage': can_manage,
        'revision': settings.revision,
    }


def _choices(settings, key):
    """The values a selection setting accepts, or ``None`` for a setting that is not a selection."""
    field = settings._fields.get(key)
    if field is None or field.type != 'selection':
        return None
    return [value for value, _label in field._description_selection(settings.env)]


def dump_presets(settings):
    """The sector presets for this tenant: each as the values it would write and whether the settings already hold all
    of them. A value counts only for a setting that is a choice for this tenant (a selection with one accepted value
    is not one), and only when the setting accepts it; a preset left with no value is not listed."""
    wire_extras = settings._liwan_wire_extras()
    current = {**{key: settings[key] for key in WRITABLE_KEYS}, **wire_extras}
    keys = {*(key for key in WRITABLE_KEYS if len(_choices(settings, key) or ()) != 1), *wire_extras}
    extras = settings._liwan_preset_extras()
    items = []
    for key, own in SECTOR_PRESETS.items():
        values = {
            name: value for name, value in preset_values(keys, own, extras.get(key, {})).items()
            if name not in settings._fields or _choices(settings, name) is None or value in _choices(settings, name)
        }
        if values:
            items.append({'key': key, 'values': values, 'matches': preset_matches(values, current)})
    return {'items': items, 'total': len(items)}


def _parse_mode(key, value, modes):
    if not isinstance(value, str) or value not in modes:
        raise ApiError(422, 'invalid', f'{key} must be one of {tuple(modes)}', field=key)
    return value


def parse_settings_patch(payload, parsers, settings):
    """``(values, revision)`` of a settings write, or a 422. ``parsers`` are the keys beyond ``WRITABLE_KEYS`` (the
    bridges' keys), each with the function that checks its value (``liwan.purchase.settings``)."""
    unknown = sorted(set(payload) - {*WRITABLE_KEYS, *parsers, 'revision'})
    if unknown:
        raise ApiError(422, 'invalid', f'field {unknown[0]!r} is not accepted', field=unknown[0])
    revision = payload.get('revision')
    if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
        raise ApiError(422, 'invalid', 'revision must be a positive integer', field='revision')
    values = {}
    if 'order_approval' in payload:
        values['order_approval'] = _parse_mode('order_approval', payload['order_approval'], ORDER_APPROVAL_MODES)
    if 'order_threshold' in payload:
        values['order_threshold'] = parse_number(payload['order_threshold'], 'order_threshold', maximum=MAX_THRESHOLD)
    if 'receipt_mode' in payload:
        values['receipt_mode'] = _parse_mode('receipt_mode', payload['receipt_mode'], _choices(settings, 'receipt_mode'))
    values.update({key: parser(payload[key]) for key, parser in parsers.items() if key in payload})
    if not values:
        raise ApiError(422, 'invalid', 'nothing to change')
    return values, revision
