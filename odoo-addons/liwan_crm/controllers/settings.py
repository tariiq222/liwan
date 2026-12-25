# Part of Odoo. See LICENSE file for full copyright and licensing details.
from psycopg2.errors import UniqueViolation

from odoo import Command, http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_crm.models.distribution import AGENT_NOT_ELIGIBLE
from odoo.addons.liwan_crm.serializers.settings import (
    dump_settings,
    dump_terms,
    parse_settings_patch,
)

STALE = 'CRM settings changed; reload before saving'


class CrmSettingsController(http.Controller):

    @http.route('/api/v1/crm/settings', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('crm.enabled', operation='read')
    @requires_capability('crm.settings.read')
    def get_settings(self, **_):
        return _dump_current()

    @http.route('/api/v1/crm/terms', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('crm.enabled', operation='read')
    @requires_capability('crm.leads.read')
    def get_terms(self, **_):
        # Display words only: every CRM user needs them to read the screens, unlike the policy values.
        return dump_terms(request.env['liwan.crm.settings']._liwan_effective())

    @http.route('/api/v1/crm/settings', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('crm.enabled', operation='write')
    @requires_capability('crm.settings.manage')
    def patch_settings(self, **payload):
        parsed = parse_settings_patch(payload, _lead_properties_definition())
        vals = parsed['vals']
        if parsed['user_ids'] is not None:
            vals['distribution_user_ids'] = [Command.set(_existing_company_users(parsed['user_ids']))]
        vals.update(_start_stage(parsed.get('start_stage_id', False)))
        model = request.env['liwan.crm.settings']
        row = model._liwan_current()
        revision = parsed['revision']
        if revision != (row.revision if row else 0):
            raise ApiError(409, 'conflict', STALE)
        try:
            with request.env.cr.savepoint():
                if parsed['lead_properties'] is not None:
                    request.env['res.company']._liwan_set_lead_properties_definition(parsed['lead_properties'])
                if row:
                    row.write({**vals, 'revision': revision + 1})
                else:
                    model.create({**vals, 'company_id': request.env.company.id})
        except UniqueViolation as error:
            raise ApiError(409, 'conflict', STALE) from error
        return _dump_current()


def _lead_properties_definition():
    return request.env['res.company']._liwan_lead_properties_definition()


def _dump_current():
    model = request.env['liwan.crm.settings']
    row = model._liwan_current()
    effective = model._liwan_effective()
    users = request.env['res.users'].browse(effective['distribution_user_ids'])
    return dump_settings(
        effective, row.revision if row else 0, users, _lead_properties_definition(),
        request.env['liwan.access.service']._liwan_can_manage_tenant_lists(),
    )


def _existing_company_users(user_ids):
    users = request.env['res.users'].search([
        ('id', 'in', user_ids), ('company_ids', 'in', request.env.company.id),
    ]).filtered(lambda user: not request.env['liwan.access.service']._liwan_is_vendor_support(user))
    if set(users.ids) != set(user_ids):
        raise ApiError(
            422, 'invalid', 'every user must belong to the current company and take opportunities',
            field='distribution_user_ids', details={'reason': AGENT_NOT_ELIGIBLE},
        )
    return users.ids


def _start_stage(stage_id):
    """The start-stage choice of a values patch: the chosen stage must be an active open stage of
    the company, and a chosen stage switches the mode to `stage`; clearing the stage clears the mode
    too. `False` (a preset patch, or the body omitted it) keeps every other field untouched."""

    if stage_id is False:
        return {}
    if stage_id is None:
        return {'start_stage_id': False, 'start_stage_mode': 'auto'}
    stage = request.env['crm.stage'].search(
        [('id', '=', stage_id), ('active', '=', True), ('is_won', '=', False)], limit=1,
    )
    if not stage:
        raise ApiError(422, 'invalid', 'the start stage must be an active open stage', field='start_stage_id')
    return {'start_stage_id': stage.id, 'start_stage_mode': 'stage'}
