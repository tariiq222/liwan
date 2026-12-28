# Part of Odoo. See LICENSE file for full copyright and licensing details.
from psycopg2.errors import UniqueViolation

from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_queue.models.access_service import SETTINGS_MANAGE
from odoo.addons.liwan_queue.serializers.queue_settings import (
    dump_settings,
    parse_settings,
)

STALE_MESSAGE = 'queue settings changed; reload before saving'


class QueueSettingsController(http.Controller):

    @http.route('/api/v1/queue/settings', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('queue.enabled', operation='read')
    @requires_capability(SETTINGS_MANAGE)
    def get_settings(self, **_):
        # The capability must be held in the working company, whose row is read, not only in a branch of it.
        request.env['liwan.access.service']._liwan_require_capability(SETTINGS_MANAGE)
        return dump_settings(request.env.company, request.env.user)

    @http.route('/api/v1/queue/settings', type='json2', auth='user', methods=['PATCH'])
    @api_handler
    @requires_feature('queue.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def patch_settings(self, **payload):
        request.env['liwan.access.service']._liwan_require_capability(SETTINGS_MANAGE)
        model = request.env['liwan.queue.settings']
        parsed = parse_settings(payload, model)
        revision = parsed['revision']
        company = request.env.company
        row = model._liwan_for(company)
        if revision != (row.revision if row else 0):
            raise ApiError(409, 'conflict', STALE_MESSAGE)
        try:
            with request.env.cr.savepoint():
                if row:
                    row.write({**parsed['values'], 'revision': revision + 1})
                else:
                    model.create({**parsed['values'], 'company_id': company.id})
        except UniqueViolation as error:
            raise ApiError(409, 'conflict', STALE_MESSAGE) from error
        return dump_settings(company, request.env.user)
