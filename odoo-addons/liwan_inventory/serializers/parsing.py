# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The checks every Inventory request shares: a 422 ``invalid`` on the field, an id, a text, a quantity and unknown keys."""
from datetime import datetime, timezone

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    parse_number,
    parse_page,
)

MAX_NAME = 200
MAX_NOTE = 2000
MAX_REASON = 500
MAX_QUANTITY = 1_000_000
MAX_PICKING_LINES = 100
MAX_ADJUSTMENT_LINES = 100


def invalid(field, message):
    raise ApiError(422, 'invalid', message, field=field)


def is_id(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def refuse_unknown(payload, accepted, prefix=''):
    unknown = sorted(set(payload) - set(accepted))
    if unknown:
        invalid(f'{prefix}{unknown[0]}', f'field {unknown[0]!r} is not accepted')


def parse_id(value, field):
    if not is_id(value):
        invalid(field, f'{field} must be a positive integer')
    return value


def parse_text(value, field, *, required, maximum):
    """``value`` as text of at most ``maximum`` characters; ``required`` refuses an empty one, else ``None`` stays ``None``."""
    if value is None and not required:
        return None
    if not isinstance(value, str) or len(value) > maximum or (required and not value.strip()):
        invalid(field, f'{field} must be {"non-empty " if required else ""}text of at most {maximum} characters')
    return value.strip() if required else value


def parse_quantity(value, field):
    """A quantity above zero and at most ``MAX_QUANTITY``."""
    return parse_number(value, field, maximum=MAX_QUANTITY, positive=True)


def parse_schedule(value, field):
    """An ISO-8601 date or date-time as the naive UTC datetime Odoo stores; ``None`` stays ``None``."""
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00')) if isinstance(value, str) and value else None
    except ValueError:
        parsed = None
    if parsed is None:
        invalid(field, f'{field} must be an ISO-8601 date or date-time, or null')
    return parsed.astimezone(timezone.utc).replace(tzinfo=None) if parsed.tzinfo else parsed


def parse_items(value, field, maximum):
    """``value`` as a non-empty list of at most ``maximum`` objects."""
    if not isinstance(value, list) or not value or len(value) > maximum:
        invalid(field, f'{field} must be a list of 1 to {maximum} entries')
    for index, entry in enumerate(value):
        if not isinstance(entry, dict):
            invalid(f'{field}[{index}]', f'{field}[{index}] must be an object')
    return value


def parse_list_args(args, accepted):
    """``(limit, offset)`` of a list request, after refusing an argument the route does not take."""
    refuse_unknown(args, {*accepted, 'limit', 'offset'})
    return parse_page(args)


def parse_id_arg(args, name):
    """The positive id of a query argument, or ``None`` when it is absent."""
    raw = args.get(name)
    if raw is None:
        return None
    if not raw.isascii() or not raw.isdecimal() or int(raw) <= 0:
        invalid(name, f'{name} must be a positive integer')
    return int(raw)


def parse_choice_arg(args, name, choices):
    """The value of a query argument that must be one of ``choices``, or ``None`` when it is absent."""
    value = args.get(name)
    if value is not None and value not in choices:
        invalid(name, f'{name} must be one of {", ".join(sorted(choices))}')
    return value
