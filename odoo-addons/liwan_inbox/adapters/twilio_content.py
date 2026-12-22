# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Reusable in-session WhatsApp Content resources. Customer data is passed at send time."""
import hashlib
import json
from urllib.parse import urlsplit, urlunsplit

from odoo import _
from odoo.exceptions import ValidationError

from . import errors, twilio
from odoo.addons.liwan_integrations_sa.providers import errors as integration_errors
from odoo.addons.liwan_integrations_sa.providers.twilio.client import call
from odoo.addons.liwan_integrations_sa.providers.twilio.messaging import CONTENT_API

SEARCH_API = 'https://content.twilio.com/v2/Content'
CONTENT_NAME_PREFIX = 'liwan_session_'
MAX_CONTENT_PAGES = 5
CTA_LABELS = ('Open link', 'فتح الرابط')
FLOW_LABELS = ('Open form', 'فتح النموذج')


class ContentVariables:
    def __init__(self):
        self.defaults = {}
        self.values = {}

    def add(self, value, sample):
        key = str(len(self.defaults) + 1)
        self.defaults[key] = sample
        self.values[key] = value
        return '{{' + key + '}}'


def _quick_reply(body, _values, options, variables):
    if not 1 <= len(options) <= 3 or any(len(row['title']) > 20 or len(row['option_id']) > 200 for row in options):
        raise ValidationError(_('Twilio supports one to three reply buttons, with up to 20 characters per title.'))
    return 'twilio/quick-reply', {'body': body, 'actions': [{
        'type': 'QUICK_REPLY', 'title': variables.add(row['title'], f'Option {position}'),
        'id': variables.add(row['option_id'], f'choice_{position}'),
    } for position, row in enumerate(options, 1)]}


def _list_picker(body, values, options, variables):
    if not 1 <= len(options) <= 10 or any(
        row.get('section_title') or len(row['title']) > 24 or len(row['option_id']) > 200 or len(row.get('description') or '') > 72
        for row in options
    ):
        raise ValidationError(_('Twilio lists support up to ten rows in a single untitled section.'))
    items = []
    for position, row in enumerate(options, 1):
        item = {
            'item': variables.add(row['title'], f'Option {position}'),
            'id': variables.add(row['option_id'], f'choice_{position}'),
        }
        if row.get('description'):
            item['description'] = variables.add(row['description'], f'Detail {position}')
        else:
            item['description'] = ''
        items.append(item)
    return 'twilio/list-picker', {
        'body': body, 'button': variables.add(values['interactive_button'], 'Show options'), 'items': items,
    }


def _call_to_action(body, values, _options, variables):
    if values.get('cta_display_text') not in CTA_LABELS:
        raise ValidationError(_('Choose a standard Twilio link button label.'))
    try:
        parts = urlsplit(values['cta_url'])
        valid = parts.scheme == 'https' and parts.hostname and not (parts.username or parts.password)
    except (KeyError, ValueError):
        valid = False
    if not valid:
        raise ValidationError(_('The Twilio link button needs an HTTPS URL without credentials.'))
    root = f'{parts.scheme}://{parts.netloc}'
    # Twilio requires a static prefix and permits one variable for the remaining URL.
    suffix = urlunsplit(('', '', parts.path, parts.query, parts.fragment)).removeprefix('/')
    url = f'{root}/{variables.add(suffix, "page")}' if suffix else f'{root}/'
    return 'twilio/call-to-action', {
        'body': body, 'actions': [{'type': 'URL', 'title': values['cta_display_text'], 'url': url}],
    }


def _flow(body, values, _options, variables):
    if values.get('flow_cta') not in FLOW_LABELS:
        raise ValidationError(_('Choose a standard Twilio form button label.'))
    return 'whatsapp/flows', {
        'body': body, 'button_text': values['flow_cta'],
        'flow_id': variables.add(values['provider_flow_id'], '123456789012345'),
        'flow_token': variables.add(values.get('flow_token') or '', 'example_flow_token'),
        'flow_first_page_id': values['flow_first_page_id'],
    }


def _catalog(body, values, options, variables):
    content = {'id': values['catalog_id']}
    if body:
        content['body'] = body
    if values.get('interactive_header'):
        content['title'] = variables.add(values['interactive_header'], 'Catalog')
    if values.get('interactive_footer'):
        content['subtitle'] = variables.add(values['interactive_footer'], 'Product details')
    if values['interactive_type'] == 'catalog_message':
        content['thumbnail_item_id'] = values['thumbnail_id']
    else:
        items = []
        for row in options:
            item = {'id': row['option_id']}
            if row.get('section_title'):
                item['section_title'] = row['section_title']
            items.append(item)
        variables.values['products'] = json.dumps(items, ensure_ascii=False, separators=(',', ':'))
        content['dynamic_items'] = '{{products}}'
    return 'twilio/catalog', content


BUILDERS = {
    'buttons': _quick_reply, 'list': _list_picker, 'cta_url': _call_to_action, 'flow': _flow,
    'product': _catalog, 'product_list': _catalog, 'catalog_message': _catalog,
}


def build(values, options):
    """Build a provider resource with static configuration and sample data, plus actual variables for the send."""
    kind = values.get('interactive_type')
    if kind not in BUILDERS:
        raise ValidationError(_('This interactive message type is unavailable through Twilio.'))
    if kind in ('buttons', 'list', 'cta_url', 'flow') and (values.get('interactive_header') or values.get('interactive_footer')):
        raise ValidationError(_('Twilio does not support a separate header or footer on this interactive message.'))
    text = values.get('body') or ''
    if kind == 'cta_url' and len(text) > 640:
        raise ValidationError(_('A Twilio link message can have at most 640 characters.'))
    variables = ContentVariables()
    body = variables.add(text, 'Message text') if text else None
    content_type, content = BUILDERS[kind](body, values, options, variables)
    payload = {'language': 'en', 'types': {content_type: content}, 'variables': variables.defaults}
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return {**payload, 'friendly_name': CONTENT_NAME_PREFIX + digest[:32]}, variables.values


def _includes(value, expected):
    # Twilio adds default fields to each resource. Verify each field that affects the send.
    if isinstance(expected, dict):
        return isinstance(value, dict) and all(key in value and _includes(value[key], item) for key, item in expected.items())
    if isinstance(expected, list):
        return isinstance(value, list) and len(value) == len(expected) and all(
            _includes(actual, item) for actual, item in zip(value, expected, strict=True)
        )
    return value == expected or (value is None and isinstance(expected, str) and not expected)


def _request(method, url, access, **options):
    try:
        return call(method, url, access, access['external_id'], allow_redirects=False, **options)
    except integration_errors.ProviderError as error:
        message = 'Twilio could not prepare the WhatsApp interactive content.'
        # Content creation has no documented idempotency key. When its response is lost, a later explicit
        # attempt searches for the resource first. No WhatsApp message was submitted here.
        raise errors.ProviderError(message, error.retryable and not error.unconfirmed, error.code) from error


def _find_content(access, payload):
    url = SEARCH_API
    name = payload['friendly_name']
    params = {'ContentName': name, 'PageSize': 20}
    for _page in range(MAX_CONTENT_PAGES):
        page = _request('GET', url, access, params=params)
        contents, meta = page.get('contents'), page.get('meta')
        if not isinstance(contents, list) or not isinstance(meta, dict) or 'next_page_url' not in meta:
            break
        for item in contents:
            if not isinstance(item, dict):
                continue
            sid = item.get('sid')
            if item.get('friendly_name') == name and item.get('account_sid') == access['external_id']:
                if isinstance(sid, str) and twilio.CONTENT_SID.fullmatch(sid) and _includes(item, payload):
                    return sid
                message = 'The existing Twilio content does not match the expected WhatsApp template.'
                raise errors.ProviderError(message, False)
        url = meta.get('next_page_url')
        if url is None:
            return None
        if not isinstance(url, str) or url.partition('?')[0] != SEARCH_API or '#' in url:
            break
        params = None
    message = 'Twilio did not finish finding the WhatsApp interactive content.'
    raise errors.ProviderError(message, False)


def content_sid(access, payload):
    """Reuse a matching template or create its shape once per account and content definition."""
    found = _find_content(access, payload)
    if found:
        return found
    created = _request('POST', CONTENT_API, access, json=payload)
    sid = created.get('sid', '')
    if created.get('account_sid') != access['external_id'] or not isinstance(sid, str) or not twilio.CONTENT_SID.fullmatch(sid):
        message = 'Twilio did not return a valid interactive Content SID.'
        raise errors.ProviderError(message, False)
    return sid
