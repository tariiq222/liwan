# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_subscriptions.models.access_service import READ, SETTINGS_MANAGE
from odoo.addons.liwan_subscriptions.serializers.settings import (
    dump_settings,
    parse_settings_write,
)

PATH = '/api/v1/subscriptions/settings'


def dump_current():
    settings = request.env['liwan.subscriptions.settings']
    return dump_settings(settings._liwan_current(), settings._liwan_can_manage())


class SubscriptionsSettingsController(http.Controller):

    @http.route(PATH, type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('subscriptions.enabled', operation='read')
    @requires_capability(READ, SETTINGS_MANAGE, match='any')
    def read_settings(self, **_):
        return dump_current()

    @http.route(PATH, type='json2', auth='user', methods=['PUT'], readonly=False)
    @api_handler
    @requires_feature('subscriptions.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def write_settings(self, **payload):
        values, revision = parse_settings_write(payload)
        request.env['liwan.subscriptions.settings']._liwan_current()._liwan_apply(values, revision)
        return dump_current()
