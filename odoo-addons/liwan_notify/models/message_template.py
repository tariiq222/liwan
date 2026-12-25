# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Per-company message templates, pure rendering/SMS-metrics helpers and the application registry.

``liwan_notify`` knows no application (R3/R4). Each application registers its customer-facing email/SMS
templates by overriding ``liwan.message.template.registry._liwan_message_templates()`` through ``super()``.
Customizations are stored one row per ``(company_id, template_key)``; an absent row leaves the owning
application's built-in renderer untouched.
"""
import re

from markupsafe import Markup, escape

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from odoo.addons.liwan_api.serializers.common import iso

TEMPLATE_KEY_RE = re.compile(r'^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$')
IDENTIFIER_RE = re.compile(r'^[a-z][a-z0-9_]*$')
PLACEHOLDER_RE = re.compile(r'\{\{\s*([a-z][a-z0-9_]*)\s*\}\}')
RAW_BRACE_RE = re.compile(r'\{\{([^}]*)\}\}')
BLANK_LINE_RE = re.compile(r'\r?\n\s*\r?\n')
LINE_BREAK_RE = re.compile(r'[\r\n\v\f\x85\u2028\u2029]+')
CONTENT_SID_RE = re.compile(r'^HX[0-9a-fA-F]{32}$')

ALLOWED_CHANNELS = ('email', 'sms', 'whatsapp')
ALLOWED_CHANNEL_SET = frozenset(ALLOWED_CHANNELS)
SUBJECT_MAX = 200
BODY_MAX = 4000
SMS_MAX = 1000
SUBJECT_FIELDS = ('subject_ar', 'subject_en')
TEXT_FIELDS = ('subject_ar', 'subject_en', 'body_ar', 'body_en', 'sms_ar', 'sms_en')
VALUE_FIELDS = (*TEXT_FIELDS, 'whatsapp_template_sid')
VALUE_FIELD_SET = frozenset(VALUE_FIELDS)
TEXT_LIMITS = {
    'subject_ar': SUBJECT_MAX,
    'subject_en': SUBJECT_MAX,
    'body_ar': BODY_MAX,
    'body_en': BODY_MAX,
    'sms_ar': SMS_MAX,
    'sms_en': SMS_MAX,
}
REQUIRED_DESCRIPTOR_TEXT = ('owner', 'app', 'title_ar', 'title_en', 'description_ar', 'description_en')
REQUIRED_VARIABLE_TEXT = ('key', 'label_ar', 'label_en', 'sample_ar', 'sample_en')
DEFAULT_TEXT_FIELDS = tuple(f'default_{name}' for name in TEXT_FIELDS)
DEFAULT_WHATSAPP_FIELD = 'default_whatsapp_template_sid'

# The GSM-7 basic character set and its extension table (each extension character takes two septets),
# matching ``liwan_integrations_sa/models/message.py``.
GSM7_BASIC = (
    '@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !"#¤%&\'()*+,-./0123456789:;<=>?'
    '¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà'
)
GSM7_EXTENSION = '^{}\\[~]|€\f'
_GSM7_BASIC_SET = frozenset(GSM7_BASIC)
_GSM7_EXTENSION_SET = frozenset(GSM7_EXTENSION)


class MessageTemplateInputError(ValidationError):
    """A refused template field value; ``field`` names the input."""

    def __init__(self, message, field=None):
        super().__init__(message)
        self.field = field


class MessageTemplateUnavailableError(UserError):
    """A delivery channel (such as SMS) is not available on this installation."""


def _is_nonempty_str(value):
    return isinstance(value, str) and bool(value.strip())


def sms_metrics(text):
    """Return ``{encoding, chars, segments, per_segment}`` for an SMS body."""
    if not text:
        return {'encoding': 'gsm7', 'chars': 0, 'segments': 0, 'per_segment': 160}
    if all(char in _GSM7_BASIC_SET or char in _GSM7_EXTENSION_SET for char in text):
        chars = sum(2 if char in _GSM7_EXTENSION_SET else 1 for char in text)
        if chars <= 160:
            return {'encoding': 'gsm7', 'chars': chars, 'segments': 1, 'per_segment': 160}
        return {'encoding': 'gsm7', 'chars': chars, 'segments': -(-chars // 153), 'per_segment': 153}
    chars = len(text.encode('utf-16-le')) // 2
    if chars <= 70:
        return {'encoding': 'ucs2', 'chars': chars, 'segments': 1, 'per_segment': 70}
    return {'encoding': 'ucs2', 'chars': chars, 'segments': -(-chars // 67), 'per_segment': 67}


def render_text(template_str, values):
    """Substitute ``{{name}}`` placeholders in one pass with plain-text values (no double interpolation)."""
    if not template_str:
        return ''
    mapping = values or {}

    def replace(match):
        value = mapping.get(match.group(1))
        return '' if value is None else str(value)

    return PLACEHOLDER_RE.sub(replace, template_str)


def sanitize_subject(text):
    """Collapse any RFC2822/Unicode line-break sequence in a rendered email subject to a single space."""
    return LINE_BREAK_RE.sub(' ', text or '').strip()


def text_to_safe_html(text):
    """Convert plain text to safe HTML paragraphs with ``<br/>`` line breaks; zero raw HTML passes through."""
    if not text:
        return Markup('')
    paragraphs = []
    for block in BLANK_LINE_RE.split(text):
        if not block.strip():
            continue
        lines = block.strip('\r\n').splitlines()
        escaped = Markup('<br/>').join(escape(line) for line in lines)
        paragraphs.append(Markup('<p>{}</p>').format(escaped))
    return Markup('').join(paragraphs)


def _descriptor_defaults(descriptor):
    return {
        'subject_ar': descriptor['default_subject_ar'],
        'subject_en': descriptor['default_subject_en'],
        'body_ar': descriptor['default_body_ar'],
        'body_en': descriptor['default_body_en'],
        'sms_ar': descriptor['default_sms_ar'],
        'sms_en': descriptor['default_sms_en'],
        'whatsapp_template_sid': descriptor.get(DEFAULT_WHATSAPP_FIELD) or None,
    }


def _check_placeholders(text, allowed_vars, field_name):
    for match in RAW_BRACE_RE.finditer(text):
        raw_inner = match.group(1)
        token = raw_inner.strip()
        if '\r' in raw_inner or '\n' in raw_inner or not IDENTIFIER_RE.fullmatch(token):
            raise MessageTemplateInputError(f'malformed placeholder {{{{{raw_inner}}}}}', field=field_name)
        if token not in allowed_vars:
            raise MessageTemplateInputError(f'unknown placeholder {{{{{token}}}}}', field=field_name)
    remainder = RAW_BRACE_RE.sub('', text)
    if '{{' in remainder or '}}' in remainder:
        msg = 'unclosed or malformed placeholder braces'
        raise MessageTemplateInputError(msg, field=field_name)


class LiwanMessageTemplate(models.Model):
    """Per-company customization of a registered customer-facing message template.

    Every internal user holds read-only ACL scoped by the company rule so business flows can read
    templates without ``sudo()``; only holders of ``mail.templates.manage`` (and ``base.group_system``)
    may create, update or reset customizations.
    """
    _name = 'liwan.message.template'
    _description = 'LiwanOS message template customization'
    _liwan_scope = 'company'
    _order = 'template_key, id'

    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company, index=True, ondelete='cascade',
    )
    template_key = fields.Char(required=True, index=True)
    subject_ar = fields.Char()
    subject_en = fields.Char()
    body_ar = fields.Text()
    body_en = fields.Text()
    sms_ar = fields.Text()
    sms_en = fields.Text()
    whatsapp_template_sid = fields.Char()
    revision = fields.Integer(required=True, default=0)

    _company_key_unique = models.Constraint(
        'UNIQUE(company_id, template_key)',
        'one message template customization per company and key',
    )


class LiwanMessageTemplateRegistry(models.AbstractModel):
    """Customer-facing message templates, composed through ``super()`` like ``liwan.notify.registry``.

    Each application extends ``_liwan_message_templates()`` with pure descriptors. The registry validates
    every registration, merges per-company customizations over defaults, renders plain text / safe HTML /
    SMS bodies, and delegates SMS test sending to the optional ``liwan_integrations_notify`` bridge.
    """
    _name = 'liwan.message.template.registry'
    _description = 'LiwanOS message template registry'
    _liwan_scope = 'global'

    @api.model
    def _liwan_message_templates(self):
        """Pure template descriptors composed through ``super()``; never a process-global set."""
        return ()

    @api.model
    def _liwan_template_map(self):
        features = self.env['liwan.feature.registry']._liwan_feature_map()
        templates = {}
        for item in self._liwan_message_templates():
            if not isinstance(item, dict):
                raise ValidationError(self.env._('liwan_notify: message template descriptor must be a dict'))
            key = item.get('key')
            if not isinstance(key, str) or not TEMPLATE_KEY_RE.fullmatch(key):
                raise ValidationError(self.env._('liwan_notify: invalid message template key %(key)s', key=key))
            if key in templates:
                raise ValidationError(self.env._('liwan_notify: duplicate message template key %(key)s', key=key))
            for name in REQUIRED_DESCRIPTOR_TEXT:
                if not _is_nonempty_str(item.get(name)):
                    raise ValidationError(self.env._(
                        'liwan_notify: message template %(key)s is missing %(name)s', key=key, name=name,
                    ))
            feature_key = item.get('feature_key')
            if not isinstance(feature_key, str) or feature_key not in features:
                raise ValidationError(self.env._(
                    'liwan_notify: message template %(key)s names an unregistered feature', key=key,
                ))
            channels = self._liwan_check_channels(key, item)
            auto_channels = self._liwan_check_auto_channels(key, item, channels)
            variables = self._liwan_check_variables(key, item)
            defaults = self._liwan_check_defaults(key, item, channels, variables)
            templates[key] = {
                **item,
                'channels': channels,
                'auto_channels': auto_channels,
                'variables': variables,
                **defaults,
            }
        return templates

    @api.model
    def _liwan_check_channels(self, key, item):
        channels = item.get('channels')
        if (
            not isinstance(channels, tuple)
            or not channels
            or not all(isinstance(ch, str) and ch in ALLOWED_CHANNEL_SET for ch in channels)
            or len(set(channels)) != len(channels)
        ):
            raise ValidationError(self.env._('liwan_notify: message template %(key)s has invalid channels', key=key))
        return channels

    @api.model
    def _liwan_check_auto_channels(self, key, item, channels):
        auto_channels = item.get('auto_channels', ())
        if (
            not isinstance(auto_channels, tuple)
            or not all(isinstance(ch, str) and ch in channels for ch in auto_channels)
            or len(set(auto_channels)) != len(auto_channels)
        ):
            raise ValidationError(self.env._('liwan_notify: message template %(key)s has invalid auto_channels', key=key))
        return auto_channels

    @api.model
    def _liwan_check_variables(self, key, item):
        variables = item.get('variables')
        if not isinstance(variables, tuple):
            raise ValidationError(self.env._('liwan_notify: message template %(key)s needs a tuple of variables', key=key))
        seen = set()
        normalized = []
        for var in variables:
            if not isinstance(var, dict):
                raise ValidationError(self.env._('liwan_notify: message template %(key)s has invalid variable', key=key))
            for name in REQUIRED_VARIABLE_TEXT:
                if not _is_nonempty_str(var.get(name)):
                    raise ValidationError(self.env._(
                        'liwan_notify: message template %(key)s variable is missing %(name)s', key=key, name=name,
                    ))
            var_key = var['key']
            if not IDENTIFIER_RE.fullmatch(var_key) or var_key in seen:
                raise ValidationError(self.env._(
                    'liwan_notify: message template %(key)s has invalid or duplicate variable %(var)s',
                    key=key, var=var_key,
                ))
            for sample_field in ('sample_ar', 'sample_en'):
                if LINE_BREAK_RE.search(var[sample_field]):
                    raise ValidationError(self.env._(
                        'liwan_notify: message template %(key)s variable %(var)s %(field)s cannot contain line breaks',
                        key=key, var=var_key, field=sample_field,
                    ))
            seen.add(var_key)
            normalized.append({name: var[name] for name in REQUIRED_VARIABLE_TEXT})
        return tuple(normalized)

    @api.model
    def _liwan_check_defaults(self, key, item, channels, variables):
        allowed_vars = {var['key'] for var in variables}
        defaults = {}
        for name in TEXT_FIELDS:
            default_key = f'default_{name}'
            value = item.get(default_key, '')
            if not isinstance(value, str):
                raise ValidationError(self.env._(
                    'liwan_notify: message template %(key)s %(field)s must be a string', key=key, field=default_key,
                ))
            if len(value) > TEXT_LIMITS[name]:
                raise ValidationError(self.env._(
                    'liwan_notify: message template %(key)s %(field)s exceeds maximum length', key=key, field=default_key,
                ))
            if name in SUBJECT_FIELDS and LINE_BREAK_RE.search(value):
                raise ValidationError(self.env._(
                    'liwan_notify: message template %(key)s %(field)s cannot contain line breaks',
                    key=key, field=default_key,
                ))
            _check_placeholders(value, allowed_vars, default_key)
            defaults[default_key] = value
        sid = item.get(DEFAULT_WHATSAPP_FIELD)
        if sid is None or (isinstance(sid, str) and not sid):
            defaults[DEFAULT_WHATSAPP_FIELD] = None
        elif isinstance(sid, str) and CONTENT_SID_RE.fullmatch(sid):
            defaults[DEFAULT_WHATSAPP_FIELD] = sid
        else:
            raise ValidationError(self.env._(
                'liwan_notify: message template %(key)s has invalid default_whatsapp_template_sid', key=key,
            ))
        if 'email' in channels:
            if not (defaults['default_subject_ar'].strip() or defaults['default_subject_en'].strip()):
                raise ValidationError(self.env._(
                    'liwan_notify: message template %(key)s needs a default email subject', key=key,
                ))
            if not (defaults['default_body_ar'].strip() or defaults['default_body_en'].strip()):
                raise ValidationError(self.env._(
                    'liwan_notify: message template %(key)s needs a default email body', key=key,
                ))
        if 'sms' in channels and not (defaults['default_sms_ar'].strip() or defaults['default_sms_en'].strip()):
            raise ValidationError(self.env._(
                'liwan_notify: message template %(key)s needs a default SMS body', key=key,
            ))
        return defaults

    @api.model
    def _liwan_find_row(self, key, company=None):
        target = company or self.env.company
        model = self.env['liwan.message.template']
        if company and company != self.env.company and (self.env.su or target in self.env.companies):
            model = model.with_company(target)
        return model.search([('company_id', '=', target.id), ('template_key', '=', key)], limit=1)

    @api.model
    def _liwan_effective_values(self, descriptor, row=None, override=None):
        if row:
            values = {
                'subject_ar': row.subject_ar or '',
                'subject_en': row.subject_en or '',
                'body_ar': row.body_ar or '',
                'body_en': row.body_en or '',
                'sms_ar': row.sms_ar or '',
                'sms_en': row.sms_en or '',
                'whatsapp_template_sid': row.whatsapp_template_sid or None,
            }
        else:
            values = _descriptor_defaults(descriptor)
        if override:
            for name in VALUE_FIELDS:
                if name in override:
                    values[name] = (override[name] or None) if name == 'whatsapp_template_sid' else override[name]
        return values

    @api.model
    def _liwan_validate_values(self, descriptor, payload, *, partial=True, base=None, allowed_fields=None):
        """Validate template field values and return a cleaned dict; raises ``MessageTemplateInputError``."""
        if not isinstance(payload, dict):
            msg = 'template values must be an object'
            raise MessageTemplateInputError(msg)
        allowed = VALUE_FIELD_SET if allowed_fields is None else frozenset(allowed_fields)
        unknown = sorted(set(payload) - allowed)
        if unknown:
            raise MessageTemplateInputError(f'field {unknown[0]!r} is not accepted', field=unknown[0])
        if not partial:
            missing = [name for name in TEXT_FIELDS if name not in payload]
            if missing:
                raise MessageTemplateInputError(f'field {missing[0]!r} is required', field=missing[0])
        allowed_vars = {var['key'] for var in descriptor['variables']}
        cleaned = {}
        for name, value in payload.items():
            if name == 'whatsapp_template_sid':
                if value is None or (isinstance(value, str) and not value):
                    cleaned[name] = None
                elif isinstance(value, str) and CONTENT_SID_RE.fullmatch(value):
                    cleaned[name] = value
                else:
                    msg = 'whatsapp_template_sid must match HX followed by 32 hex characters'
                    raise MessageTemplateInputError(msg, field=name)
                continue
            if not isinstance(value, str):
                raise MessageTemplateInputError(f'{name} must be a string', field=name)
            limit = TEXT_LIMITS[name]
            if len(value) > limit:
                raise MessageTemplateInputError(f'{name} must be at most {limit} characters', field=name)
            if name in SUBJECT_FIELDS and LINE_BREAK_RE.search(value):
                raise MessageTemplateInputError(f'{name} cannot contain line breaks', field=name)
            _check_placeholders(value, allowed_vars, name)
            cleaned[name] = value
        if base is not None:
            merged = {**base, **cleaned}
        elif partial:
            merged = {**_descriptor_defaults(descriptor), **cleaned}
        else:
            merged = {**{name: '' for name in TEXT_FIELDS}, 'whatsapp_template_sid': None, **cleaned}
        if 'email' in descriptor['channels']:
            if not (merged['subject_ar'].strip() or merged['subject_en'].strip()):
                msg = 'at least one email subject (Arabic or English) is required'
                raise MessageTemplateInputError(msg, field='subject_ar')
            if not (merged['body_ar'].strip() or merged['body_en'].strip()):
                msg = 'at least one email body (Arabic or English) is required'
                raise MessageTemplateInputError(msg, field='body_ar')
        return cleaned

    @api.model
    def _liwan_render_email(self, key, values, company=None):
        """Render a customized email template, or return ``None`` when the company uses defaults."""
        descriptor = self._liwan_template_map().get(key)
        if not descriptor:
            raise ValidationError(self.env._('liwan_notify: unknown message template %(key)s', key=key))
        row = self._liwan_find_row(key, company)
        if not row:
            return None
        effective = self._liwan_effective_values(descriptor, row)
        subject_ar = sanitize_subject(render_text(effective['subject_ar'], values))
        subject_en = sanitize_subject(render_text(effective['subject_en'], values))
        subject = f'{subject_ar} / {subject_en}' if (subject_ar and subject_en) else (subject_ar or subject_en)
        body_ar_text = render_text(effective['body_ar'], values)
        body_en_text = render_text(effective['body_en'], values)
        return {
            'subject': subject,
            'subject_ar': subject_ar,
            'subject_en': subject_en,
            'body_ar_text': body_ar_text,
            'body_en_text': body_en_text,
            'body_ar_html': text_to_safe_html(body_ar_text),
            'body_en_html': text_to_safe_html(body_en_text),
        }

    @api.model
    def _liwan_render_sms(self, key, values, lang='ar', company=None):
        """Render an SMS template (custom row or default) for ``lang`` ('ar'|'en') with segment metrics."""
        descriptor = self._liwan_template_map().get(key)
        if not descriptor:
            raise ValidationError(self.env._('liwan_notify: unknown message template %(key)s', key=key))
        if lang not in ('ar', 'en'):
            raise ValidationError(self.env._('liwan_notify: unsupported language %(lang)s', lang=lang))
        row = self._liwan_find_row(key, company)
        effective = self._liwan_effective_values(descriptor, row)
        primary = effective['sms_ar'] if lang == 'ar' else effective['sms_en']
        fallback = effective['sms_en'] if lang == 'ar' else effective['sms_ar']
        source = primary if primary.strip() else fallback
        rendered = render_text(source, values)
        return {'body': rendered, **sms_metrics(rendered)}

    @api.model
    def _liwan_dump(self, descriptor, row=None):
        effective = self._liwan_effective_values(descriptor, row)
        sample_ar = {var['key']: var['sample_ar'] for var in descriptor['variables']}
        sample_en = {var['key']: var['sample_en'] for var in descriptor['variables']}
        preview = {
            'subject_ar': sanitize_subject(render_text(effective['subject_ar'], sample_ar)),
            'subject_en': sanitize_subject(render_text(effective['subject_en'], sample_en)),
            'body_ar': render_text(effective['body_ar'], sample_ar),
            'body_en': render_text(effective['body_en'], sample_en),
            'sms_ar': render_text(effective['sms_ar'], sample_ar),
            'sms_en': render_text(effective['sms_en'], sample_en),
        }
        return {
            'key': descriptor['key'],
            'app': descriptor['app'],
            'owner': descriptor['owner'],
            'channels': list(descriptor['channels']),
            'auto_channels': list(descriptor['auto_channels']),
            'title_ar': descriptor['title_ar'],
            'title_en': descriptor['title_en'],
            'description_ar': descriptor['description_ar'],
            'description_en': descriptor['description_en'],
            'is_customized': bool(row),
            'revision': row.revision if row else 0,
            'updated_at': iso(row.write_date) if row else None,
            'variables': [dict(var) for var in descriptor['variables']],
            'values': effective,
            'defaults': _descriptor_defaults(descriptor),
            'preview': preview,
            'sms_metrics': {
                'ar': sms_metrics(preview['sms_ar']),
                'en': sms_metrics(preview['sms_en']),
            },
        }

    @api.model
    def _liwan_send_test_sms(self, to, body, sender_id=None):
        """Send a test SMS; overridden by the ``liwan_integrations_notify`` bridge when installed."""
        raise MessageTemplateUnavailableError(self.env._('SMS sending is not available on this installation'))
