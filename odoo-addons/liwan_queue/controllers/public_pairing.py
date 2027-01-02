# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import api_handler, requires_feature
from odoo.addons.liwan_queue.controllers.public_common import (
    DEVICE_COUNTER,
    DEVICE_LIMIT,
    answered,
    charge,
    public_refusals,
)
from odoo.addons.liwan_queue.serializers.payload import reject_unknown
from odoo.addons.liwan_queue.serializers.queue_device import dump_pairing

PAIRING_PATH = '/api/v1/public/queue/pairing'
# New codes of the whole tenant a minute: whoever asks for one has no secret yet, so the tenant's profile is charged.
PAIRING_COUNTER = 'queue.pairing'
PAIRING_LIMIT = 30


@answered
def _new_pairing():
    return dump_pairing(*request.env['liwan.queue.guest']._liwan_new_pairing())


@answered
def _pairing_status(device, payload):
    reject_unknown(payload, ('device_id', 'secret'))
    if not device.company_id:
        return {'state': 'pending', 'kind': None, 'token': None}
    return {'state': 'paired', 'kind': device.kind, 'token': request.env['liwan.queue.guest']._liwan_claim_token(device)}


class QueuePairingController(http.Controller):
    """An unpaired device asks for a code, shows it, and polls with its secret until a manager binds the code."""

    @http.route(PAIRING_PATH, type='json2', auth='public', methods=['POST'], readonly=False, save_session=False)
    @api_handler
    @public_refusals
    @requires_feature('queue.kiosk', 'queue.display', match='any')
    def create_pairing(self, **payload):
        reject_unknown(payload, ())
        # First, because its row makes concurrent requests take turns, so the cap on pending devices is exact.
        charge(request.env['liwan.entitlement.service']._liwan_profile(), PAIRING_COUNTER, PAIRING_LIMIT)
        return _new_pairing()

    @http.route(PAIRING_PATH + '/status', type='json2', auth='public', methods=['POST'], readonly=False, save_session=False)
    @api_handler
    @public_refusals
    @requires_feature('queue.kiosk', 'queue.display', match='any')
    def pairing_status(self, **payload):
        device = request.env['liwan.queue.guest']._liwan_pending(payload.get('device_id'), payload.get('secret'))
        charge(device, DEVICE_COUNTER, DEVICE_LIMIT)
        return _pairing_status(device, payload)
