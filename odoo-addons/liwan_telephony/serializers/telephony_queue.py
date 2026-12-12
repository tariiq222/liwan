# Part of Odoo. See LICENSE file for full copyright and licensing details.
from .telephony_destination import dump_destination
from .telephony_extension import dump_extension_ref


def dump_queue(queue):
    """The one wire shape of a queue (packages/contracts/src/telephony/queue.ts)."""
    return {
        'id': queue.id,
        'name': queue.name,
        'number': queue.number,
        'companyId': queue.company_id.id,
        'active': queue.active,
        'strategy': queue.strategy,
        'maxWaitSeconds': queue.max_wait_seconds,
        'noAnswerRetries': queue.no_answer_retries,
        'maxWaitingCallers': queue.max_waiting_callers,
        'holdMusic': queue.hold_music,
        'positionAnnouncement': queue.position_announcement,
        'waitTimeAnnouncement': queue.wait_time_announcement,
        'positionAnnouncementSeconds': queue.position_announcement_seconds,
        'recording': queue.recording,
        'callbackEnabled': queue.callback_enabled,
        'callbackDelaySeconds': queue.callback_delay_seconds,
        'callbackPromptId': queue.callback_prompt_id.id or None,
        'noAnswerDestination': dump_destination(
            queue.no_answer_type,
            extension=queue.no_answer_extension_id,
            queue=queue.no_answer_queue_id,
            announcement=queue.no_answer_announcement,
            number=queue.no_answer_number,
        ),
        'members': [
            {'extension': dump_extension_ref(member.extension_id), 'position': member.position}
            for member in queue.member_ids.sorted('position')
        ],
    }


def dump_queues(queues):
    return [dump_queue(queue) for queue in queues]
