# Part of Odoo. See LICENSE file for full copyright and licensing details.
from .telephony_call import _dt, _ref
from .telephony_extension import dump_extension_ref


def dump_break_reason(reason):
    return {'id': reason.id, 'name': reason.name, 'active': reason.active, 'sequence': reason.sequence}


def dump_break_reasons(reasons):
    return [dump_break_reason(reason) for reason in reasons]


def dump_agent(extension, registrations):
    """The one wire shape of an agent (packages/contracts/src/telephony/agent.ts).

    ``registrations`` maps an extension number to whether its device is registered; a number the phone system did not
    report is null. An extension whose status never changed has held it since it was created.
    """
    user = extension.user_id
    return {
        'extension': dump_extension_ref(extension),
        'user': {'id': user.id, 'name': user.name} if user else None,
        'status': extension.agent_status,
        'breakReason': _ref(extension.break_reason_id),
        'statusChangedAt': _dt(extension.agent_status_changed_at or extension.create_date),
        'autoReason': extension.agent_auto_reason or None,
        'deviceRegistered': registrations.get(extension.number),
        'queues': [
            _ref(queue) for queue in extension.env['liwan.telephony.queue'].search(
                [('member_ids.extension_id', '=', extension.id)],
            )
        ],
    }


def dump_agents(extensions, registrations):
    return [dump_agent(extension, registrations) for extension in extensions]
