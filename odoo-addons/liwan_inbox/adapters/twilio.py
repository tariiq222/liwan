# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Translate signed Twilio WhatsApp forms and sends to the inbox message contract."""
import base64
import json
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from odoo.tools.mimetypes import guess_mimetype

from . import errors, media_download, media_rules, whatsapp
from odoo.addons.liwan_integrations_sa.providers import errors as integration_errors
from odoo.addons.liwan_integrations_sa.providers.twilio import client, messaging
from odoo.addons.liwan_platform.secret_mask import mask_access_tokens

ACCOUNT_SID = re.compile(r'AC[0-9a-fA-F]{32}')
MESSAGE_SID = re.compile(r'(?:SM|MM)[0-9a-fA-F]{32}')
MEDIA_SID = re.compile(r'ME[0-9a-fA-F]{32}')
STICKER_MIMETYPE = 'image/webp'
STICKER_MAX_BYTES = 500 * 1024
CONTENT_SID = re.compile(r'HX[0-9a-fA-F]{32}')
E164 = re.compile(r'\+[1-9][0-9]{1,14}')
PART_LIMIT = 16 * 1024 * 1024
TEXT_MAX = 1600
API_HOST = 'api.twilio.com'
MEDIA_CDN = 'mms.twiliocdn.com'
TYPING_URL = 'https://messaging.twilio.com/v3/Indicators/Typing.json'
STATUS_MAP = {
    'sent': 'sent', 'delivered': 'delivered', 'read': 'read',
    'failed': 'failed', 'undelivered': 'failed', 'canceled': 'failed',
}


@dataclass(frozen=True)
class InboundMessage(whatsapp.InboundMessage):
    media_mimetype: str | None = None


def callback_url(base, path):
    """The provider's configured URL uses the tenant's pinned origin."""
    base = (base or '').strip().rstrip('/').replace('http://', 'https://', 1)
    try:
        url = urlsplit(base)
        if url.scheme == 'https' and url.hostname and not (url.username or url.password or url.path or url.query or url.fragment):
            return base + path
    except ValueError:
        return None
    return None


def _whatsapp_number(address):
    prefix = messaging.WHATSAPP_PREFIX
    phone = address.removeprefix(prefix)
    return phone if address.startswith(prefix) and E164.fullmatch(phone) else None


def _status(params):
    if params.get('EventType', '').upper() == 'READ':
        return 'read'
    status = params.get('MessageStatus') or params.get('SmsStatus') or ''
    return status if status not in ('', 'received', 'receiving') else None


def is_status_callback(params):
    return _status(params) is not None


def event_destination(params):
    """Account SID plus the sender for statuses or the receiving number for customer messages."""
    account, sid = params.get('AccountSid', ''), params.get('MessageSid', '')
    sender = _whatsapp_number(params.get('From', ''))
    recipient = _whatsapp_number(params.get('To', ''))
    if not (ACCOUNT_SID.fullmatch(account) and MESSAGE_SID.fullmatch(sid) and sender and recipient):
        return None
    return account, sender if is_status_callback(params) else recipient


def _flow(params, message_type):
    values = _json_object(params.get('FlowData'))
    interactive = _json_object(params.get('InteractiveData'))
    response = interactive.get('flowResponse')
    if not isinstance(response, dict) and message_type in ('interactive', 'nfm_reply') and 'flow_token' in interactive:
        response = interactive
    if not values and isinstance(response, dict):
        values = response
    if not values and 'FlowData' not in params and not isinstance(response, dict):
        return None
    token = values.pop('flow_token', None)
    return whatsapp.FlowResponse(token if isinstance(token, str) else None, values)


def _json_object(raw):
    if not raw or len(raw.encode()) > whatsapp.MAX_RESPONSE_JSON_BYTES:
        return {}
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def _location(params):
    try:
        lat, lng = float(params.get('Latitude', '')), float(params.get('Longitude', ''))
    except ValueError:
        return None
    if -90 <= lat <= 90 and -180 <= lng <= 180:
        return whatsapp.Location(lat, lng, params.get('Label'), params.get('Address'))
    return None


def _option(params):
    payload = params.get('ButtonPayload') or params.get('ListId')
    title = params.get('ButtonText') or params.get('ListTitle') or params.get('Body')
    return whatsapp.Option(payload, title) if payload and title else None


def _attachment_url(params):
    """Rebuild the exact Twilio API file URL from identifiers and require it to match the signed form."""
    prefix = f'{client.API_BASE}/Accounts/{params["AccountSid"]}/Messages/{params["MessageSid"]}/Media/'
    supplied = params.get('MediaUrl0', '')
    sid = supplied.removeprefix(prefix)
    return prefix + sid if supplied.startswith(prefix) and MEDIA_SID.fullmatch(sid) else None


def parse_event(params, received_at):
    """One inbox status or one inbound message per verified form; unsupported statuses are ignored."""
    sid = params['MessageSid']
    status = _status(params)
    if status:
        delivery = STATUS_MAP.get(status)
        if delivery:
            code = params.get('ErrorCode', '')
            error = params.get('ChannelStatusMessage') or params.get('ErrorMessage') or ''
            error_code = int(code) if len(code) <= 9 and code.isascii() and code.isdecimal() else None
            return whatsapp.StatusUpdate(sid, delivery, received_at, mask_access_tokens(error) or None, error_code)
        return None
    message_type = (params.get('MessageType') or params.get('Messagetype') or '').lower()
    context_id = params.get('OriginalRepliedMessageSid')
    if message_type == 'reaction' and context_id:
        return whatsapp.InboundReaction(_whatsapp_number(params['From'])[1:], context_id, params.get('Body', ''))
    flow, location, option = _flow(params, message_type), _location(params), _option(params)
    product = _json_object(params.get('ProductRetailerId'))
    order = whatsapp._order(product) if message_type == 'order' else None
    referred_product = (
        whatsapp._referred_product({'context': {'referred_product': product}}) if message_type == 'text' else None
    )
    mimetype = (params.get('MediaContentType0') or '').lower().split(';', 1)[0].strip()
    media_kind = 'sticker' if mimetype == STICKER_MIMETYPE else media_rules.kind_of(mimetype)
    media_url = _attachment_url(params) if media_kind else None
    body = params.get('Body')
    if order:
        kind, body = 'order', order.text or body
    elif message_type == 'order':
        kind = 'unsupported'
    elif flow:
        kind = 'flow_response'
    elif location:
        kind = 'location'
        body = location.name or location.address or f'{location.latitude:.6f}, {location.longitude:.6f}'
    elif option:
        kind, body = 'interactive', option.title
    elif media_url:
        kind = media_kind
    else:
        kind = 'text' if body else 'unsupported'
    return InboundMessage(
        provider_id=sid, wa_id=_whatsapp_number(params['From'])[1:],
        profile_name=params.get('ProfileName'), sent_at=received_at, kind=kind,
        body=body or f'[{kind}]', media_id=media_url, filename=None,
        context_id=context_id, location=location, option=option, flow_response=flow, order=order,
        referred_product=referred_product, media_mimetype=mimetype if media_url else None,
    )


def _refusal(access, error):
    """`error`, a refused download, told apart from a refused account: a revoked token or a suspended account refuses every file."""
    try:
        client.probe(access['external_id'], access)
    except integration_errors.ProviderError as refusal:
        unknown = refusal.retryable or refusal.unconfirmed
        return errors.ProviderError(str(refusal), retryable=unknown, code=refusal.code, unauthorized=not unknown)
    return error


def fetch_media(access, url, kind, declared_mimetype):
    # The REST API receives the account credentials. Twilio's secure CDN uses a time-limited URL.
    credentials = f'{access["external_id"]}:{access["auth_token"]}'.encode()
    headers = {'Authorization': 'Basic ' + base64.b64encode(credentials).decode()}
    limit = STICKER_MAX_BYTES if kind == 'sticker' else media_rules.limit_of(kind)
    try:
        content, _content_type = media_download.download(
            url, lambda host: host == API_HOST,
            lambda host: headers if host == API_HOST else {}, client.TIMEOUT_SECONDS, 30,
            min(PART_LIMIT, limit), redirect_allowed_host=lambda host: host == MEDIA_CDN,
        )
    except errors.ProviderError as error:
        raise error if error.retryable else _refusal(access, error) from None
    detected = guess_mimetype(content)
    if kind == 'sticker' and detected == STICKER_MIMETYPE:
        return whatsapp.Media(content, STICKER_MIMETYPE)
    mimetype = media_rules.resolve_mimetype(declared_mimetype, detected)
    if media_rules.kind_of(mimetype) != kind:
        message = 'The Twilio media type does not match the message.'
        raise errors.ProviderError(message, retryable=False)
    return whatsapp.Media(content, mimetype)


def send(access, sender, to, status_callback, *, body=None, content_sid=None, variables=None, media_url=None, persistent_action=None):
    """Send with the customer sender and account, using the integration's established retry semantics."""
    if not status_callback or not E164.fullmatch(sender) or not E164.fullmatch(to) or (content_sid and not CONTENT_SID.fullmatch(content_sid)):
        message = 'The Twilio sender, recipient, callback URL or Content SID is invalid.'
        raise errors.ProviderError(message, retryable=False)
    try:
        sent = messaging.send_message(access['external_id'], access, {
            'channel': 'whatsapp', 'to': to, 'sender_kind': 'number', 'sender_value': sender,
            'body': body, 'status_callback': status_callback, 'content_sid': content_sid,
            'content_variables': variables, 'media_url': media_url, 'persistent_action': persistent_action,
        })
    except integration_errors.ProviderError as error:
        message = _send_error(access, str(error), media_url)
        raise errors.ProviderError(message, error.retryable, error.code, error.unconfirmed) from None
    if not sent['accepted']:
        message = _send_error(access, sent['error_message'], media_url)
        raise errors.ProviderError(message, retryable=False, code=sent['error_code'])
    sid = sent['provider_message_id']
    if not MESSAGE_SID.fullmatch(sid):
        message = 'Twilio accepted the message without a valid Message SID.'
        raise errors.ProviderError(message, retryable=False, unconfirmed=True)
    return whatsapp.SendResult(sid, held=False)


def _send_error(access, detail, media_url):
    # A media-fetch error can echo the capability URL, including escaped or truncated variants.
    if media_url or not detail:
        return 'Twilio could not send the message.'
    return mask_access_tokens(detail.replace(access['auth_token'], '***'))


def send_typing(access, provider_id):
    if not MESSAGE_SID.fullmatch(provider_id):
        message = 'A Twilio Message SID is required for a typing indicator.'
        raise errors.ProviderError(message, retryable=False)
    try:
        response = client.call('POST', TYPING_URL, access, access['external_id'], json={
            'channel': 'WHATSAPP', 'messageId': provider_id,
        })
    except integration_errors.ProviderError as error:
        raise errors.ProviderError(str(error), error.retryable, error.code, error.unconfirmed) from None
    if response.get('success') is not True:
        message = 'Twilio did not accept the typing indicator.'
        raise errors.ProviderError(message, retryable=False)
