# Part of Odoo. See LICENSE file for full copyright and licensing details.
from markupsafe import Markup
from psycopg2 import IntegrityError
from psycopg2.errors import UniqueViolation

from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_capability,
    requires_registered_feature,
)
from odoo.addons.liwan_notify.models.access_service import MAIL_TEMPLATES_MANAGE
from odoo.addons.liwan_notify.models.mail_domain import LiwanMailRefused
from odoo.addons.liwan_notify.models.mail_send import deliverable_email
from odoo.addons.liwan_notify.models.message_template import (
    TEXT_FIELDS,
    VALUE_FIELDS,
    MessageTemplateInputError,
    MessageTemplateUnavailableError,
    render_text,
    sanitize_subject,
    sms_metrics,
    text_to_safe_html,
)

ROUTE = '/api/v1/settings/message-templates'
TEST_KIND = 'mail.template.test'
PATCH_FIELDS = frozenset({'revision', *VALUE_FIELDS})
RESET_FIELDS = frozenset({'revision'})
TEST_FIELDS = frozenset({'channel', 'lang', 'to', 'sender_id', 'draft'})
TEST_CHANNELS = ('email', 'sms')
LANGS = ('ar', 'en')
TO_MAX = 32
CONFLICT_MESSAGE = 'Message template changed; reload before saving'


def _check_allowed_fields(payload, allowed):
    unknown = sorted(set(payload) - allowed)
    if unknown:
        raise ApiError(422, 'invalid', f'field {unknown[0]!r} is not accepted', field=unknown[0])


def _parse_revision(payload):
    if 'revision' not in payload:
        raise ApiError(422, 'invalid', "field 'revision' is required", field='revision')
    revision = payload['revision']
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise ApiError(422, 'invalid', 'revision must be a non-negative integer', field='revision')
    return revision


def _resolve_template(template_key, *, write=False):
    registry = request.env['liwan.message.template.registry']
    descriptor = registry._liwan_template_map().get(template_key)
    entitlements = request.env['liwan.entitlement.service']
    if not descriptor or not entitlements._liwan_feature_read(descriptor['feature_key']):
        raise ApiError(404, 'not_found', 'message template not found')
    if write:
        entitlements.require(descriptor['feature_key'])
    return registry, descriptor


def _build_bilingual_email(effective, sample_ar, sample_en):
    subject_ar = sanitize_subject(render_text(effective['subject_ar'], sample_ar))
    subject_en = sanitize_subject(render_text(effective['subject_en'], sample_en))
    subject = f'{subject_ar} / {subject_en}' if (subject_ar and subject_en) else (subject_ar or subject_en)
    body_ar_html = text_to_safe_html(render_text(effective['body_ar'], sample_ar))
    body_en_html = text_to_safe_html(render_text(effective['body_en'], sample_en))
    parts = []
    if body_ar_html:
        parts.append(Markup('<div dir="rtl">{}</div>').format(body_ar_html))
    if body_en_html:
        parts.append(Markup('<div dir="ltr">{}</div>').format(body_en_html))
    return subject, Markup('<hr/>').join(parts)


class MessageTemplateController(http.Controller):
    """Per-company message template customization and test delivery."""

    @http.route(ROUTE, type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_registered_feature(
        'liwan.notify.registry', '_liwan_notify_feature_keys',
        keys=('registry:liwan.notify.registry',), operation='read', match='any',
        open_method='_liwan_notify_has_platform_kind',
    )
    @requires_capability(MAIL_TEMPLATES_MANAGE)
    def list_templates(self, **_):
        args = request.httprequest.args
        unknown = next((key for key in args if key != 'app'), None)
        if unknown:
            raise ApiError(422, 'invalid', f'unsupported query parameter {unknown!r}', field=unknown)
        app_filter = args.get('app')
        if app_filter is not None:
            app_filter = app_filter.strip()
            if not app_filter:
                raise ApiError(422, 'invalid', 'app must be a non-empty string', field='app')
        registry = request.env['liwan.message.template.registry']
        entitlements = request.env['liwan.entitlement.service']
        visible = [
            (key, desc)
            for key, desc in registry._liwan_template_map().items()
            if entitlements._liwan_feature_read(desc['feature_key'])
            and (app_filter is None or desc['app'] == app_filter)
        ]
        rows = request.env['liwan.message.template'].search([('company_id', '=', request.env.company.id)])
        by_key = {row.template_key: row for row in rows}
        items = [registry._liwan_dump(desc, by_key.get(key)) for key, desc in visible]
        return {'items': items, 'total': len(items)}

    @http.route(f'{ROUTE}/<string:template_key>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_registered_feature(
        'liwan.notify.registry', '_liwan_notify_feature_keys',
        keys=('registry:liwan.notify.registry',), operation='read', match='any',
        open_method='_liwan_notify_has_platform_kind',
    )
    @requires_capability(MAIL_TEMPLATES_MANAGE)
    def get_template(self, template_key, **_):
        registry, descriptor = _resolve_template(template_key, write=False)
        row = registry._liwan_find_row(template_key)
        return registry._liwan_dump(descriptor, row)

    @http.route(f'{ROUTE}/<string:template_key>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_registered_feature(
        'liwan.notify.registry', '_liwan_notify_feature_keys',
        keys=('registry:liwan.notify.registry',), operation='write', match='any',
        open_method='_liwan_notify_has_platform_kind',
    )
    @requires_capability(MAIL_TEMPLATES_MANAGE)
    def update_template(self, template_key, **payload):
        registry, descriptor = _resolve_template(template_key, write=True)
        _check_allowed_fields(payload, PATCH_FIELDS)
        revision = _parse_revision(payload)
        row = registry._liwan_find_row(template_key)
        current_rev = row.revision if row else 0
        if revision != current_rev:
            raise ApiError(409, 'conflict', CONFLICT_MESSAGE)
        changes = {key: value for key, value in payload.items() if key != 'revision'}
        base = registry._liwan_effective_values(descriptor, row)
        try:
            cleaned = registry._liwan_validate_values(descriptor, changes, partial=True, base=base)
        except MessageTemplateInputError as error:
            raise ApiError(422, 'invalid', str(error), field=error.field) from None
        effective = registry._liwan_effective_values(descriptor, row, override=cleaned)
        vals = {
            'subject_ar': effective['subject_ar'],
            'subject_en': effective['subject_en'],
            'body_ar': effective['body_ar'],
            'body_en': effective['body_en'],
            'sms_ar': effective['sms_ar'],
            'sms_en': effective['sms_en'],
            'whatsapp_template_sid': effective['whatsapp_template_sid'] or False,
            'revision': current_rev + 1,
        }
        if row:
            row.write(vals)
        else:
            try:
                with request.env.cr.savepoint():
                    row = request.env['liwan.message.template'].create({
                        'company_id': request.env.company.id,
                        'template_key': template_key,
                        **vals,
                    })
            except IntegrityError as error:
                constraint = getattr(getattr(error, 'diag', None), 'constraint_name', '') or ''
                if isinstance(error, UniqueViolation) or 'company_key_unique' in constraint:
                    raise ApiError(409, 'conflict', CONFLICT_MESSAGE) from None
                raise
        return registry._liwan_dump(descriptor, row)

    @http.route(f'{ROUTE}/<string:template_key>/reset', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_registered_feature(
        'liwan.notify.registry', '_liwan_notify_feature_keys',
        keys=('registry:liwan.notify.registry',), operation='write', match='any',
        open_method='_liwan_notify_has_platform_kind',
    )
    @requires_capability(MAIL_TEMPLATES_MANAGE)
    def reset_template(self, template_key, **payload):
        registry, descriptor = _resolve_template(template_key, write=True)
        _check_allowed_fields(payload, RESET_FIELDS)
        revision = _parse_revision(payload)
        row = registry._liwan_find_row(template_key)
        current_rev = row.revision if row else 0
        if revision != current_rev:
            raise ApiError(409, 'conflict', CONFLICT_MESSAGE)
        if row:
            row.unlink()
        return registry._liwan_dump(descriptor, None)

    @http.route(f'{ROUTE}/<string:template_key>/test', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_registered_feature(
        'liwan.notify.registry', '_liwan_notify_feature_keys',
        keys=('registry:liwan.notify.registry',), operation='write', match='any',
        open_method='_liwan_notify_has_platform_kind',
    )
    @requires_capability(MAIL_TEMPLATES_MANAGE)
    def test_template(self, template_key, **payload):
        registry, descriptor = _resolve_template(template_key, write=True)
        request.env['liwan.entitlement.service']._liwan_require_external_comms()
        _check_allowed_fields(payload, TEST_FIELDS)
        channel = payload.get('channel')
        if channel not in TEST_CHANNELS:
            raise ApiError(422, 'invalid', "channel must be 'email' or 'sms'", field='channel')
        if channel not in descriptor['channels']:
            raise ApiError(422, 'invalid', f'template does not support channel {channel!r}', field='channel')
        lang = payload.get('lang', 'ar')
        if lang not in LANGS:
            raise ApiError(422, 'invalid', "lang must be 'ar' or 'en'", field='lang')
        row = registry._liwan_find_row(template_key)
        base = registry._liwan_effective_values(descriptor, row)
        draft = payload.get('draft')
        if draft is not None:
            if not isinstance(draft, dict):
                raise ApiError(422, 'invalid', 'draft must be an object', field='draft')
            try:
                cleaned = registry._liwan_validate_values(
                    descriptor, draft, partial=True, base=base, allowed_fields=TEXT_FIELDS,
                )
            except MessageTemplateInputError as error:
                raise ApiError(422, 'invalid', str(error), field=error.field) from None
            effective = registry._liwan_effective_values(descriptor, row, override=cleaned)
        else:
            effective = base
        sample_ar = {var['key']: var['sample_ar'] for var in descriptor['variables']}
        sample_en = {var['key']: var['sample_en'] for var in descriptor['variables']}
        if channel == 'email':
            return self._send_email_test(payload, effective, sample_ar, sample_en)
        return self._send_sms_test(registry, payload, effective, lang, sample_ar, sample_en)

    def _send_email_test(self, payload, effective, sample_ar, sample_en):
        if payload.get('to') is not None:
            raise ApiError(422, 'invalid', 'test emails are always sent to your own account address', field='to')
        if payload.get('sender_id') is not None:
            raise ApiError(422, 'invalid', 'sender_id is only accepted for sms tests', field='sender_id')
        user = request.env.user
        if not user.email or not deliverable_email(user.email):
            raise ApiError(422, 'invalid', 'your account has no email address', field='email')
        subject, body = _build_bilingual_email(effective, sample_ar, sample_en)
        send = request.env['liwan.mail.send']
        try:
            mail = send._liwan_send('res.users', user.id, TEST_KIND, [user.email], subject, body)
        except LiwanMailRefused as refusal:
            raise ApiError(422, refusal.code, str(refusal), details={'reason': refusal.reason}) from None
        if not mail:
            raise ApiError(422, 'no_sender', 'No sender address is configured.')
        return {'channel': 'email', 'mail_id': mail.id, 'state': send._liwan_outbox().browse(mail.id).state}

    def _send_sms_test(self, registry, payload, effective, lang, sample_ar, sample_en):
        to = payload.get('to')
        if not isinstance(to, str) or not 1 <= len(to.strip()) <= TO_MAX:
            raise ApiError(422, 'invalid', f'to must be a phone number of at most {TO_MAX} characters', field='to')
        sender_id = payload.get('sender_id')
        if sender_id is not None and (isinstance(sender_id, bool) or not isinstance(sender_id, int) or sender_id <= 0):
            raise ApiError(422, 'invalid', 'sender_id must be a positive integer', field='sender_id')
        if lang == 'ar':
            if effective['sms_ar'].strip():
                body = render_text(effective['sms_ar'], sample_ar)
            elif effective['sms_en'].strip():
                body = render_text(effective['sms_en'], sample_en)
            else:
                raise ApiError(422, 'invalid', 'SMS template text is empty', field='sms_ar')
        elif effective['sms_en'].strip():
            body = render_text(effective['sms_en'], sample_en)
        elif effective['sms_ar'].strip():
            body = render_text(effective['sms_ar'], sample_ar)
        else:
            raise ApiError(422, 'invalid', 'SMS template text is empty', field='sms_en')
        try:
            result = registry._liwan_send_test_sms(to.strip(), body, sender_id=sender_id)
        except MessageTemplateUnavailableError as error:
            raise ApiError(422, 'sms_unavailable', str(error)) from None
        return {
            'channel': 'sms',
            'message_id': result['id'],
            'state': result['state'],
            'segments': sms_metrics(body)['segments'],
        }
