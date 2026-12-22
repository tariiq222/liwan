# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_subscriptions.models.subscriptions_settings import (
    BOOLEAN_KEYS,
    CYCLES,
    INTEGER_RANGES,
    WRITABLE_KEYS,
)


def dump_settings(settings, can_manage):
    """The settings wire shape; ``can_manage`` is whether the caller passes the authorization of a settings write."""
    return {
        **{key: settings[key] for key in WRITABLE_KEYS},
        'can_manage': can_manage,
        'revision': settings.revision,
    }


def _parse_value(key, value):
    if key == 'default_cycle':
        if value not in CYCLES:
            raise ApiError(422, 'invalid', f'default_cycle must be one of {CYCLES}', field=key)
    elif key in BOOLEAN_KEYS:
        if not isinstance(value, bool):
            raise ApiError(422, 'invalid', f'{key} must be true or false', field=key)
    else:
        low, high = INTEGER_RANGES[key]
        if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
            raise ApiError(422, 'invalid', f'{key} must be an integer from {low} to {high}', field=key)
    return value


def parse_settings_write(payload):
    """``(values, revision)`` of a settings write: any of the settings and the ``revision`` they were read at, or a 422."""
    unknown = sorted(set(payload) - {*WRITABLE_KEYS, 'revision'})
    if unknown:
        raise ApiError(422, 'invalid', f'field {unknown[0]!r} is not accepted', field=unknown[0])
    revision = payload.get('revision')
    if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
        raise ApiError(422, 'invalid', 'revision must be a positive integer', field='revision')
    values = {key: _parse_value(key, payload[key]) for key in WRITABLE_KEYS if key in payload}
    if not values:
        raise ApiError(422, 'invalid', 'nothing to change')
    return values, revision
