# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_ai.models import consent_text
from odoo.addons.liwan_ai.models.ai_settings import (
    EXTERNAL_SEND_MODES,
    MAX_INPUT_TOKENS_PER_RUN,
    MAX_MESSAGES_PER_USER,
    MAX_SPEND_CEILING,
    PROVIDER_MODES,
)
from odoo.addons.liwan_ai.models.tool_registry import ASSIST_KINDS
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_api.serializers.common import iso

SETTING_KEYS = frozenset({'provider_mode', 'messages_per_user_monthly', 'input_tokens_per_run', 'monthly_spend_ceiling', 'external_send', 'knowledge_enabled'})
CONSENT_KEYS = frozenset({'text_version', 'text_hash'})
# The parts of the configuration the AI service keeps: the tenant's own provider key (with its provider, model and address), and
# how long conversations are kept.
CONFIG_KEY = 'key'
CONFIG_PARTS = (CONFIG_KEY, 'retention')


def _person(user):
    return {'id': user.id, 'name': user.name}


def dump_consent(consent):
    if not consent:
        return None
    return {'user': _person(consent.user_id), 'signed_at': iso(consent.signed_at), 'text_version': consent.text_version}


def dump_settings(env):
    """The settings page's whole state: provider mode, consent, and this month's usage against the limits."""
    settings = env['liwan.ai.settings']._liwan_current()
    entitlement = env['liwan.entitlement.service']
    audit = env['liwan.ai.audit']
    return {
        'provider_mode': settings.provider_mode,
        'messages_per_user_monthly': settings.messages_per_user_monthly,
        'input_tokens_per_run': settings.input_tokens_per_run,
        'monthly_spend_ceiling': settings.monthly_spend_ceiling,
        'external_send': settings.external_send,
        'knowledge_enabled': settings.knowledge_enabled,
        'revision': settings.revision,
        'consent': {
            'required_version': consent_text.CONSENT_VERSION,
            'text_ar': consent_text.CONSENT_TEXT_AR,
            'text_en': consent_text.CONSENT_TEXT_EN,
            'text_hash': consent_text.CONSENT_TEXT_HASH,
            'signed': dump_consent(env['liwan.ai.consent']._liwan_valid()),
        },
        'usage': {
            'month': audit._liwan_ai_month_label(),
            'messages_used': audit._liwan_ai_count_messages(),
            'messages_limit': entitlement._liwan_limit_value('ai.messages.monthly'),
            'assist_used': audit._liwan_ai_count_messages(kinds=ASSIST_KINDS),
            'assist_limit': entitlement._liwan_limit_value('ai.assist.monthly'),
            'output_tokens_per_run': entitlement._liwan_limit_value('ai.output_tokens.per_run'),
        },
    }


def _require_exact_keys(payload, keys):
    unknown = sorted(set(payload) - keys)
    if unknown:
        raise ApiError(422, 'unknown_field', f'field {unknown[0]!r} is not accepted', field=unknown[0])
    missing = sorted(keys - set(payload))
    if missing:
        raise ApiError(422, 'invalid', f'{missing[0]} is required', field=missing[0])


def parse_settings_patch(payload):
    """``(values, revision)`` of a settings write: any of the settings plus the revision read, or a 422 naming the bad field."""
    unknown = sorted(set(payload) - SETTING_KEYS - {'revision'})
    if unknown:
        raise ApiError(422, 'unknown_field', f'field {unknown[0]!r} is not accepted', field=unknown[0])
    revision = payload.get('revision')
    if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
        raise ApiError(422, 'invalid', 'revision must be a positive integer', field='revision')
    values = {key: payload[key] for key in SETTING_KEYS if key in payload}
    if not values:
        raise ApiError(422, 'invalid', 'nothing to change')
    if 'provider_mode' in values and values['provider_mode'] not in PROVIDER_MODES:
        raise ApiError(422, 'invalid', f'provider_mode must be one of {PROVIDER_MODES}', field='provider_mode')
    if 'external_send' in values and values['external_send'] not in EXTERNAL_SEND_MODES:
        raise ApiError(422, 'invalid', f'external_send must be one of {EXTERNAL_SEND_MODES}', field='external_send')
    if 'knowledge_enabled' in values and not isinstance(values['knowledge_enabled'], bool):
        raise ApiError(422, 'invalid', 'knowledge_enabled must be true or false', field='knowledge_enabled')
    if 'messages_per_user_monthly' in values:
        cap = values['messages_per_user_monthly']
        if not isinstance(cap, int) or isinstance(cap, bool) or not 0 <= cap <= MAX_MESSAGES_PER_USER:
            raise ApiError(422, 'invalid', f'messages_per_user_monthly must be 0 to {MAX_MESSAGES_PER_USER}', field='messages_per_user_monthly')
    if 'input_tokens_per_run' in values:
        cap = values['input_tokens_per_run']
        if not isinstance(cap, int) or isinstance(cap, bool) or not 0 <= cap <= MAX_INPUT_TOKENS_PER_RUN:
            raise ApiError(422, 'invalid', f'input_tokens_per_run must be 0 to {MAX_INPUT_TOKENS_PER_RUN}', field='input_tokens_per_run')
    if 'monthly_spend_ceiling' in values:
        cap = values['monthly_spend_ceiling']
        if not isinstance(cap, int) or isinstance(cap, bool) or not 0 <= cap <= MAX_SPEND_CEILING:
            raise ApiError(422, 'invalid', f'monthly_spend_ceiling must be 0 to {MAX_SPEND_CEILING}', field='monthly_spend_ceiling')
    return values, revision


def parse_config_part(payload):
    """The part of the AI service's configuration a change is about."""
    _require_exact_keys(payload, frozenset({'part'}))
    if payload['part'] not in CONFIG_PARTS:
        raise ApiError(422, 'invalid', f'part must be one of {CONFIG_PARTS}', field='part')
    return payload['part']


def parse_consent(payload):
    """Refuse a signature unless the signer's client showed the current text: same version, same hash."""
    _require_exact_keys(payload, CONSENT_KEYS)
    if payload['text_version'] != consent_text.CONSENT_VERSION:
        raise ApiError(422, 'invalid', 'this consent text version is not the current one', field='text_version')
    if payload['text_hash'] != consent_text.CONSENT_TEXT_HASH:
        raise ApiError(422, 'invalid', 'the consent text does not match the current one', field='text_hash')
