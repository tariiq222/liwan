# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_finance.models.finance_presets import (
    SECTOR_PRESETS,
    preset_matches,
)
from odoo.addons.liwan_finance.models.finance_settings import (
    CHOICE_KEYS,
    CHOICE_VALUES,
    MODULE_KEYS,
)


def dump_sections(modules):
    """The on/off map of the optional sections, readable by any signed-in tenant member."""
    return {'modules': {key: modules[key] for key in MODULE_KEYS}}


def dump_settings(modules, choices, revision, can_manage):
    """The settings wire shape; ``can_manage`` is whether the caller passes the authorization of a settings write."""
    return {
        **dump_sections(modules),
        **{key: choices[key] for key in CHOICE_KEYS},
        'can_manage': can_manage,
        'revision': revision,
    }


def dump_presets(modules):
    """The sector presets: each as the values it would write and whether the settings already hold all of them."""
    items = [
        {'key': key, 'values': {'modules': dict(values['modules'])}, 'matches': preset_matches(values, modules)}
        for key, values in SECTOR_PRESETS.items()
    ]
    return {'items': items, 'total': len(items)}


def _parse_modules(raw):
    if not isinstance(raw, dict) or not raw:
        raise ApiError(422, 'invalid', 'modules must name the switches to change', field='modules')
    for key, value in raw.items():
        if key not in MODULE_KEYS:
            raise ApiError(422, 'invalid', f'modules.{key} is not a section of Finance', field=f'modules.{key}')
        if not isinstance(value, bool):
            raise ApiError(422, 'invalid', f'modules.{key} must be true or false', field=f'modules.{key}')
    return raw


def _parse_choice(key, raw):
    allowed = CHOICE_VALUES[key]
    if raw not in allowed:
        raise ApiError(
            422, 'invalid', f'{key} must be one of {", ".join(allowed)}',
            field=key,
        )
    return raw


def parse_settings_patch(payload):
    """``(revision, modules, choices)`` of a settings write (``modules`` is ``None`` when absent, ``choices`` is a
    dict of the choice keys present; at least one switch or choice is present), or a 422."""
    unknown = sorted(set(payload) - {'modules', 'revision', *CHOICE_KEYS})
    if unknown:
        raise ApiError(422, 'invalid', f'field {unknown[0]!r} is not accepted', field=unknown[0])
    revision = payload.get('revision')
    if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
        raise ApiError(422, 'invalid', 'revision must be a positive integer', field='revision')
    present_choices = [key for key in CHOICE_KEYS if key in payload]
    if 'modules' not in payload and not present_choices:
        raise ApiError(422, 'invalid', 'nothing to change')
    modules = _parse_modules(payload['modules']) if 'modules' in payload else None
    choices = {key: _parse_choice(key, payload[key]) for key in present_choices}
    return revision, modules, choices
