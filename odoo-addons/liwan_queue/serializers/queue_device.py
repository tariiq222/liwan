# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.serializers.common import iso
from odoo.addons.liwan_queue.serializers.payload import (
    parse_choice,
    parse_id_list,
    parse_text,
    reject_unknown,
    require_fields,
)

PAIR_FIELDS = ('code', 'kind', 'name', 'queue_ids')
PATCH_FIELDS = ('name', 'queue_ids')


def dump_device(device):
    # Only a display speaks, and its answer is unknown until it first polls.
    reports_voice = device.kind == 'display' and device.last_seen_at
    return {
        'id': device.id,
        'name': device.name,
        'kind': device.kind,
        # An archived service stays linked, so a save of what was read does not drop it.
        'queue_ids': device.with_context(active_test=False).queue_ids.ids,
        'paired_at': iso(device.paired_at),
        'last_seen_at': iso(device.last_seen_at),
        'voice_available': device.voice_available if reports_voice else None,
    }


def dump_pairing(device, code, secret):
    return {
        'device_id': device.id,
        'code': code,
        'secret': secret,
        'expires_at': iso(device.pairing_expires_at),
    }


def parse_pair(payload, model):
    """The four values of a pairing; ``queue_ids`` stays a list of ids: the controller owns the company check."""
    reject_unknown(payload, PAIR_FIELDS)
    require_fields(payload, PAIR_FIELDS)
    return {
        'code': parse_text(payload['code'], 'code'),
        'kind': parse_choice(payload['kind'], 'kind', model),
        'name': parse_text(payload['name'], 'name'),
        'queue_ids': parse_id_list(payload['queue_ids'], 'queue_ids'),
    }


def parse_device_patch(payload):
    reject_unknown(payload, PATCH_FIELDS)
    parsers = {'name': parse_text, 'queue_ids': parse_id_list}
    return {name: parsers[name](value, name) for name, value in payload.items()}
