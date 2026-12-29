# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The public WhatsApp webhook (machine to machine, no session).

Its auth method `inbox_hook` (models/ir_http.py) runs the request as the inactive hook identity,
whose only group may read channels and create raw events (security/ir.model.access.csv). It reads
the app secret and the handshake token of a channel's account through the webhook accessors of the
integrations service, which hold the only elevation. An unknown phone number id, a bad signature and a
malformed body all answer the same 403, so the route reveals nothing about which tenants or
numbers exist. A template or form change (the account-level webhook fields) carries the business account id
instead of a phone number id, so it reaches the channels of that account.
The gate reads the tenant's current policy: a tenant that is only unpaid or expired still receives, a switched-off
module refuses even while its key stays readable (`_liwan_require_kind`).
"""
import hmac
import json

from odoo import http
from odoo.exceptions import UserError
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_feature,
)
from odoo.addons.liwan_inbox.adapters import twilio, whatsapp
from odoo.addons.liwan_inbox.models.channel import SENDING_STATES, twilio_holds
from odoo.addons.liwan_inbox.models.constants import HOOK_PATHS, WHATSAPP_FEATURE
from odoo.addons.liwan_integrations_sa.providers.twilio import (
    signature as twilio_signature,
)
from odoo.addons.liwan_platform.models.read_only_guard import (
    INBOUND_EVENT_CONTEXT,
    INBOUND_EVENT_TOKEN,
)

MAX_BODY_BYTES = 1024 * 1024
SIGNATURE_HEADER = 'X-Hub-Signature-256'
# Verified when no channel matches, so a known and an unknown phone number id take the same time.
UNMATCHED_SECRET = 'liwan-inbox-unmatched'
TOO_LARGE = 'webhook body is too large'
HANDSHAKE_PARAMS = ('hub.mode', 'hub.verify_token', 'hub.challenge')


def reject_webhook():
    message = 'webhook request refused'
    raise ApiError(403, 'forbidden', message)


def read_body():
    length = request.httprequest.content_length
    if length is not None and length > MAX_BODY_BYTES:
        raise ApiError(413, 'payload_too_large', TOO_LARGE)
    raw = request.httprequest.get_data()
    if len(raw) > MAX_BODY_BYTES:
        raise ApiError(413, 'payload_too_large', TOO_LARGE)
    return raw


def parse_payload(raw):
    try:
        payload = json.loads(raw)
    except ValueError:
        reject_webhook()
    if not isinstance(payload, dict):
        reject_webhook()
    return payload


def signed_by(channel, raw, signature):
    try:
        secret = channel._liwan_hook_secret('app_secret')
    except UserError:
        return False
    return bool(secret) and whatsapp.verify_signature(secret, raw, signature)


def has_twilio_sender(channel, numbers):
    """Whether a Twilio channel that can verify its own deliveries holds one of the signed NUMBERS for Meta CHANNEL.

    A draft Twilio holder cannot reply, so it never silences a Meta channel that is live (`connected` or `error`); it
    takes the number only from a Meta channel that is a draft too.
    """
    for number, owner in channel._liwan_number_owners(numbers).items():
        if not twilio_holds(owner, number) or (owner.state not in SENDING_STATES and channel.state in SENDING_STATES):
            continue
        try:
            if owner._liwan_hook_secret('auth_token'):
                return True
        except UserError:
            continue
    return False


class WhatsAppHookController(http.Controller):

    @http.route(
        '/api/v1/inbox/hooks/whatsapp', type='http', auth='inbox_hook', methods=['GET'], csrf=False, save_session=False,
    )
    @api_handler
    @requires_feature(WHATSAPP_FEATURE, operation='read')
    def verify(self, **_):
        request.env['liwan.inbox.channel']._liwan_require_kind('whatsapp')
        args = request.httprequest.args
        # A handshake without Meta's parameters is a malformed request, refused before any channel is read.
        missing = next((name for name in HANDSHAKE_PARAMS if not args.get(name)), None)
        if missing:
            raise ApiError(400, 'invalid', f'{missing} is required', field=missing)
        token = args.get('hub.verify_token', '').encode()
        # Every account is compared, so the time taken does not reveal which one matched. An account without a
        # stored token never matches, so an empty query value cannot subscribe anyone.
        matches = [
            bool(stored) and bool(token) and hmac.compare_digest(stored.encode(), token)
            for stored in request.env['liwan.inbox.channel']._liwan_hook_verify_tokens()
        ]
        if args.get('hub.mode') != 'subscribe' or not any(matches):
            reject_webhook()
        return request.make_response(args.get('hub.challenge', ''), headers=[
            ('Content-Type', 'text/plain; charset=utf-8'), ('X-Content-Type-Options', 'nosniff'),
        ])

    @http.route(
        '/api/v1/inbox/hooks/whatsapp', type='http', auth='inbox_hook', methods=['POST'], csrf=False, save_session=False,
    )
    @api_handler
    @requires_feature(WHATSAPP_FEATURE, operation='read')
    def receive(self, **_):
        request.env['liwan.inbox.channel']._liwan_require_kind('whatsapp')
        raw = read_body()
        if request.httprequest.mimetype == 'application/x-www-form-urlencoded':
            return self._receive_twilio()
        payload = parse_payload(raw)
        env = request.env
        Channel = env['liwan.inbox.channel']
        channels = Channel._liwan_hook_channels(
            'whatsapp', whatsapp.account_business_ids(payload), whatsapp.phone_number_ids(payload),
        )
        signature = request.httprequest.headers.get(SIGNATURE_HEADER, '')
        if not channels:
            whatsapp.verify_signature(UNMATCHED_SECRET, raw, signature)
        verified = channels.filtered(lambda channel: signed_by(channel, raw, signature))
        if not verified:
            reject_webhook()
        events = env['liwan.inbox.event'].with_context(**{INBOUND_EVENT_CONTEXT: INBOUND_EVENT_TOKEN})
        for channel in verified:
            routed = whatsapp.without_twilio_inbound(
                payload, channel.phone_number_id, channel.display_phone_number, lambda numbers: has_twilio_sender(channel, numbers),
            )
            events._liwan_store(channel, raw, routed_payload=routed)
        return request.make_response('ok', headers=[('Content-Type', 'text/plain; charset=utf-8')])

    def _receive_twilio(self):
        http_request = request.httprequest
        # The dispatcher has parsed the form already. Verify the POST values only; aliases with query parameters
        # aren't the public URL we give the provider. Routing fields must have one interpretation.
        form = http_request.form
        if http_request.query_string or any(len(values) != 1 for _, values in form.lists()):
            reject_webhook()
        params = form.to_dict()
        raw = json.dumps(params, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
        if len(raw) > MAX_BODY_BYTES:
            raise ApiError(413, 'payload_too_large', TOO_LARGE)
        destination = twilio.event_destination(params)
        env = request.env
        url = twilio.callback_url(env['liwan.inbox.channel'].get_base_url(), HOOK_PATHS['whatsapp'])
        if not destination or not url:
            reject_webhook()
        account, phone = destination
        channels = env['liwan.inbox.channel']._liwan_hook_twilio_channels(
            account, [phone], status=twilio.is_status_callback(params),
        )
        signature = http_request.headers.get(twilio_signature.HEADER, '')
        channel = channels if len(channels) == 1 else channels.browse()
        try:
            secret = channel._liwan_hook_secret('auth_token') if channel else None
        except UserError:
            secret = None
        valid = twilio_signature.verify(secret or UNMATCHED_SECRET, url, params, signature)
        if not secret or not valid:
            reject_webhook()
        env['liwan.inbox.event'].with_context(**{INBOUND_EVENT_CONTEXT: INBOUND_EVENT_TOKEN})._liwan_store(channel, raw)
        return request.make_response('<Response/>', headers=[
            ('Content-Type', 'application/xml; charset=utf-8'), ('X-Content-Type-Options', 'nosniff'),
        ])
