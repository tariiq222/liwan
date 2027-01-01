# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Cloudflare Turnstile: the server-side check of a widget token and the connection probe.

Pure functions over ``requests``, no ORM. Tests patch ``verify`` and never reach the network.
"""
import requests

from odoo.addons.liwan_integrations_sa.providers.errors import ProviderError

SITEVERIFY_URL = 'https://challenges.cloudflare.com/turnstile/v0/siteverify'
TIMEOUT_SECONDS = 5
# What siteverify answers for a probe token: the secret was understood and the made-up token refused.
PROBE_TOKEN = 'liwan-connection-probe'
SECRET_REFUSED = ('missing-input-secret', 'invalid-input-secret')
LABEL = 'Cloudflare Turnstile'


def verify(secret_key, token, remote_ip=None):
    """Ask Cloudflare whether ``token`` is a solved challenge; ``{'success', 'hostname', 'error_codes'}``.

    ``hostname`` is the host the widget ran on, which the caller compares with the key's allowed origins. A network
    failure or an answer that is not Cloudflare's raises ``ProviderError``: the caller treats it as a failed check.
    """
    data = {'secret': secret_key, 'response': token}
    if remote_ip:
        data['remoteip'] = remote_ip
    try:
        response = requests.post(SITEVERIFY_URL, data=data, timeout=TIMEOUT_SECONDS)
        payload = response.json()
    except (requests.RequestException, ValueError) as error:
        raise ProviderError(f'turnstile unreachable: {type(error).__name__}', retryable=True) from None
    if response.status_code != requests.codes.ok or not isinstance(payload, dict):
        raise ProviderError(f'turnstile answered HTTP {response.status_code}', retryable=response.status_code >= 500)
    hostname = payload.get('hostname')
    codes = payload.get('error-codes')
    return {
        'success': payload.get('success') is True,
        'hostname': hostname.lower() if isinstance(hostname, str) else '',
        'error_codes': tuple(code for code in codes if isinstance(code, str)) if isinstance(codes, list) else (),
    }


def probe(external_id, credentials):
    """The connection test: Cloudflare must accept the secret key. Returns the connection's label.

    A made-up token is always refused, so the answer says only whether the secret itself was understood.
    """
    answer = verify(credentials['secret_key'], PROBE_TOKEN)
    if any(code in SECRET_REFUSED for code in answer['error_codes']):
        message = 'Turnstile refused the secret key'
        raise ProviderError(message, retryable=False)
    return LABEL
