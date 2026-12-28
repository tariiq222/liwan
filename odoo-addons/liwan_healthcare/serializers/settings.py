# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_healthcare.models.healthcare_settings import (
    BOOLEANS,
    DEFAULTS,
    ENUMS,
    FILE_NUMBER_PREFIX_MAX_LENGTH,
    FILE_NUMBER_PREFIX_PATTERN,
    RANGES,
)


def dump_settings(effective, revision):
    """The settings wire shape: every value, its stated default, the options of each selection, the bounds of each number
    and the revision (0 while the company never saved its settings)."""
    return {
        'values': {name: effective[name] for name in DEFAULTS},
        'defaults': dict(DEFAULTS),
        'options': {
            **{name: list(options) for name, options in ENUMS.items()},
            **{name: {'min': low, 'max': high} for name, (low, high) in RANGES.items()},
            'file_number_prefix': {'pattern': FILE_NUMBER_PREFIX_PATTERN, 'max_length': FILE_NUMBER_PREFIX_MAX_LENGTH},
        },
        'revision': revision,
    }


def parse_settings_patch(payload):
    """``(revision, values)`` of a settings write: the revision read and only the settings it changes, or a 422."""
    _refuse_unknown(payload, {'revision', 'values'})
    revision = payload.get('revision')
    if type(revision) is not int or revision < 0:
        raise ApiError(422, 'invalid', 'revision must be a nonnegative integer', field='revision')
    values = payload.get('values')
    if not isinstance(values, dict) or not values:
        raise ApiError(422, 'invalid', 'values must be a non-empty object', field='values')
    _refuse_unknown(values, DEFAULTS)
    for name, value in values.items():
        _check_value(name, value)
    return revision, values


def _refuse_unknown(payload, known):
    unknown = sorted(set(payload) - set(known))
    if unknown:
        raise ApiError(422, 'invalid', 'field is not writable', field=unknown[0])


def _check_value(name, value):
    if name in ENUMS:
        if value not in ENUMS[name]:
            raise ApiError(422, 'invalid', f'must be one of: {", ".join(ENUMS[name])}', field=name)
    elif name in RANGES:
        low, high = RANGES[name]
        if type(value) is not int or not low <= value <= high:
            raise ApiError(422, 'invalid', f'must be a whole number from {low} to {high}', field=name)
    elif name in BOOLEANS:
        if type(value) is not bool:
            raise ApiError(422, 'invalid', 'must be true or false', field=name)
    elif not (isinstance(value, str) and re.fullmatch(FILE_NUMBER_PREFIX_PATTERN, value)):
        raise ApiError(
            422, 'invalid', f'must be 1 to {FILE_NUMBER_PREFIX_MAX_LENGTH} of A-Z and 0-9', field=name,
        )
