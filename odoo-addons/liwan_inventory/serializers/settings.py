# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_inventory.models.inventory_presets import (
    SECTOR_PRESETS,
    preset_matches,
    preset_values,
)
from odoo.addons.liwan_inventory.models.inventory_settings import NEGATIVE_STOCK_MODES

WRITABLE_KEYS = ('negative_stock',)


def dump_settings(settings, can_manage):
    """The settings wire shape; ``can_manage`` is whether the caller passes the authorization of a settings write."""
    return {
        'negative_stock': settings.negative_stock,
        **settings._liwan_wire_extras(),
        'can_manage': can_manage,
        'revision': settings.revision,
    }


def dump_presets(settings):
    """The sector presets for this tenant: each as the values it would write (only the settings the tenant carries) and
    whether the settings already hold all of them."""
    keys = {*WRITABLE_KEYS, *settings._liwan_wire_extras()}
    current = dump_settings(settings, can_manage=False)
    extras = settings._liwan_preset_extras()
    items = []
    for key, own in SECTOR_PRESETS.items():
        values = preset_values(keys, own, extras.get(key, {}))
        items.append({'key': key, 'values': values, 'matches': preset_matches(values, current)})
    return {'items': items, 'total': len(items)}


def choice_parser(key, modes):
    """The parser of the selection setting ``key``: the value is one of ``modes``, else 422 ``invalid`` on ``key``. The
    bridges' keys use it too (``liwan.inventory.settings._liwan_patch_parsers``)."""
    def parse(value):
        if value not in modes:
            raise ApiError(422, 'invalid', f'{key} must be one of {modes}', field=key)
        return value
    return parse


def parse_settings_patch(payload, parsers):
    """``(values, revision)`` of a settings write, or a 422. ``parsers`` are the keys beyond ``WRITABLE_KEYS`` (the
    bridges' keys), each with the function that checks its value (``liwan.inventory.settings``)."""
    unknown = sorted(set(payload) - {*WRITABLE_KEYS, *parsers, 'revision'})
    if unknown:
        raise ApiError(422, 'invalid', f'field {unknown[0]!r} is not accepted', field=unknown[0])
    revision = payload.get('revision')
    if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
        raise ApiError(422, 'invalid', 'revision must be a positive integer', field='revision')
    values = {key: choice_parser(key, NEGATIVE_STOCK_MODES)(payload[key]) for key in WRITABLE_KEYS if key in payload}
    values.update({key: parser(payload[key]) for key, parser in parsers.items() if key in payload})
    if not values:
        raise ApiError(422, 'invalid', 'nothing to change')
    return values, revision
