# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    get_record,
    parse_bool_arg,
    parse_page,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_healthcare.controllers.records import (
    READ_CAPABILITIES,
    get_company_record,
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
        return _page(SPECIALTY, [('company_id', '=', request.env.company.id)])

    @http.route('/api/v1/healthcare/specialties', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('healthcare.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def create_specialty(self, **payload):
        values = parse_entry(payload, creating=True)
        return dump_entry(request.env[SPECIALTY].create({**values, 'company_id': request.env.company.id}))

    @http.route('/api/v1/healthcare/specialties/<int:specialty_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('healthcare.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def patch_specialty(self, specialty_id, **payload):
        return _write(get_company_record(SPECIALTY, specialty_id), parse_entry(payload, creating=False))

    @http.route('/api/v1/healthcare/specialties/<int:specialty_id>/archive', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('healthcare.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def archive_specialty(self, specialty_id, **_):
        return _write(get_company_record(SPECIALTY, specialty_id), {'active': False})

    @http.route('/api/v1/healthcare/specialties/<int:specialty_id>/unarchive', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('healthcare.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def unarchive_specialty(self, specialty_id, **_):
        return _write(get_company_record(SPECIALTY, specialty_id), {'active': True})

    @http.route('/api/v1/healthcare/practitioner-grades', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('healthcare.enabled', operation='read')
    @requires_capability(*READ_CAPABILITIES, match='any')
    def list_grades(self, **_):
        return _page(GRADE, [])

    @http.route('/api/v1/healthcare/practitioner-grades', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('healthcare.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def create_grade(self, **payload):
        return dump_entry(request.env[GRADE].create(parse_entry(payload, creating=True)))

    @http.route('/api/v1/healthcare/practitioner-grades/<int:grade_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('healthcare.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def patch_grade(self, grade_id, **payload):
        return _write(get_record(GRADE, grade_id), parse_entry(payload, creating=False))

    @http.route('/api/v1/healthcare/practitioner-grades/<int:grade_id>/archive', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('healthcare.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def archive_grade(self, grade_id, **_):
        return _write(get_record(GRADE, grade_id), {'active': False})

    @http.route('/api/v1/healthcare/practitioner-grades/<int:grade_id>/unarchive', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('healthcare.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def unarchive_grade(self, grade_id, **_):
        return _write(get_record(GRADE, grade_id), {'active': True})


def _page(model, domain):
    """One page of the active entries of ``domain``, or of the archived ones with ``?archived=true``, filtered by ``?q=``."""
    request.env['liwan.access.service']._liwan_require_healthcare_reader()
    args = request.httprequest.args
    limit, offset = parse_page(args)
    domain = [*domain, ('active', '=', not parse_bool_arg(args, 'archived'))]
    if args.get('q'):
        domain.append(('name', 'ilike', args['q']))
    Model = request.env[model]
    return {
        'items': [dump_entry(entry) for entry in Model.search(domain, limit=limit, offset=offset)],
        'total': Model.search_count(domain),
    }


def _write(entry, values):
    entry.write(values)
    return dump_entry(entry)
