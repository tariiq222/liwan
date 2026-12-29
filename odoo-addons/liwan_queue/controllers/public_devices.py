# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import fields, http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_feature,
)
from odoo.addons.liwan_queue.controllers.public_common import (
    DEVICE_COUNTER,
    DEVICE_LIMIT,
    answered,
    body_token,
    charge,
    open_service,
    public_refusals,
)
from odoo.addons.liwan_queue.models.queue_device import SEEN_CONTEXT, SEEN_TOKEN
from odoo.addons.liwan_queue.serializers.payload import parse_flag, reject_unknown
from odoo.addons.liwan_queue.serializers.queue_public import (
    dump_display_board,
    dump_kiosk_config,
    dump_public_issued,
    parse_public_issue,
)

DISPLAY_PATH = '/api/v1/public/queue/displays/<int:device_id>'
KIOSK_PATH = '/api/v1/public/queue/kiosks/<int:device_id>'
# A device polls every 3 seconds; that it was seen is written once in this time.
SEEN_INTERVAL = timedelta(minutes=1)


def _open_device(device_id, payload, kind):
    """The device of KIND the body's token opens, with this request charged to its budget."""
    device = request.env['liwan.queue.guest']._liwan_device(device_id, body_token(payload), kind)
    charge(device, DEVICE_COUNTER, DEVICE_LIMIT)
    return device


def _mark_seen(device, **reported):
    """Store that DEVICE polled, with what it REPORTED about itself, at most once in ``SEEN_INTERVAL``."""
    now = fields.Datetime.now()
    if not device.last_seen_at or now - device.last_seen_at >= SEEN_INTERVAL:
        device.with_context(**{SEEN_CONTEXT: SEEN_TOKEN}).write({'last_seen_at': now, **reported})


@answered
def _poll_display(device, payload):
    reject_unknown(payload, ('token', 'cursor', 'voice_available'))
    reported = {}
    if 'voice_available' in payload:
        reported['voice_available'] = 'yes' if parse_flag(payload['voice_available'], 'voice_available') else 'no'
    _mark_seen(device, **reported)
    board = device.env['liwan.queue.board']
    cursor = board._liwan_device_cursor(device)
    current = payload.get('cursor') == cursor
    return {'cursor': cursor, 'board': None if current else dump_display_board(board._liwan_display_board(device))}


@answered
def _poll_kiosk(device, payload):
    reject_unknown(payload, ('token', 'cursor'))
    _mark_seen(device)
    board = device.env['liwan.queue.board']
    cursor = board._liwan_device_cursor(device)
    current = payload.get('cursor') == cursor
    return {'cursor': cursor, 'config': None if current else dump_kiosk_config(board._liwan_kiosk_config(device))}


@answered
def _issue_at_kiosk(device, payload):
    reject_unknown(payload, ('token', 'queue_id', 'priority_id', 'request_key'))
    values = parse_public_issue(payload)
    service, issuer = device.env['liwan.queue.service'], f'device-{device.id}'
    # A repeat is answered first: what was issued stays issued, also when the service closed since.
    ticket = service._liwan_issued(issuer, values['request_key'])
    if not ticket:
        if device.env['liwan.queue.settings']._liwan_value(device.company_id, 'kiosk_walk_in') == 'forbidden':
            raise ApiError(409, 'conflict', request.env._('This kiosk does not issue tickets without an appointment.'))
        priority = _kiosk_priority(device, values['priority_id'])
        ticket = service._liwan_issue(
            open_service(device.queue_ids, values['queue_id']),
            source='kiosk',
            priority_class='special' if priority else 'walk_in',
            priority=priority,
            issuer=issuer,
            request_key=values['request_key'],
        )
    return dump_public_issued(ticket)


def _kiosk_priority(device, priority_id):
    """The category PRIORITY_ID when a visitor may choose it at a kiosk, or None when the body names none."""
    if priority_id is None:
        return None
    offered = device.env['liwan.queue.board']._liwan_kiosk_priorities(device.company_id)
    priority = offered.filtered(lambda category: category.id == priority_id)
    if not priority:
        raise ApiError(404, 'not_found', request.env._('This priority category does not exist.'), field='priority_id')
    return priority


class QueuePublicDevicesController(http.Controller):
    """What a paired display or kiosk reads and issues with its own token."""

    @http.route(DISPLAY_PATH + '/board', type='json2', auth='public', methods=['POST'], readonly=False, save_session=False)
    @api_handler
    @public_refusals
    @requires_feature('queue.enabled', 'queue.display', operation='read')
    def display_board(self, device_id, **payload):
        return _poll_display(_open_device(device_id, payload, 'display'), payload)

    @http.route(KIOSK_PATH + '/config', type='json2', auth='public', methods=['POST'], readonly=False, save_session=False)
    @api_handler
    @public_refusals
    @requires_feature('queue.enabled', 'queue.kiosk', operation='read')
    def kiosk_config(self, device_id, **payload):
        return _poll_kiosk(_open_device(device_id, payload, 'kiosk'), payload)

    @http.route(KIOSK_PATH + '/tickets', type='json2', auth='public', methods=['POST'], readonly=False, save_session=False)
    @api_handler
    @public_refusals
    @requires_feature('queue.enabled', 'queue.kiosk', operation='write')
    def kiosk_issue(self, device_id, **payload):
        return _issue_at_kiosk(_open_device(device_id, payload, 'kiosk'), payload)
