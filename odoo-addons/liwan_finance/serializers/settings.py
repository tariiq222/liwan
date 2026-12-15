# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_finance.models.finance_presets import (
    SECTOR_PRESETS,
    preset_matches,
)
from odoo.addons.liwan_finance.models.finance_settings import (
    MODULE_KEYS,
    STATEMENT_LOCKED_LINES_KEYS,
)


def dump_sections(modules):
    """The on/off map of the optional sections, as every finance reader may see it."""
    return {'modules': {key: modules[key] for key in MODULE_KEYS}}


def dump_settings(modules, statement_locked_lines, revision, can_manage):
    """The settings wire shape; ``can_manage`` is whether the caller passes the authorization of a settings write."""
    return {
        **dump_sections(modules),
        'statement_locked_lines': statement_locked_lines,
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


def _parse_statement_locked_lines(raw):
    if raw not in STATEMENT_LOCKED_LINES_KEYS:
        raise ApiError(
            422, 'invalid', f'statement_locked_lines must be one of {", ".join(STATEMENT_LOCKED_LINES_KEYS)}',
            field='statement_locked_lines',
        )
    return raw


def parse_settings_patch(payload):
    """``(revision, modules, statement_locked_lines)`` of a settings write (each of the last two ``None`` when absent;
    at least one is present), or a 422."""
    unknown = sorted(set(payload) - {'modules', 'statement_locked_lines', 'revision'})
    if unknown:
        raise ApiError(422, 'invalid', f'field {unknown[0]!r} is not accepted', field=unknown[0])
    revision = payload.get('revision')
    if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
        raise ApiError(422, 'invalid', 'revision must be a positive integer', field='revision')
    if 'modules' not in payload and 'statement_locked_lines' not in payload:
        raise ApiError(422, 'invalid', 'nothing to change')
    modules = _parse_modules(payload['modules']) if 'modules' in payload else None
    choice = _parse_statement_locked_lines(payload['statement_locked_lines']) if 'statement_locked_lines' in payload else None
    return revision, modules, choice
