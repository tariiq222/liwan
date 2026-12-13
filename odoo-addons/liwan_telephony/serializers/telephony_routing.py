# Part of Odoo. See LICENSE file for full copyright and licensing details.
from .telephony_extension import dump_extension_ref
from odoo.addons.liwan_telephony.models.feature_registry import QUEUES_FEATURE


def dump_my_routing(extension):
    env = extension.env
    extensions = env['liwan.telephony.extension'].search([
        ('active', '=', True), ('company_id', '=', extension.company_id.id), ('id', '!=', extension.id),
    ])
    queues = env['liwan.telephony.queue'].browse()
    if env['liwan.entitlement.service']._liwan_feature_included(QUEUES_FEATURE):
        queues = queues.search([('active', '=', True), ('company_id', '=', extension.company_id.id)])
    return {
        'extension': dump_extension_ref(extension), 'doNotDisturb': bool(extension.routing_dnd),
        'ringSeconds': extension.routing_ring_seconds,
        'dndDestination': extension._liwan_routing_destination('routing_dnd'),
        'noAnswerDestination': extension._liwan_routing_destination('routing_no_answer'),
        'pending': bool(extension.routing_pending or (
            (extension.routing_dnd_queue_id or extension.routing_no_answer_queue_id)
            and not env['liwan.entitlement.service']._liwan_feature_included(QUEUES_FEATURE)
        )),
        'extensions': [dump_extension_ref(row) for row in extensions],
        'queues': [{'id': row.id, 'number': row.number, 'name': row.name} for row in queues],
    }
