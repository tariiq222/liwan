# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""WhatsApp sender reads and profile changes through Twilio's Senders v2 API."""
import re
from urllib.parse import urlsplit

from . import whatsapp
from .errors import ProviderError
from odoo.addons.liwan_integrations_sa.providers import errors
from odoo.addons.liwan_integrations_sa.providers.twilio.client import call

SENDERS_URL = 'https://messaging.twilio.com/v2/Channels/Senders'
SENDER_SID = re.compile(r'XE[0-9a-fA-F]{32}')
MAX_PAGES = 20
ONLINE_STATES = {'ONLINE', 'ONLINE:UPDATING'}
QUALITY_RATINGS = {'HIGH': 'green', 'MEDIUM': 'yellow', 'LOW': 'red'}
LIMIT_TEXT = re.compile(r'([0-9][0-9,]{0,6})(K?) CUSTOMERS?/24HR')
PROFILE_TEXT_FIELDS = ('about', 'address', 'description')


def _call(method, url, access, **options):
    try:
        return call(method, url, access, access['external_id'], allow_redirects=False, **options)
    except errors.ProviderError as error:
        message = 'Twilio could not complete the WhatsApp sender request.'
        raise ProviderError(message, error.retryable, error.code) from error


def find_sender(access, phone_number):
    """The sender with this exact E.164 address on the authenticated account."""
    url = SENDERS_URL
    params = {'Channel': 'whatsapp', 'PageSize': 100}
    for _page in range(MAX_PAGES):
        page = _call('GET', url, access, params=params)
        for sender in page.get('senders') or ():
            if (
                isinstance(sender, dict)
                and sender.get('sender_id') == f'whatsapp:{phone_number}'
                and SENDER_SID.fullmatch(str(sender.get('sid', '')))
            ):
                return sender
        url = (page.get('meta') or {}).get('next_page_url')
        if not url:
            return None
        # Pagination retains Basic Auth only at the one hard-coded Twilio API origin and path.
        if not isinstance(url, str) or urlsplit(url)._replace(query='').geturl() != SENDERS_URL:
            message = 'Twilio returned an invalid WhatsApp senders page.'
            raise ProviderError(message, False)
        params = None
    message = 'Twilio did not finish listing the account’s WhatsApp senders.'
    raise ProviderError(message, True)


def read_sender(access, sender):
    """Read the detailed sender resource and confirm the directory entry selected it."""
    sid = sender['sid']
    detail = _call('GET', f'{SENDERS_URL}/{sid}', access)
    if detail.get('sid') != sid or detail.get('sender_id') != sender['sender_id']:
        message = 'Twilio returned a different WhatsApp sender.'
        raise ProviderError(message, False)
    return detail


def sender_health(sender, number):
    """Translate only the sender metrics returned by the Senders v2 detail resource."""
    properties = sender.get('properties')
    properties = properties if isinstance(properties, dict) else {}
    quality = properties.get('quality_rating')
    limit = properties.get('messaging_limit')
    limit = limit.strip().upper() if isinstance(limit, str) else ''
    match = LIMIT_TEXT.fullmatch(limit)
    if match:
        quantity, thousands = match.groups()
        digits = quantity.replace(',', '')
        limit = int(digits) * (1000 if thousands else 1)
    elif limit in ('UNLIMITED', 'UNLIMITED CUSTOMERS/24HR'):
        limit = 'TIER_UNLIMITED'
    profile = sender.get('profile')
    name = profile.get('name') if isinstance(profile, dict) else None
    return whatsapp.PhoneHealth(
        display_phone_number=number, verified_name=name if isinstance(name, str) else None,
        name_status='unknown', new_name_status='unknown',
        quality_rating=QUALITY_RATINGS.get(quality.upper(), 'unknown') if isinstance(quality, str) else 'unknown',
        messaging_limit=whatsapp.parse_limit(limit) or 'unknown', throughput_level='unknown', code_verified=False,
    )


def _entries(resource, name):
    return [value[name] for value in resource.get(f'{name}s') or () if isinstance(value, dict) and isinstance(value.get(name), str)]


def business_profile(sender, verticals):
    """Project the provider profile into the existing, whitelisted WhatsApp profile contract."""
    profile = sender.get('profile') or {}
    vertical = profile.get('vertical')
    vertical = vertical.lower() if isinstance(vertical, str) else None
    return {
        **{name: profile.get(name) or None for name in PROFILE_TEXT_FIELDS},
        'email': next(iter(_entries(profile, 'email')), None),
        'websites': _entries(profile, 'website')[:2],
        'picture_url': profile.get('logo_url') or None,
        'vertical': vertical if vertical in verticals else None,
    }


def update_business_profile(access, sender, values):
    profile = dict(values)
    if 'email' in profile:
        email = profile.pop('email')
        profile['emails'] = [{'email': email, 'label': 'Email'}] if email else []
    if 'websites' in profile:
        profile['websites'] = [{'website': url, 'label': 'Website'} for url in profile['websites']]
    if profile:
        _call('POST', f'{SENDERS_URL}/{sender["sid"]}', access, json={'profile': profile})
