# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The body of ``POST /api/v1/ai/tools/preview`` and the check of a tool input against the schema the tool declares.

The model's input reaches a preview method only after it passed the same ``input_schema`` the AI service offered it, so a
method may rely on the shape. The checker knows the keywords the registered schemas use; a keyword it does not know is not
a constraint here (JSON Schema's own rule). A ``pattern`` must match the whole value: the registered patterns are anchored,
and ``$`` must not let a trailing newline through.
"""
import re

from odoo.addons.liwan_ai.models.tool_registry import MODE_AGENTS
from odoo.addons.liwan_api.controllers.common import ApiError

PREVIEW_FIELDS = {'tool', 'input', 'mode'}
TYPE_CHECKS = {
    'object': lambda value: isinstance(value, dict),
    'array': lambda value: isinstance(value, list),
    'string': lambda value: isinstance(value, str),
    'boolean': lambda value: isinstance(value, bool),
    'integer': lambda value: isinstance(value, int) and not isinstance(value, bool),
    'number': lambda value: isinstance(value, (int, float)) and not isinstance(value, bool),
    'null': lambda value: value is None,
}


def parse_preview_request(payload):
    """``(tool, input, mode)`` of a preview request, or the 422 that names the field that is wrong."""
    payload = {key: value for key, value in payload.items() if key != 'context'}  # inert request context key
    unknown = sorted(set(payload) - PREVIEW_FIELDS)
    if unknown:
        raise ApiError(422, 'unknown_field', f'field {unknown[0]!r} is not accepted', field=unknown[0])
    tool, tool_input, mode = payload.get('tool'), payload.get('input'), payload.get('mode')
    if not isinstance(tool, str) or not tool:
        raise ApiError(422, 'invalid', 'tool must be the name of a tool', field='tool')
    if not isinstance(tool_input, dict):
        raise ApiError(422, 'invalid', 'input must be an object', field='input')
    if mode is not None and (not isinstance(mode, str) or mode not in MODE_AGENTS):
        raise ApiError(422, 'invalid', f"mode must be one of {', '.join(MODE_AGENTS)} or absent", field='mode')
    return tool, tool_input, mode


def _refuse(path, message):
    raise ApiError(422, 'invalid', f'{path}: {message}', field=path)


def check_input(schema, value, path='input'):
    """Raise the 422 naming the first place where ``value`` breaks ``schema``."""
    types = schema.get('type')
    if types is not None and not any(TYPE_CHECKS[name](value) for name in ([types] if isinstance(types, str) else types)):
        _refuse(path, f"must be of type {types if isinstance(types, str) else ' or '.join(types)}")
    if 'enum' in schema and value not in schema['enum']:
        _refuse(path, f"must be one of {', '.join(map(str, schema['enum']))}")
    if isinstance(value, str):
        if len(value) < schema.get('minLength', 0) or len(value) > schema.get('maxLength', len(value)):
            _refuse(path, 'has a length that is not allowed')
        if 'pattern' in schema and not re.fullmatch(schema['pattern'], value):
            _refuse(path, 'has a shape that is not allowed')
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        if value < schema.get('minimum', value) or value > schema.get('maximum', value):
            _refuse(path, 'is out of range')
    elif isinstance(value, list):
        for index, item in enumerate(value):
            check_input(schema.get('items', {}), item, f'{path}.{index}')
    elif isinstance(value, dict):
        properties = schema.get('properties', {})
        for name in schema.get('required', ()):
            if name not in value:
                _refuse(f'{path}.{name}', 'is required')
        for name, item in value.items():
            if name in properties:
                check_input(properties[name], item, f'{path}.{name}')
            elif schema.get('additionalProperties') is False:
                _refuse(f'{path}.{name}', 'is not accepted')
