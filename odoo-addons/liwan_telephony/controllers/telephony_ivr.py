# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from .telephony_lines import _no_extra_keys
from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_telephony.models.feature_registry import (
    EVENTS_FEATURE,
    IVR_FEATURE,
)
from odoo.addons.liwan_telephony.serializers.telephony_ivr import dump_prompt


def get_prompt(prompt_id):
    prompt = request.env['liwan.telephony.prompt'].search([
        ('id', '=', prompt_id), ('company_id', '=', request.env.company.id),
    ], limit=1)
    if not prompt:
        raise ApiError(404, 'not_found', request.env._('The recording was not found.'))
    return prompt


class TelephonyIvrController(http.Controller):
    @http.route('/api/v1/telephony/prompts', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(EVENTS_FEATURE, IVR_FEATURE, operation='read')
    @requires_capability('telephony.manage')
    def list_prompts(self, **payload):
        _no_extra_keys(payload, frozenset())
        prompts = request.env['liwan.telephony.prompt'].search([('company_id', '=', request.env.company.id)])
        return {'items': [dump_prompt(prompt) for prompt in prompts], 'total': len(prompts)}

    @http.route('/api/v1/telephony/prompts', type='json2', auth='user', methods=['POST'])
    @api_handler
    @requires_feature(EVENTS_FEATURE, IVR_FEATURE, operation='write')
    @requires_capability('telephony.manage')
    def upload_prompt(self, **payload):
        _no_extra_keys(payload, frozenset({'name', 'filename', 'contentBase64'}))
        prompt = request.env['liwan.telephony.prompt']._liwan_upload(payload.get('name'), payload.get('filename'), payload.get('contentBase64'))
        return dump_prompt(prompt)

    @http.route('/api/v1/telephony/prompts/<int:prompt_id>/preview', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(EVENTS_FEATURE, IVR_FEATURE, operation='read')
    @requires_capability('telephony.manage')
    def preview_prompt(self, prompt_id, **payload):
        prompt = get_prompt(prompt_id)
        _no_extra_keys(payload, frozenset())
        return {'contentBase64': prompt.with_context(bin_size=False).content.decode('ascii')}

    @http.route('/api/v1/telephony/prompts/<int:prompt_id>', type='json2', auth='user', methods=['DELETE'])
    @api_handler
    @requires_feature(EVENTS_FEATURE, IVR_FEATURE, operation='write')
    @requires_capability('telephony.manage')
    def delete_prompt(self, prompt_id, **payload):
        prompt = get_prompt(prompt_id)
        _no_extra_keys(payload, frozenset())
        prompt.unlink()
        return {'deleted': True, 'id': prompt_id}

    @http.route('/api/v1/telephony/ivr', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(EVENTS_FEATURE, IVR_FEATURE, operation='read')
    @requires_capability('telephony.manage')
    def get_ivr(self, **payload):
        _no_extra_keys(payload, frozenset())
        return request.env['liwan.telephony.ivr']._liwan_current()._liwan_status()

    @http.route('/api/v1/telephony/ivr', type='json2', auth='user', methods=['PUT'])
    @api_handler
    @requires_feature(EVENTS_FEATURE, IVR_FEATURE, operation='write')
    @requires_capability('telephony.manage')
    def save_ivr(self, **payload):
        _no_extra_keys(payload, frozenset({'revision', 'draft'}))
        return request.env['liwan.telephony.ivr']._liwan_current(create=True)._liwan_save(payload.get('revision'), payload.get('draft'))

    @http.route('/api/v1/telephony/ivr/activate', type='json2', auth='user', methods=['POST'])
    @api_handler
    @requires_feature(EVENTS_FEATURE, IVR_FEATURE, operation='write')
    @requires_capability('telephony.manage')
    def activate_ivr(self, **payload):
        _no_extra_keys(payload, frozenset({'revision'}))
        return request.env['liwan.telephony.ivr']._liwan_current(create=True)._liwan_activate(payload.get('revision'))
