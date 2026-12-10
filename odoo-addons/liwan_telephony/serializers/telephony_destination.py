# Part of Odoo. See LICENSE file for full copyright and licensing details.
from .telephony_extension import dump_extension_ref


def dump_destination(kind, *, extension, queue, announcement=None, number=None):
    """The one wire shape of a destination (packages/contracts/src/telephony/destination.ts): the member ``kind``
    names is set and the rest are null."""
    return {
        'type': kind,
        'extension': dump_extension_ref(extension) if extension else None,
        'queue': {'id': queue.id, 'name': queue.name} if queue else None,
        'announcement': announcement or None,
        'number': number or None,
    }
