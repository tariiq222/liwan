# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Twilio Content templates and their WhatsApp approval requests."""
import re

from .errors import ProviderError
from odoo.addons.liwan_integrations_sa.providers import errors
from odoo.addons.liwan_integrations_sa.providers.twilio.client import call

CONTENT_ORIGIN = 'https://content.twilio.com'
CONTENT_URL = f'{CONTENT_ORIGIN}/v1/Content'
LIST_URL = f'{CONTENT_ORIGIN}/v1/ContentAndApprovals'
PAGE_SIZE = 250
MAX_PAGES = 40
CONTENT_SID = re.compile(r'HX[0-9a-fA-F]{32}')


def _call(method, url, access, **options):
    try:
        return call(method, url, access, access['external_id'], allow_redirects=False, **options)
    except errors.ProviderError as error:
        message = 'Twilio could not complete the WhatsApp template request.'
        raise ProviderError(message, error.retryable, error.code, error.unconfirmed) from error


def _verify_resource(resource, access):
    if not (
        isinstance(resource, dict)
        and resource.get('account_sid') == access['external_id']
        and CONTENT_SID.fullmatch(str(resource.get('sid', '')))
    ):
        message = 'Twilio returned an invalid content record for this account.'
        raise ProviderError(message, False)
    return resource['sid']


def _content_url(sid):
    if not CONTENT_SID.fullmatch(sid or ''):
        message = 'The Twilio content identifier is invalid.'
        raise ProviderError(message, False)
    return f'{CONTENT_URL}/{sid}'


def list_templates(access):
    """Read the complete listing or raise before the caller replaces an older snapshot."""
    url, params = LIST_URL, {'PageSize': PAGE_SIZE}
    visited, contents = set(), []
    for _page in range(MAX_PAGES):
        visited.add(url)
        payload = _call('GET', url, access, params=params)
        items, meta = payload.get('contents'), payload.get('meta')
        if not isinstance(items, list) or not isinstance(meta, dict) or 'next_page_url' not in meta:
            message = 'Twilio returned an incomplete content listing.'
            raise ProviderError(message, True)
        for item in items:
            _verify_resource(item, access)
        contents.extend(items)
        url, params = meta['next_page_url'], None
        if url is None:
            return contents
        if not isinstance(url, str) or url in visited or url.partition('?')[0] != LIST_URL or '#' in url:
            message = 'Twilio returned an invalid content page link.'
            raise ProviderError(message, False)
    message = 'Twilio did not finish listing the account’s templates.'
    raise ProviderError(message, True)


def create_content(access, name, language, body, examples):
    payload = {
        'friendly_name': name, 'language': language, 'types': {'twilio/text': {'body': body}},
        'variables': {str(position): example for position, example in enumerate(examples, start=1)},
    }
    return _verify_resource(_call('POST', CONTENT_URL, access, json=payload), access)


def submit_content(access, sid, name, category):
    response = _call(
        'POST', f'{_content_url(sid)}/ApprovalRequests/whatsapp', access,
        json={'name': name, 'category': category.upper()},
    )
    if not isinstance(response.get('status'), str):
        message = 'Twilio did not confirm the WhatsApp approval request.'
        raise ProviderError(message, False, unconfirmed=True)
    return response


def delete_content(access, sid):
    url = _content_url(sid)
    if _verify_resource(_call('GET', url, access), access) != sid:
        message = 'Twilio returned a different content identifier.'
        raise ProviderError(message, False)
    _call('DELETE', url, access)
