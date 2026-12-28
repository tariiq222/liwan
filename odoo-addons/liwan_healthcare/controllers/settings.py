# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_healthcare.models.access_service import (
    AUDIT_READ,
    ENCOUNTERS_MANAGE,
    PATIENTS_MANAGE,
    PATIENTS_READ,
    PRESCRIPTIONS_SIGN,
    RECORDS_BREAK_GLASS,
    RECORDS_CONFIDENTIAL,
    RECORDS_EXPORT,
    RECORDS_READ,
    RECORDS_WRITE,
    SETTINGS_MANAGE,
)
from odoo.addons.liwan_healthcare.serializers.settings import (
    dump_settings,
    parse_settings_patch,
)

# Every capability of the application, spelled out because the route gate tools read the keys statically.
READ_CAPABILITIES = (
    PATIENTS_READ, PATIENTS_MANAGE, ENCOUNTERS_MANAGE, RECORDS_READ, RECORDS_WRITE, RECORDS_CONFIDENTIAL,
    RECORDS_BREAK_GLASS, RECORDS_EXPORT, PRESCRIPTIONS_SIGN, AUDIT_READ, SETTINGS_MANAGE,
)


class HealthcareSettingsController(http.Controller):

    @http.route('/api/v1/healthcare/settings', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('healthcare.enabled', operation='read')
    @requires_capability(*READ_CAPABILITIES, match='any')
    def get_settings(self, **_):
        return _dump_current()

    @http.route('/api/v1/healthcare/settings', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('healthcare.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def patch_settings(self, **payload):
        revision, values = parse_settings_patch(payload)
        request.env['liwan.healthcare.settings']._liwan_apply(values, revision)
        return _dump_current()


def _dump_current():
    model = request.env['liwan.healthcare.settings']
    return dump_settings(model._liwan_effective(), model._liwan_current().revision)
