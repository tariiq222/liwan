# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.fields import Command
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_queue.controllers.queue_config import (
    get_company_record,
    require_services,
)
from odoo.addons.liwan_queue.models.access_service import SETTINGS_MANAGE
from odoo.addons.liwan_queue.serializers.queue_device import (
    dump_device,
    parse_device_patch,
    parse_pair,
)

KIND_FEATURES = {'kiosk': 'queue.kiosk', 'display': 'queue.display'}


class QueueDevicesController(http.Controller):
    """The devices of the working company. A pending pairing belongs to no branch yet, so no route lists it."""

    @http.route('/api/v1/queue/devices', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('queue.enabled', operation='read')
    @requires_capability(SETTINGS_MANAGE)
    def list_devices(self, **_):
        # The capability must be held in the working company, whose devices are read, not only in a branch of it.
        request.env['liwan.access.service']._liwan_require_capability(SETTINGS_MANAGE)
        devices = request.env['liwan.queue.device'].search([('company_id', '=', request.env.company.id)])
        return {'items': [dump_device(device) for device in devices], 'total': len(devices)}

    @http.route('/api/v1/queue/devices/pair', type='json2', auth='user', methods=['POST'])
    @api_handler
    @requires_feature('queue.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def pair_device(self, **payload):
        # A pending device has no company, so its record rule does not stop a manager of a branch alone.
        request.env['liwan.access.service']._liwan_require_capability(SETTINGS_MANAGE)
        Device = request.env['liwan.queue.device']
        values = parse_pair(payload, Device)
        request.env['liwan.entitlement.service'].require(KIND_FEATURES[values['kind']])
        require_services(values['queue_ids'], 'queue_ids')
        queues = request.env['liwan.queue.queue'].browse(values['queue_ids'])
        return dump_device(Device._liwan_bind(values['code'], values['kind'], values['name'], queues))

    @http.route('/api/v1/queue/devices/<int:device_id>', type='json2', auth='user', methods=['PATCH'])
    @api_handler
    @requires_feature('queue.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def patch_device(self, device_id, **payload):
        device = get_company_record('liwan.queue.device', device_id)
        values = parse_device_patch(payload)
        if 'queue_ids' in values:
            require_services(values['queue_ids'], 'queue_ids')
            values['queue_ids'] = [Command.set(values['queue_ids'])]
        device.write(values)
        return dump_device(device)

    @http.route('/api/v1/queue/devices/<int:device_id>', type='json2', auth='user', methods=['DELETE'])
    @api_handler
    @requires_feature('queue.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def delete_device(self, device_id, **_):
        get_company_record('liwan.queue.device', device_id).unlink()
        return {'deleted': True, 'id': device_id}
