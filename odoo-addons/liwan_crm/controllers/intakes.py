# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command, http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    parse_page,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_crm.models.distribution import agent_not_eligible
from odoo.addons.liwan_crm.serializers.intake import dump_intake, parse_intake_body
from odoo.addons.liwan_crm.serializers.lists import parse_active_filter

BASE = '/api/v1/crm/intakes'
MODEL = 'crm.lead.intake'
STALE = 'The intake changed; reload before saving'


def _dump(intake):
    return dump_intake(intake, request.env[MODEL]._liwan_turnstile_connection())


def _require_existing(model, ids, field):
    """422 unless every id names a record the caller can see (the model's own company rules apply)."""
    found = request.env[model].search([('id', 'in', ids)])
    if set(found.ids) != set(ids):
        raise ApiError(422, 'invalid', 'must name existing records', field=field)
    return found


def _check_references(values):
    """The records a body names exist and belong to the company: an active source, a team, an eligible agent, tags."""
    if 'source_id' in values:
        source = request.env['utm.source'].search([('id', '=', values['source_id'])])
        if not source:
            raise ApiError(422, 'invalid', 'the source must be an active source', field='source_id')
    if values.get('team_id'):
        team = _require_existing('crm.team', [values['team_id']], 'team_id')
        if team.company_id and team.company_id != request.env.company:
            raise ApiError(422, 'invalid', 'the team must belong to the current company', field='team_id')
    if values.get('user_id'):
        agents = request.env['liwan.crm.distribution']._liwan_eligible_agents(request.env.company)
        if values['user_id'] not in agents.ids:
            raise agent_not_eligible()
    if values.get('tag_ids'):
        _require_existing('crm.tag', values['tag_ids'], 'tag_ids')


def _check_policies(values, intake=None):
    """The fixed mode determines its human check and whether it can receive sales requests.

    ``intake`` is the stored intake of a patch; a create has none and starts from ``off``. The mode never changes and
    the stored check follows it, so only a create can turn the check on.
    """
    mode = values.get('mode') or intake.mode
    allow_sales_requests = values.get('allow_sales_requests', intake.allow_sales_requests if intake else False)
    purpose = values.get('submission_purpose', intake.submission_purpose if intake else 'any')
    if purpose != 'any' and (mode != 'server' or not allow_sales_requests):
        raise ApiError(422, 'invalid', 'a restricted submission purpose requires a server intake with sales requests enabled', field='submission_purpose')
    if allow_sales_requests and mode != 'server':
        raise ApiError(422, 'invalid', 'sales requests require a server intake', field='allow_sales_requests')
    human_check = values.get('human_check') or (intake.human_check if intake else 'off')
    if mode == 'web_form' and human_check != 'turnstile':
        raise ApiError(422, 'invalid', 'a web form intake needs the Turnstile human check', field='human_check')
    if mode == 'server' and human_check != 'off':
        raise ApiError(422, 'invalid', 'a server intake has no human check', field='human_check')
    if intake is None and human_check == 'turnstile' and not request.env[MODEL]._liwan_turnstile_connection():
        raise ApiError(422, 'invalid', 'connect a Turnstile account in the integrations first', field='human_check')


def _stored_values(values):
    stored = dict(values)
    if 'tag_ids' in stored:
        stored['tag_ids'] = [Command.set(stored['tag_ids'])]
    return stored


class CrmIntakeController(http.Controller):

    @http.route(BASE, type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('crm.enabled', operation='read')
    @requires_capability('crm.settings.read')
    def list_intakes(self, **_):
        active = parse_active_filter(request.httprequest.args)
        domain = [('company_id', '=', request.env.company.id)]
        if active is not None:
            domain.append(('active', '=', active))
        limit, offset = parse_page(request.httprequest.args)
        intakes = request.env[MODEL].with_context(active_test=False)
        return {
            'items': [_dump(intake) for intake in intakes.search(domain, limit=limit, offset=offset)],
            'total': intakes.search_count(domain),
        }

    @http.route(BASE, type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('crm.enabled', operation='write')
    @requires_capability('crm.settings.manage')
    def create_intake(self, **payload):
        _revision, values = parse_intake_body(payload, creating=True)
        _check_references(values)
        _check_policies(values)
        created = request.env[MODEL].create({**_stored_values(values), 'company_id': request.env.company.id})
        return request.make_json_response(_dump(created), status=201)

    @http.route(f'{BASE}/<int:intake_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('crm.enabled', operation='read')
    @requires_capability('crm.settings.read')
    def get_intake(self, intake_id, **_):
        return _dump(_find(intake_id))

    @http.route(f'{BASE}/<int:intake_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('crm.enabled', operation='write')
    @requires_capability('crm.settings.manage')
    def patch_intake(self, intake_id, **payload):
        if 'mode' in payload:
            raise ApiError(422, 'invalid', 'the mode of an intake is fixed at create', field='mode')
        intake = _find(intake_id)
        revision, values = parse_intake_body(payload, creating=False)
        if revision != intake.revision:
            raise ApiError(409, 'conflict', STALE)
        _check_references(values)
        _check_policies(values, intake)
        intake.write({**_stored_values(values), 'revision': revision + 1})
        return _dump(intake)


def _find(intake_id):
    """The intake of the current company, archived ones included; 404 for a missing or another company's alike."""
    intake = request.env[MODEL].with_context(active_test=False).search(
        [('id', '=', intake_id), ('company_id', '=', request.env.company.id)], limit=1,
    )
    if not intake:
        raise ApiError(404, 'not_found', 'Record does not exist')
    return intake
