# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    get_record,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_healthcare.controllers.records import (
    READ_CAPABILITIES,
    dump_page,
    get_company_record,
    require_settings_manager,
)
from odoo.addons.liwan_healthcare.models.access_service import SETTINGS_MANAGE
from odoo.addons.liwan_healthcare.serializers.practitioner_lists import (
    dump_entry,
    parse_entry,
)

SPECIALTY = 'liwan.healthcare.specialty'
GRADE = 'liwan.healthcare.practitioner.grade'


class HealthcarePractitionerListsController(http.Controller):
    """The company's specialties and the tenant's practitioner grades; an entry is archived, never deleted."""

    @http.route('/api/v1/healthcare/specialties', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('healthcare.enabled', operation='read')
    @requires_capability(*READ_CAPABILITIES, match='any')
    def list_specialties(self, **_):
        return dump_page(SPECIALTY, [('company_id', '=', request.env.company.id)], dump_entry)

    @http.route('/api/v1/healthcare/specialties', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('healthcare.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def create_specialty(self, **payload):
        require_settings_manager()
        values = parse_entry(payload, creating=True)
        return dump_entry(request.env[SPECIALTY].create({**values, 'company_id': request.env.company.id}))

    @http.route('/api/v1/healthcare/specialties/<int:specialty_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('healthcare.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def patch_specialty(self, specialty_id, **payload):
        require_settings_manager()
        return _write(get_company_record(SPECIALTY, specialty_id), parse_entry(payload, creating=False))

    @http.route('/api/v1/healthcare/specialties/<int:specialty_id>/archive', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('healthcare.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def archive_specialty(self, specialty_id, **_):
        require_settings_manager()
        return _write(get_company_record(SPECIALTY, specialty_id), {'active': False})

    @http.route('/api/v1/healthcare/specialties/<int:specialty_id>/unarchive', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('healthcare.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def unarchive_specialty(self, specialty_id, **_):
        require_settings_manager()
        return _write(get_company_record(SPECIALTY, specialty_id), {'active': True})

    @http.route('/api/v1/healthcare/practitioner-grades', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('healthcare.enabled', operation='read')
    @requires_capability(*READ_CAPABILITIES, match='any')
    def list_grades(self, **_):
        return dump_page(GRADE, [], dump_entry)

    @http.route('/api/v1/healthcare/practitioner-grades', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('healthcare.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def create_grade(self, **payload):
        request.env[GRADE]._liwan_require_writer(payload)
        return dump_entry(request.env[GRADE].create(parse_entry(payload, creating=True)))

    @http.route('/api/v1/healthcare/practitioner-grades/<int:grade_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('healthcare.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def patch_grade(self, grade_id, **payload):
        request.env[GRADE]._liwan_require_writer(payload)
        return _write(get_record(GRADE, grade_id), parse_entry(payload, creating=False))

    @http.route('/api/v1/healthcare/practitioner-grades/<int:grade_id>/archive', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('healthcare.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def archive_grade(self, grade_id, **_):
        request.env[GRADE]._liwan_require_writer(['active'])
        return _write(get_record(GRADE, grade_id), {'active': False})

    @http.route('/api/v1/healthcare/practitioner-grades/<int:grade_id>/unarchive', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('healthcare.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def unarchive_grade(self, grade_id, **_):
        request.env[GRADE]._liwan_require_writer(['active'])
        return _write(get_record(GRADE, grade_id), {'active': True})


def _write(entry, values):
    entry.write(values)
    return dump_entry(entry)
