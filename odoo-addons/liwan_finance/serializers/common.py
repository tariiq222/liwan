# Part of Odoo. See LICENSE file for full copyright and licensing details.
from functools import partial

from odoo.addons.liwan_api.serializers.common import ref

UNSET = object()  # "not asked yet", for a value whose answer may itself be None

# The {id, name} reference of a related record, named by its display name, or None when it is empty.
dump_ref = partial(ref, label='display_name')


def dump_number(name):
    """The assigned document number, or None while Odoo has not numbered it yet (empty or the draft '/')."""
    return None if not name or name == '/' else name


def dump_day(value):
    """ISO-8601 date string of a date field value, or None."""
    return value.isoformat() if value else None


def _guarded_payload(payload, label, label_key):
    """``payload`` under the guard's label, naming no partner (a shape without one keeps none)."""
    return {**payload, label_key: label, **({'partner': None} if 'partner' in payload else {})}


def collapse_guarded_lines(lines, payload_of, sums, label_key):
    """``payload_of`` of every line, the lines of one guard group emitted as one.

    The guard names the lines this caller must not read item by item. Such a line keeps its amount visible only
    through its group: the ``sums`` keys of the group's payloads are added up into the group's last payload, so a
    running balance stays the balance after the group and the totals of the books are unchanged. Its ``label_key``
    becomes the group's label and it names no partner.
    """
    guards = lines.env['liwan.finance.line.payload']._liwan_line_guards(lines) if lines else {}
    if not guards:
        return [payload_of(line) for line in lines]
    emitted, places = [], {}
    for line in lines:
        payload = payload_of(line)
        guard = guards.get(line)
        if guard is None:
            emitted.append(payload)
            continue
        group, label = guard
        payload = _guarded_payload(payload, label, label_key)
        if group in places:
            index = places[group]
            emitted[index] = {**payload, **{key: emitted[index][key] + payload[key] for key in sums}}
        else:
            places[group] = len(emitted)
            emitted.append(payload)
    return emitted


def mask_guarded_lines(lines, payload_of, label_key):
    """``payload_of`` of every line, a guarded one under its label and naming no partner, one payload per line.

    For the line a caller matches by id: its amount is the matching contract, so only its own text goes.
    """
    guards = lines.env['liwan.finance.line.payload']._liwan_line_guards(lines) if lines else {}
    return [
        _guarded_payload(payload_of(line), guards[line][1], label_key) if line in guards else payload_of(line)
        for line in lines
    ]
