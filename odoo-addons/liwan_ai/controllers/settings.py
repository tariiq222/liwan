# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, http
from odoo.http import request

from odoo.addons.liwan_ai.models.access_service import AI_SETTINGS_MANAGE
from odoo.addons.liwan_ai.models.consent_text import CONSENT_TEXT_HASH, CONSENT_VERSION
from odoo.addons.liwan_ai.models.knowledge_indexer import KNOWLEDGE_FEATURE
from odoo.addons.liwan_ai.serializers.monitoring import dump_monitoring
from odoo.addons.liwan_ai.serializers.settings import (
    CONFIG_KEY,
    dump_settings,
    parse_config_part,
    parse_consent,
    parse_settings_patch,
)
from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_api.models.ai_agent_registry import AI_SERVICE_FEATURE

# The values a demo never takes: its own provider key, contact with outside parties and the knowledge embedding.
DEMO_REFUSED_SETTINGS = {'provider_mode': 'tenant_key', 'external_send': 'approve', 'knowledge_enabled': True}


def require_tenant_manager():
    """The provider mode and the AI acknowledgement bind every company of the tenant: only a settings manager of its
    root company reads or changes them, never the manager of one branch company."""
    root = request.env['liwan.entitlement.service']._liwan_profile().root_company_id
    if not request.env['liwan.access.service']._liwan_has_capability(request.env.user, AI_SETTINGS_MANAGE, company=root):
        raise ApiError(403, 'forbidden', 'the AI settings belong to the managers of the root company')


def require_company_manager():
    """Company notes belong to one company: only a settings manager of the session's own company reviews them. The route
    gate also admits a grant held in a branch below it, which must not open the notes of the company above."""
    env = request.env
    if not env['liwan.access.service']._liwan_has_capability(env.user, AI_SETTINGS_MANAGE, company=env.company):
        raise ApiError(403, 'forbidden', 'the company notes belong to the AI settings managers of this company')
    return env.company


def require_allowed_settings(values):
    """Refuse a demo's write of one of ``DEMO_REFUSED_SETTINGS``: the guard of every route that writes the settings."""
    if any(values.get(field) == value for field, value in DEMO_REFUSED_SETTINGS.items()):
        request.env['liwan.entitlement.service']._liwan_require_external_comms()


class AiSettingsController(http.Controller):
    """The tenant administrator's AI policy: provider mode, AI acknowledgement, usage and monitoring."""

    @http.route('/api/v1/ai/settings', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(AI_SERVICE_FEATURE, operation='read')
    @requires_capability(AI_SETTINGS_MANAGE)
    def read_settings(self, **_):
        require_tenant_manager()
        return dump_settings(request.env)

    @http.route('/api/v1/ai/settings', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature(AI_SERVICE_FEATURE, operation='write')
    @requires_capability(AI_SETTINGS_MANAGE)
    def write_settings(self, **payload):
        require_tenant_manager()
        values, revision = parse_settings_patch(payload)
        require_allowed_settings(values)
        if values.get('knowledge_enabled') is True:
            request.env['liwan.entitlement.service'].require(KNOWLEDGE_FEATURE)
        settings = request.env['liwan.ai.settings']._liwan_current()
        if settings.revision != revision:
            raise ApiError(409, 'conflict', 'the AI settings changed since they were read')
        settings.write({**values, 'revision': revision + 1})
        return dump_settings(request.env)

    @http.route('/api/v1/ai/consent', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(AI_SERVICE_FEATURE, operation='write')
    @requires_capability(AI_SETTINGS_MANAGE)
    def sign_consent(self, **payload):
        request.env['liwan.access.service']._liwan_require_decider()
        require_tenant_manager()
        parse_consent(payload)
        Consent = request.env['liwan.ai.consent']
        if not Consent._liwan_valid():
            Consent.create({
                'user_id': request.env.uid,
                'signed_at': fields.Datetime.now(),
                'text_version': CONSENT_VERSION,
                'text_hash': CONSENT_TEXT_HASH,
            })
        return dump_settings(request.env)

    @http.route('/api/v1/ai/consent/revoke', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(AI_SERVICE_FEATURE, operation='read')
    @requires_capability(AI_SETTINGS_MANAGE)
    def revoke_consent(self, **_):
        request.env['liwan.access.service']._liwan_require_decider()
        # Withdrawing the acknowledgement is the tenant's own erase of its AI consent, not a business write: it must work
        # while the tenant is read-only, so the data it protects leaves the platform whatever the invoice says.
        require_tenant_manager()
        # Every valid row, not one: a consent signed twice must not survive its revocation.
        consent = request.env['liwan.ai.consent']._liwan_valid_all()
        if not consent:
            raise ApiError(404, 'not_found', 'there is no consent to revoke')
        consent.write({'revoked_at': fields.Datetime.now(), 'revoked_by_id': request.env.uid})
        return dump_settings(request.env)

    @http.route('/api/v1/ai/config/authorize', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(AI_SERVICE_FEATURE, operation='write')
    @requires_capability(AI_SETTINGS_MANAGE)
    def authorize_config_write(self, **payload):
        """Answers whether the caller may change a ``part`` of the tenant's AI configuration in the AI service (its own key or the
        retention): the Nuxt server asks before it forwards such a change, so a read-only or expired tenant cannot make it. The
        server names the part from the route it serves, never from the browser's request. The provider, its key and its address are
        the tenant's choice, so vendor support is refused that part."""
        if parse_config_part(payload) == CONFIG_KEY:
            request.env['liwan.access.service']._liwan_require_decider()
        require_tenant_manager()
        request.env['liwan.entitlement.service']._liwan_require_external_comms()
        return {'ok': True}

    @http.route('/api/v1/ai/company-memory/authorize', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(AI_SERVICE_FEATURE, operation='read')
    @requires_capability(AI_SETTINGS_MANAGE)
    def authorize_company_memory_read(self, **_):
        """Names the company whose notes the caller may read: the current one, where they manage AI settings. The Nuxt
        server asks before it lists company notes in the AI service, which a read-only tenant still does."""
        return {'company_id': require_company_manager().id}

    @http.route('/api/v1/ai/company-memory/authorize', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(AI_SERVICE_FEATURE, operation='write')
    @requires_capability(AI_SETTINGS_MANAGE)
    def authorize_company_memory(self, **_):
        """Names the company whose notes the caller may change: the current one, where they manage AI settings. The Nuxt
        server asks before it approves or deletes company notes in the AI service, and uses only this answer. What the
        assistant remembers about the company is the company's decision, so vendor support is refused."""
        request.env['liwan.access.service']._liwan_require_decider()
        return {'company_id': require_company_manager().id}

    @http.route('/api/v1/ai/monitoring', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(AI_SERVICE_FEATURE, operation='read')
    @requires_capability(AI_SETTINGS_MANAGE)
    def read_monitoring(self, **_):
        return dump_monitoring(request.env)
