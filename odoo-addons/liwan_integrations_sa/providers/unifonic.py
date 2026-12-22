# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Unifonic SMS: the account probe and one SMS send. Pure functions over `requests`, no ORM.

Every call authenticates with the application's `AppSid`, sent in the form body so it never appears in a URL or in
an error message (https://docs.unifonic.com/articles/products-documentation/sms-03-sending-api). Unifonic names no
account in its API, so the connection's `external_id` is the tenant's own name for the application.
"""
import requests

from . import errors

API_BASE = 'https://el.cloud.unifonic.com/rest/SMS'
# (connect, read): a connect timeout means nothing was sent; a read timeout means the request may have been handled.
TIMEOUT_SECONDS = (5, 15)
ERROR_TEXT_LENGTH = 200
SMS = 'sms'
ALPHANUMERIC = 'alphanumeric'
# The answer of a send: Unifonic took the message, or refused it at once.
REFUSED_STATUSES = ('rejected', 'failed')


def call(path, credentials, data):
    """One authenticated POST; the `data` object of a successful answer, or `ProviderError`.

    A failure that certainly did not reach Unifonic and a 429 are `retryable`; a timeout after the request was
    written, a broken connection, any 5xx and a 2xx that does not say `success` either way are `unconfirmed`; other
    4xx and a 2xx that says `success: false` are final. Unifonic's own `errorCode` (`ER-1`) is text, so it is kept in
    the message and the code stays empty.
    """
    try:
        response = requests.post(
            f'{API_BASE}{path}', data={'AppSid': credentials['app_sid'], **data}, headers={'Accept': 'application/json'},
            timeout=TIMEOUT_SECONDS,
        )
    except requests.RequestException as error:
        never_sent = errors.never_sent(error)
        raise errors.ProviderError(
            f'provider unreachable: {type(error).__name__}', retryable=never_sent, unconfirmed=not never_sent,
        ) from None
    payload = _json(response)
    status = response.status_code
    if status >= 400 or _spelled(payload) is False:
        text = str(payload.get('message') or f'HTTP {status}')[:ERROR_TEXT_LENGTH]
        error_code = payload.get('errorCode')
        message = f'{text} ({error_code})' if isinstance(error_code, str) and error_code else text
        raise errors.ProviderError(message[:ERROR_TEXT_LENGTH], retryable=status == 429, unconfirmed=status >= 500)
    if _spelled(payload) is None:
        # A 2xx that does not say `success` may still mean Unifonic took the message: it is never sent again.
        text = 'The provider answered without saying whether it succeeded.'
        raise errors.ProviderError(text, retryable=False, unconfirmed=True)
    content = payload.get('data')
    return content if isinstance(content, dict) else {}


def probe(external_id, credentials):
    """Check the `AppSid` by reading one row of the message log; Unifonic has no account name, so the label is empty."""
    call('/Messages/GetMessagesDetails', credentials, {'Limit': 1})
    return ''


def send_message(external_id, credentials, message):
    """Send the SMS ``message`` and return ``{'provider_message_id', 'segments', 'accepted', ...}``.

    ``message`` has the shape the outbox passes every provider. Unifonic sends SMS from a registered sender name
    only, takes the recipient without the leading ``+`` and has no template: anything else is refused before a call.
    """
    if message['channel'] != SMS or message['sender_kind'] != ALPHANUMERIC or not message.get('body'):
        text = 'Unifonic sends SMS text from a registered sender name only.'
        raise errors.ProviderError(text, retryable=False)
    answer = call('/messages', credentials, {
        'SenderID': message['sender_value'], 'Recipient': message['to'].lstrip('+'), 'Body': message['body'],
        'responseType': 'JSON',
    })
    message_id = answer.get('MessageID')
    if isinstance(message_id, bool) or not isinstance(message_id, (int, str)) or not str(message_id):
        # Unifonic answered 2xx without a message id: it may hold the message, so it is never sent again.
        text = 'The provider accepted the request without a message id.'
        raise errors.ProviderError(text, retryable=False, unconfirmed=True)
    status = answer.get('Status')
    accepted = not (isinstance(status, str) and status.lower() in REFUSED_STATUSES)
    return {
        'provider_message_id': str(message_id),
        'segments': _units(answer.get('NumberOfUnits')),
        'accepted': accepted,
        'error_code': None,
        'error_message': None if accepted else f'Unifonic answered {status}.',
    }


def _spelled(payload):
    """`success` as a boolean (Unifonic spells it as text in some answers), or None when it is absent or unreadable."""
    success = payload.get('success')
    if isinstance(success, str):
        success = {'true': True, 'false': False}.get(success.lower())
    return success if isinstance(success, bool) else None


def _units(value):
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return max(value, 0)


def _json(response):
    try:
        payload = response.json()
    except ValueError:
        payload = None
    return payload if isinstance(payload, dict) else {}
