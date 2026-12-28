# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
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
from odoo.addons.liwan_healthcare.serializers.practitioner import (
    LINKS,
    dump_link,
    dump_practitioner,
    parse_filters,
    parse_practitioner,
)

PRACTITIONER = 'liwan.healthcare.practitioner'


class HealthcarePractitionersController(http.Controller):
    """The practitioners of the working company; one is archived, never deleted."""

    @http.route('/api/v1/healthcare/practitioners', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('healthcare.enabled', operation='read')
    @requires_capability(*READ_CAPABILITIES, match='any')
    def list_practitioners(self, **_):
        domain = [('company_id', '=', request.env.company.id), *parse_filters(request.httprequest.args)]
        today = _company_today()
        return dump_page(PRACTITIONER, domain, lambda practitioner: dump_practitioner(practitioner, today))

    @http.route('/api/v1/healthcare/practitioners', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('healthcare.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def create_practitioner(self, **payload):
        require_settings_manager()
        Practitioner = request.env[PRACTITIONER]
        values = _checked(Practitioner, parse_practitioner(payload, creating=True))
        return _dump(Practitioner.create({**values, 'company_id': request.env.company.id}))

    @http.route('/api/v1/healthcare/practitioners/<int:practitioner_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('healthcare.enabled', operation='read')
    @requires_capability(*READ_CAPABILITIES, match='any')
    def get_practitioner(self, practitioner_id, **_):
        return _dump(get_company_record(PRACTITIONER, practitioner_id))

    @http.route('/api/v1/healthcare/practitioners/<int:practitioner_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('healthcare.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def patch_practitioner(self, practitioner_id, **payload):
        require_settings_manager()
        practitioner = get_company_record(PRACTITIONER, practitioner_id)
        return _write(practitioner, _checked(practitioner, parse_practitioner(payload, creating=False)))

    @http.route('/api/v1/healthcare/practitioners/<int:practitioner_id>/archive', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('healthcare.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def archive_practitioner(self, practitioner_id, **_):
        require_settings_manager()
        return _write(get_company_record(PRACTITIONER, practitioner_id), {'active': False})

    @http.route('/api/v1/healthcare/practitioners/<int:practitioner_id>/unarchive', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('healthcare.enabled', operation='write')
    @requires_capability(SETTINGS_MANAGE)
    def unarchive_practitioner(self, practitioner_id, **_):
        require_settings_manager()
        return _write(get_company_record(PRACTITIONER, practitioner_id), {'active': True})


def _company_today():
    # A license is judged on the day of the company, whoever reads it.
    return request.env['liwan.entitlement.service']._liwan_company_today(request.env.company)


def _dump(practitioner):
    return dump_practitioner(practitioner, _company_today())


def _write(practitioner, values):
    practitioner.write(values)
    return _dump(practitioner)


def _checked(practitioner, values):
    """The VALUES to write on PRACTITIONER (empty for a new one), or a refusal naming the field. A link sent back unchanged
    is left out, not picked again: its record may be archived since, or its account gone."""
    if bool(values.get('user_id', practitioner.user_id.id)) == bool(values.get('name', practitioner.name)):
        raise ApiError(422, 'invalid', 'a practitioner has either an account or a name of its own', field='user_id')
    changed = {field: value for field, value in values.items() if field not in LINKS or value != practitioner[field].id}
    if changed.get('user_id'):
        _require_free_account(changed['user_id'])
    _require_pick('liwan.healthcare.specialty', changed, 'specialty_id')
    _require_pick('liwan.healthcare.practitioner.grade', changed, 'grade_id')
    _require_pick(PRACTITIONER, changed, 'supervisor_id')
    return changed


def _require_free_account(user_id):
    """422 for an account outside the people of the company, 409 for one that already has a practitioner there."""
    # The directory accepts vendor support, for a record that already names it; the model refuses it as a new account.
    if not request.env['liwan.directory']._liwan_people([user_id]):
        raise ApiError(422, 'invalid', 'the account is not one of the people of this company', field='user_id')
    # An archived practitioner still holds its account.
    existing = request.env[PRACTITIONER].with_context(active_test=False).search([
        ('user_id', '=', user_id), ('company_id', '=', request.env.company.id),
    ])
    if existing:
        raise ApiError(
            409, 'conflict', f'this account already has the practitioner {existing.display_name}', field='user_id',
            details={'practitioner': dump_link(existing)},
        )


def _require_pick(model, values, field):
    # The search leaves out archived records, and the record rules those of another company.
    if values.get(field) and not request.env[model].search_count([('id', '=', values[field])]):
        raise ApiError(422, 'invalid', 'pick an active record of this company', field=field)
