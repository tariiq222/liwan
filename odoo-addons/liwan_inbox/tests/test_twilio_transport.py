# Part of Odoo. See LICENSE file for full copyright and licensing details.
import json
from datetime import timedelta
from unittest.mock import Mock, patch
from urllib.parse import urlencode

import requests

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tests.common import BaseCase

from . import whatsapp_payloads as wa
from .common import PHONE_ID, LiwanInboxCase
from .test_media_fetch import fetch_when_due, files_of
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_inbox.adapters import (
    errors,
    media_download,
    media_rules,
    twilio,
    twilio_sender,
    whatsapp,
)
from odoo.addons.liwan_integrations_sa.providers import errors as integration_errors
from odoo.addons.liwan_integrations_sa.providers.twilio import client, signature
from odoo.addons.liwan_platform.secret_mask import mask_access_tokens

HOOK = '/api/v1/inbox/hooks/whatsapp'
PUBLIC_URL = 'https://liwan.test' + HOOK
ACCOUNT = 'AC' + '1' * 32
TOKEN = 'twilio-auth-token-0123456789abcdef'
SENDER = '+966500000001'
CUSTOMER = '+966500000002'
MESSAGE = 'SM' + '2' * 32
MEDIA = 'ME' + '3' * 32
CONTENT = 'HX' + '4' * 32
INBOUND = {'AccountSid': ACCOUNT, 'MessageSid': MESSAGE, 'From': 'whatsapp:' + CUSTOMER, 'To': 'whatsapp:' + SENDER}


def make_twilio_channel(env, *, account=ACCOUNT, sender=SENDER):
    connection = env['liwan.integration.connection'].create({
        'provider': 'twilio', 'external_id': account, 'state': 'connected',
    })
    connection._liwan_store_secrets({'auth_token': TOKEN})
    with patch.object(twilio_sender, 'find_sender', return_value={'status': 'ONLINE'}):
        return env['liwan.inbox.channel'].create({
            'name': 'Twilio WhatsApp', 'kind': 'whatsapp', 'state': 'connected',
            'phone_number_id': sender, 'connection_id': connection.id,
        })


@tagged('post_install', '-at_install', 'liwan')
class TestTwilioTransportPayloads(BaseCase):

    def test_payloads_preserve_location_option_and_flow_submission(self):
        now = fields.Datetime.now()
        location = twilio.parse_event({**INBOUND, 'Latitude': '0', 'Longitude': '46.7', 'Label': 'Riyadh'}, now)
        self.assertEqual((location.wa_id, location.kind, location.location.latitude), (CUSTOMER[1:], 'location', 0))
        option = twilio.parse_event({**INBOUND, 'ButtonText': 'Yes', 'ButtonPayload': 'reply_yes'}, now)
        self.assertEqual((option.kind, option.option.id, option.option.title), ('interactive', 'reply_yes', 'Yes'))
        answers = {'flow_token': 'token', 'rating': '5'}
        for form in (
            {'FlowData': json.dumps(answers)},
            {'InteractiveData': json.dumps({'flowResponse': answers})},
            {'MessageType': 'interactive', 'InteractiveData': json.dumps(answers)},
            {'MessageType': 'nfm_reply', 'InteractiveData': json.dumps(answers)},
        ):
            with self.subTest(form=form):
                flow = twilio.parse_event({**INBOUND, **form}, now)
                self.assertEqual((flow.kind, flow.flow_response.flow_token, flow.flow_response.values),
                                 ('flow_response', 'token', {'rating': '5'}))
        other = twilio.parse_event({
            **INBOUND, 'MessageType': 'text', 'Body': 'ordinary', 'InteractiveData': json.dumps(answers),
        }, now)
        self.assertEqual(other.kind, 'text')

    def test_status_routes_on_from_and_never_looks_like_an_inbound_reply(self):
        params = {**INBOUND, 'From': 'whatsapp:' + SENDER, 'To': 'whatsapp:' + CUSTOMER,
                  'MessageStatus': 'delivered', 'EventType': 'READ'}
        self.assertEqual(twilio.event_destination(params), (ACCOUNT, SENDER))
        self.assertTrue(twilio.is_status_callback(params))
        self.assertEqual(twilio.parse_event(params, fields.Datetime.now()).status, 'read')
        inbound = {**INBOUND, 'SmsStatus': 'received'}
        self.assertEqual(twilio.event_destination(inbound), (ACCOUNT, SENDER))
        self.assertFalse(twilio.is_status_callback(inbound))

    def test_meta_suppression_keeps_status_and_account_updates(self):
        incoming = wa.inbound_text()
        change = incoming['entry'][0]['changes'][0]
        change['value']['metadata']['display_phone_number'] = '+966 (500) 000-001'
        change['value']['statuses'] = wa.status('wamid.OUT', 'delivered')['entry'][0]['changes'][0]['value']['statuses']
        account = wa.template_event(whatsapp.STATUS_FIELD, {
            'message_template_id': '123', 'message_template_name': 'welcome',
            'message_template_language': 'ar', 'event': 'APPROVED',
        }, account_id='1')
        incoming['entry'] += account['entry']
        check = Mock(return_value=True)

        routed = whatsapp.without_twilio_inbound(incoming, PHONE_ID, None, check)
        status, template = whatsapp.parse_events(routed, PHONE_ID, '1')
        check.assert_called_once_with({'966500000001'})
        self.assertIn('messages', incoming['entry'][0]['changes'][0]['value'])
        self.assertEqual((status.provider_id, status.status), ('wamid.OUT', 'delivered'))
        self.assertEqual((template.template_id, template.event), ('123', 'APPROVED'))

        check.reset_mock()
        self.assertIsNone(whatsapp.without_twilio_inbound(incoming, '987654321', None, check))
        check.assert_not_called()

    def test_plain_text_upload_is_a_whatsapp_document_but_not_a_twilio_file(self):
        self.assertEqual(media_rules.kind_of('text/plain'), 'document')
        self.assertFalse(media_rules.twilio_can_send('text/plain; charset=utf-8'))
        self.assertTrue(media_rules.twilio_can_send('application/pdf'))

    def test_media_must_belong_to_the_signed_account_and_message(self):
        url = f'{client.API_BASE}/Accounts/{ACCOUNT}/Messages/{MESSAGE}/Media/{MEDIA}'
        params = {**INBOUND, 'NumMedia': '1', 'MediaUrl0': url, 'MediaContentType0': 'image/jpeg'}
        self.assertEqual(twilio.parse_event(params, fields.Datetime.now()).media_id, url)
        for invalid in ('https://files.example/tool', url.replace(MESSAGE, 'SM' + 'a' * 32)):
            with self.subTest(url=invalid):
                self.assertFalse(twilio.parse_event({**params, 'MediaUrl0': invalid}, fields.Datetime.now()).media_id)

    def test_cart_payload_reuses_the_validated_inbound_order(self):
        cart = {
            'catalog_id': '123456789', 'text': 'Please deliver',
            'product_items': [{
                'product_retailer_id': 'SKU-1', 'quantity': 2, 'item_price': 15.5, 'currency': 'SAR',
            }],
        }
        event = twilio.parse_event({**INBOUND, 'MessageType': 'order', 'ProductRetailerId': json.dumps(cart)}, fields.Datetime.now())
        self.assertEqual((event.kind, event.body, event.order.items[0].retailer_id), ('order', 'Please deliver', 'SKU-1'))
        cart['product_items'][0]['quantity'] = 0
        invalid = twilio.parse_event({**INBOUND, 'MessageType': 'order', 'ProductRetailerId': json.dumps(cart)}, fields.Datetime.now())
        self.assertEqual((invalid.kind, invalid.order), ('unsupported', None))

    def test_media_redirect_never_sends_credentials_to_the_cdn(self):
        url = f'{client.API_BASE}/Accounts/{ACCOUNT}/Messages/{MESSAGE}/Media/{MEDIA}'
        item = twilio.parse_event({
            **INBOUND, 'NumMedia': '1', 'MediaUrl0': url, 'MediaContentType0': 'application/pdf',
        }, fields.Datetime.now())
        cdn = 'https://mms.twiliocdn.com/sample'
        redirect = Mock(status_code=302, headers={'Location': cdn})
        response = Mock(status_code=200, headers={}, **{'iter_content.return_value': [b'%PDF-1.4\n']})
        access = {'external_id': ACCOUNT, 'auth_token': TOKEN}
        with patch.object(media_download.requests, 'get', side_effect=[redirect, response]) as get:
            self.assertEqual(twilio.fetch_media(access, item.media_id, item.kind, item.media_mimetype).mimetype, 'application/pdf')
            self.assertTrue(get.call_args_list[0].kwargs['headers']['Authorization'].startswith('Basic '))
            self.assertEqual(get.call_args.args[0], cdn)
            self.assertEqual(get.call_args.kwargs['headers'], {})
        for untrusted in (
            'https://other.example/sample',
            'https://s3-external-1.amazonaws.com/legacy/sample',
            'http://mms.twiliocdn.com/sample',
            url,
        ):
            with self.subTest(url=untrusted):
                redirect.headers['Location'] = untrusted
                with patch.object(media_download.requests, 'get', return_value=redirect) as get, \
                        patch.object(client, 'probe', return_value='Liwan'), self.assertRaises(errors.ProviderError):
                    twilio.fetch_media(access, item.media_id, item.kind, item.media_mimetype)
                self.assertEqual(get.call_count, 1)

    def test_typing_uses_the_twilio_v3_json_endpoint(self):
        with patch.object(client, 'call', return_value={'success': True}) as call:
            twilio.send_typing({'external_id': ACCOUNT, 'auth_token': TOKEN}, MESSAGE)
        self.assertEqual(call.call_args.args[:2], ('POST', twilio.TYPING_URL))
        self.assertEqual(call.call_args.kwargs['json'], {'channel': 'WHATSAPP', 'messageId': MESSAGE})

    def test_provider_failure_preserves_retry_and_uncertainty(self):
        for retryable, unconfirmed in ((True, False), (False, True)):
            error = integration_errors.ProviderError('mock failure', retryable, 20429, unconfirmed)
            with self.subTest(retryable=retryable), patch.object(client, 'call', side_effect=error), self.assertRaises(errors.ProviderError) as raised:
                twilio.send({'external_id': ACCOUNT, 'auth_token': TOKEN}, SENDER, CUSTOMER, PUBLIC_URL, body='Hello')
            failure = raised.exception
            self.assertEqual((failure.retryable, failure.unconfirmed, failure.code), (retryable, unconfirmed, 20429))

    def test_media_error_details_do_not_echo_the_capability_url(self):
        url = 'https://liwan.test/api/v1/public/inbox/twilio/media/12?access_token=short-secret'
        error = integration_errors.ProviderError(f'Twilio could not fetch {url}', False, 123)
        with patch.object(client, 'call', side_effect=error), self.assertRaises(errors.ProviderError) as raised:
            twilio.send({'external_id': ACCOUNT, 'auth_token': TOKEN}, SENDER, CUSTOMER, PUBLIC_URL, media_url=url)
        self.assertNotIn('short-secret', str(raised.exception))
        self.assertEqual(raised.exception.code, 123)
        self.assertEqual(mask_access_tokens(f'GET {url} HTTP/1.1'), f'GET {url.rsplit("=", 1)[0]}=*** HTTP/1.1')

    def test_send_uses_form_fields_for_location_and_positional_content(self):
        with patch.object(client, 'call', return_value={'sid': MESSAGE, 'status': 'queued'}) as call:
            twilio.send({'external_id': ACCOUNT, 'auth_token': TOKEN}, SENDER, CUSTOMER, PUBLIC_URL,
                        body='Riyadh', persistent_action='geo:24.7,46.7')
            data = call.call_args.kwargs['data']
            self.assertEqual(data, {
                'From': 'whatsapp:' + SENDER, 'To': 'whatsapp:' + CUSTOMER, 'StatusCallback': PUBLIC_URL,
                'Body': 'Riyadh', 'PersistentAction': 'geo:24.7,46.7',
            })
            twilio.send({'external_id': ACCOUNT, 'auth_token': TOKEN}, SENDER, CUSTOMER, PUBLIC_URL,
                        content_sid=CONTENT, variables={'1': 'اسم', '2': '42'})
            content = call.call_args.kwargs['data']
            self.assertEqual(content['ContentSid'], CONTENT)
            self.assertEqual(json.loads(content['ContentVariables']), {'1': 'اسم', '2': '42'})
            self.assertNotIn('Body', content)


@tagged('post_install', '-at_install', 'liwan')
class TestTwilioTransportWebhook(LiwanInboxCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.twilio_channel = make_twilio_channel(cls.env)

    def post(self, data, url=PUBLIC_URL):
        return self.url_open(HOOK, data=urlencode(data), method='POST', headers={
            'Content-Type': 'application/x-www-form-urlencoded',
            'X-Twilio-Signature': signature.compute(TOKEN, url, dict(data)),
        })

    def events(self):
        return self.env['liwan.inbox.event'].search([('channel_id', '=', self.twilio_channel.id)])

    def test_exact_public_url_account_and_number_are_required(self):
        data = {**INBOUND, 'Body': 'مرحبا'}
        wrong = (
            (data, 'https://wrong.example' + HOOK),
            ({**data, 'AccountSid': 'AC' + '9' * 32}, PUBLIC_URL),
            ({**data, 'To': 'whatsapp:+966500000003'}, PUBLIC_URL),
        )
        for form, url in wrong:
            with self.subTest(form=form, url=url):
                self.assertError(self.post(form, url), 403, 'forbidden')
        self.assertFalse(self.events())

    # The number-ownership decision table: (row, Twilio (state, connection), Meta (state, connection, confirmed number),
    # expected (Twilio sends, Meta sends, Twilio takes the customer message, Meta keeps the customer message,
    # Twilio takes a status, Meta takes a status, stored copies of one customer message sent through both)).
    # Row 12's Meta send is not asserted: a Meta channel with no confirmed number cannot be ranked against Twilio.
    # Row 15's copies are not asserted: the live Meta channel keeps its messages and the draft Twilio holder, which
    # cannot see that unranked Meta channel, still stores a copy Twilio sends to it.
    OWNERSHIP_TABLE = (
        ('1 twilio connected alone', ('connected', 'connected'), ('disabled', 'connected', False), (1, 0, 1, 0, 1, 0, 1)),
        ('1 twilio errored alone', ('error', 'connected'), ('disabled', 'connected', False), (1, 0, 1, 0, 1, 0, 1)),
        ('1 meta connected alone', ('disabled', 'connected'), ('connected', 'connected', True), (0, 1, 0, 1, 0, 1, 1)),
        ('1 meta errored alone', ('disabled', 'connected'), ('error', 'connected', True), (0, 1, 0, 1, 0, 1, 1)),
        ('2 twilio on an errored account', ('connected', 'error'), ('disabled', 'connected', False), (1, 0, 1, 0, 1, 0, 1)),
        ('2 meta on an errored account', ('disabled', 'connected'), ('error', 'error', True), (0, 1, 0, 1, 0, 1, 1)),
        ('3 twilio on a disabled account', ('connected', 'disabled'), ('disabled', 'connected', False), (0, 0, 0, 0, 0, 0, 0)),
        ('3 meta on a disabled account', ('disabled', 'connected'), ('connected', 'disabled', True), (0, 0, 0, 0, 0, 0, 0)),
        ('4 twilio draft alone', ('draft', 'connected'), ('disabled', 'connected', False), (0, 0, 1, 0, 1, 0, 1)),
        ('4 meta draft alone', ('disabled', 'connected'), ('draft', 'connected', False), (0, 0, 0, 1, 0, 1, 1)),
        ('5 twilio connected, meta errored', ('connected', 'connected'), ('error', 'connected', True), (1, 0, 1, 0, 1, 1, 1)),
        ('5 both errored', ('error', 'connected'), ('error', 'connected', True), (1, 0, 1, 0, 1, 1, 1)),
        ('5 twilio on an errored account', ('connected', 'error'), ('error', 'connected', True), (1, 0, 1, 0, 1, 1, 1)),
        ('6 connected twilio on a disabled account', ('connected', 'disabled'), ('error', 'connected', True), (0, 1, 0, 1, 0, 1, 1)),
        ('6 errored twilio on a disabled account', ('error', 'disabled'), ('connected', 'connected', True), (0, 1, 0, 1, 0, 1, 1)),
        ('7 meta connected, twilio errored', ('error', 'connected'), ('connected', 'connected', True), (0, 1, 0, 1, 1, 1, 1)),
        ('8 connected meta on a disabled account', ('error', 'connected'), ('connected', 'disabled', True), (1, 0, 1, 0, 1, 0, 1)),
        ('9 errored meta on a disabled account', ('error', 'connected'), ('error', 'disabled', True), (1, 0, 1, 0, 1, 0, 1)),
        ('10 twilio draft, meta connected', ('draft', 'connected'), ('connected', 'connected', True), (0, 1, 0, 1, 1, 1, 1)),
        ('10 twilio draft, meta errored', ('draft', 'connected'), ('error', 'connected', True), (0, 1, 0, 1, 1, 1, 1)),
        ('11 twilio connected, meta draft', ('connected', 'connected'), ('draft', 'connected', False), (1, 0, 1, 0, 1, 1, 1)),
        ('12 twilio errored, meta errored without a number', ('error', 'connected'), ('error', 'connected', False),
         (1, None, 1, 0, 1, 1, 1)),
        ('14 both draft', ('draft', 'connected'), ('draft', 'connected', False), (0, 0, 1, 0, 1, 1, 1)),
        ('15 twilio draft, meta errored without a number', ('draft', 'connected'), ('error', 'connected', False),
         (0, 1, 1, 1, 1, 1, None)),
    )

    def set_row(self, twilio_state, meta_state):
        (self.twilio_channel | self.channel).write({'state': 'disabled'})
        (self.twilio_channel | self.channel).connection_id.write({'state': 'connected'})
        self.env.flush_all()  # the previous row's connected channel leaves before this row's one takes the number
        state, connection = twilio_state
        self.twilio_channel.write({'state': state})
        self.twilio_channel.connection_id.state = connection
        state, connection, confirmed = meta_state
        self.channel.write({'state': state, 'display_phone_number': SENDER[1:] if confirmed else False})
        self.channel.connection_id.state = connection

    def test_number_ownership_follows_the_decision_table(self):
        Event = self.env['liwan.inbox.event']
        for number, (row, twilio_state, meta_state, expected) in enumerate(self.OWNERSHIP_TABLE, start=20):
            with self.subTest(row=row):
                self.set_row(twilio_state, meta_state)
                twilio_send, meta_send, twilio_message, meta_message, twilio_status, meta_status, copies = expected
                self.assertEqual(self.twilio_channel._liwan_route().send, bool(twilio_send))
                if meta_send is not None:
                    self.assertEqual(self.channel._liwan_route().send, bool(meta_send))
                self.assertEqual(self.channel._liwan_route().statuses, bool(meta_status))

                wamid, sid = f'wamid.TABLE{number}', f'SM{number:032d}'
                delivery = wa.inbound_text(provider_id=wamid)
                delivery['entry'][0]['changes'][0]['value']['metadata']['display_phone_number'] = SENDER
                raw = wa.body_of(delivery)
                meta = self.url_open(HOOK, data=raw, method='POST', headers={
                    'Content-Type': 'application/json', 'X-Hub-Signature-256': wa.sign(raw),
                })
                stored = Event.search([('channel_id', '=', self.channel.id), ('dedupe_key', '=', Event._liwan_dedupe_key(self.channel, raw))])
                self.assertEqual(meta.status_code == 200 and stored.payload.encode() == raw, bool(meta_message))
                inbound = self.post({**INBOUND, 'MessageSid': sid, 'Body': 'مرحبا', 'SmsStatus': 'received'})
                self.assertEqual(inbound.status_code, 200 if twilio_message else 403)
                status = self.post({
                    **INBOUND, 'MessageSid': f'SM{number + 500:032d}', 'From': 'whatsapp:' + SENDER,
                    'To': 'whatsapp:' + CUSTOMER, 'MessageStatus': 'delivered',
                })
                self.assertEqual(status.status_code, 200 if twilio_status else 403)
                self.process_pending_events()
                if copies is not None:
                    self.assertEqual(len(self.customer_message_copies(wamid, sid)), copies)

    def test_two_meta_channels_of_one_number_send_through_the_lower_id(self):
        """Row 13: a number registered again under a new Meta phone id, both channels in error."""
        self.twilio_channel.state = 'disabled'
        self.channel.write({'state': 'error', 'display_phone_number': SENDER[1:]})
        again = self.make_channel(phone_id='100000000013', display_phone_number=SENDER[1:])
        again.state = 'error'
        self.assertEqual((self.channel._liwan_route().send, again._liwan_route().send), (True, False))
        self.assertEqual((self.channel._liwan_route().statuses, again._liwan_route().statuses), (True, True))
        self.assertEqual(self.env['liwan.inbox.channel']._liwan_number_owners([SENDER[1:]]), {SENDER[1:]: self.channel})

    def test_a_disabled_channel_and_a_bad_signature_are_refused(self):
        inbound = {**INBOUND, 'Body': 'مرحبا', 'SmsStatus': 'received'}
        status = {**INBOUND, 'From': 'whatsapp:' + SENDER, 'To': 'whatsapp:' + CUSTOMER, 'MessageStatus': 'read'}
        self.twilio_channel.state = 'disabled'
        self.assertError(self.post(inbound), 403, 'forbidden')
        self.assertError(self.post(status), 403, 'forbidden')
        for state in ('error', 'connected'):
            self.twilio_channel.state = state
            for signed in ({'X-Twilio-Signature': 'forged'}, {}):
                with self.subTest(state=state, signature=signed):
                    refused = self.url_open(HOOK, data=urlencode(inbound), method='POST', headers={
                        'Content-Type': 'application/x-www-form-urlencoded', **signed,
                    })
                    self.assertError(refused, 403, 'forbidden')
        self.assertFalse(self.events())

    def test_reordered_form_replay_creates_one_message_and_empty_twiml(self):
        form = {**INBOUND, 'Body': 'مرحبا', 'ProfileName': 'عميل', 'SmsStatus': 'received'}
        for data in (form, list(reversed(form.items()))):
            response = self.post(data)
            self.assertEqual((response.status_code, response.text), (200, '<Response/>'))
            self.assertTrue(response.headers['Content-Type'].startswith('application/xml'))
        event = self.events()
        self.assertEqual(len(event), 1)
        event._liwan_process()
        message = self.env['liwan.inbox.message'].search([('provider_message_id', '=', MESSAGE)])
        self.assertEqual((message.body, message.conversation_id.channel_id), ('مرحبا', self.twilio_channel))

    def test_a_received_file_is_fetched_from_its_kept_url_and_declared_type(self):
        url = f'{client.API_BASE}/Accounts/{ACCOUNT}/Messages/{MESSAGE}/Media/{MEDIA}'
        # Plain text has no signature, so only the type Twilio declared tells the file apart.
        self.assertEqual(self.post({
            **INBOUND, 'NumMedia': '1', 'MediaUrl0': url, 'MediaContentType0': 'text/plain', 'SmsStatus': 'received',
        }).status_code, 200)
        self.events()._liwan_process()
        message = self.env['liwan.inbox.message'].search([('provider_message_id', '=', MESSAGE)])
        self.assertEqual((message.kind, message.media_id, message.media_mimetype), ('document', url, 'text/plain'))
        down = requests.ReadTimeout('too late')
        answer = Mock(status_code=200, headers={}, **{'iter_content.return_value': [b'hello there']})
        with patch.object(media_download.requests, 'get', side_effect=[down, answer]) as get:
            fetch_when_due(self.env, message)
            self.assertEqual((message.media_fetch_attempts, message.error), (1, False))
            fetch_when_due(self.env, message)
        self.assertEqual(get.call_args.args[0], url)
        self.assertEqual((files_of(message).raw, files_of(message).mimetype), (b'hello there', 'text/plain'))

    def test_a_refused_file_waits_only_when_twilio_refuses_the_account_itself(self):
        url = f'{client.API_BASE}/Accounts/{ACCOUNT}/Messages/{MESSAGE}/Media/{MEDIA}'
        self.post({**INBOUND, 'NumMedia': '1', 'MediaUrl0': url, 'MediaContentType0': 'text/plain', 'SmsStatus': 'received'})
        self.events()._liwan_process()
        message = self.env['liwan.inbox.message'].search([('provider_message_id', '=', MESSAGE)])
        outage = integration_errors.ProviderError('down', False, unconfirmed=True)
        revoked = integration_errors.ProviderError('Authenticate', False, 20003)
        for probe, attempts, waits, error in (
            ({'side_effect': revoked}, 0, True, False), ({'side_effect': outage}, 1, True, False),
            ({'return_value': 'Liwan'}, 0, False, 'media download refused: HTTP 404'),
        ):
            with patch.object(media_download.requests, 'get', return_value=Mock(status_code=404, headers={})), \
                    patch.object(client, 'probe', **probe):
                fetch_when_due(self.env, message)
            self.assertEqual((message.media_fetch_attempts, bool(message.media_fetch_next_at), message.error), (attempts, waits, error))

    def test_status_is_scoped_to_the_authenticated_channel_and_monotonic(self):
        Message = self.env['liwan.inbox.message']
        meta_message = Message._liwan_queue_free_form(self.make_conversation(), {'kind': 'text', 'body': 'Meta'})
        meta_message.write({'provider_message_id': MESSAGE, 'delivery_state': 'sent'})
        data = {**INBOUND, 'From': 'whatsapp:' + SENDER, 'To': 'whatsapp:' + CUSTOMER,
                'MessageStatus': 'delivered'}
        self.assertEqual(self.post(data).status_code, 200)
        self.events()._liwan_process()
        self.assertEqual(meta_message.delivery_state, 'sent')
        sid = 'SM' + '5' * 32
        twilio_message = Message._liwan_queue_free_form(
            self.make_conversation(self.twilio_channel), {'kind': 'text', 'body': 'Twilio'},
        )
        twilio_message.write({'provider_message_id': sid, 'delivery_state': 'sent'})
        for status in ('read', 'delivered', 'failed'):
            self.assertEqual(self.post({**data, 'MessageSid': sid, 'MessageStatus': status}).status_code, 200)
            self.events().filtered(lambda event: event.state == 'pending')._liwan_process()
        self.assertEqual(twilio_message.delivery_state, 'read')

    def post_meta(self, raw):
        response = self.url_open(HOOK, data=raw, method='POST', headers={
            'Content-Type': 'application/json', 'X-Hub-Signature-256': wa.sign(raw),
        })
        self.assertEqual((response.status_code, response.text), (200, 'ok'))

    def pending_meta_event(self):
        return self.env['liwan.inbox.event'].search([
            ('channel_id', '=', self.channel.id), ('state', '=', 'pending'),
        ])

    def process_meta(self, payload):
        self.post_meta(wa.body_of(payload))
        event = self.pending_meta_event()
        event._liwan_process()
        self.assertEqual(event.state, 'done')

    def test_an_unknown_status_sid_is_ignored_unless_a_send_that_could_be_it_is_in_flight(self):
        Message = self.env['liwan.inbox.message']
        sid = 'SM' + '7' * 32
        arrived = fields.Datetime.now()
        update = whatsapp.StatusUpdate(sid, 'delivered', arrived, None)
        self.assertFalse(Message._liwan_apply_status(update, channel=self.twilio_channel))
        sending = Message._liwan_queue_free_form(self.make_conversation(self.twilio_channel), {'kind': 'text', 'body': 'x'})
        sending.write({'send_token': 'token', 'send_started_at': arrived + timedelta(seconds=30)})
        self.assertFalse(Message._liwan_apply_status(update, channel=self.twilio_channel), 'a send that began later cannot be it')
        sending.send_started_at = arrived - timedelta(seconds=30)
        with self.assertRaises(UserError):
            Message._liwan_apply_status(update, channel=self.twilio_channel)
        sending.write({'send_token': False, 'send_started_at': False, 'provider_message_id': sid, 'delivery_state': 'sent'})
        self.assertEqual(Message._liwan_apply_status(update, channel=self.twilio_channel), sending)
        self.assertEqual(sending.delivery_state, 'delivered')

    def test_a_twilio_channel_whose_health_check_failed_still_sends(self):
        Message = self.env['liwan.inbox.message']
        message = Message._liwan_queue_free_form(self.make_conversation(self.twilio_channel), {'kind': 'text', 'body': 'x'})
        self.twilio_channel.state = 'error'
        queued = Message._liwan_queue_free_form(self.make_conversation(self.twilio_channel), {'kind': 'text', 'body': 'y'})
        sids = ['SM' + '8' * 32, 'SM' + '9' * 32]
        with patch.object(client, 'call', side_effect=[{'sid': sid, 'status': 'queued'} for sid in sids]):
            Message._liwan_run_outbox()
        self.assertEqual((message.delivery_state, queued.delivery_state), ('sent', 'sent'))
        self.assertEqual(set((message | queued).mapped('provider_message_id')), set(sids))

    def process_pending_events(self):
        for event in self.env['liwan.inbox.event'].search([('state', '=', 'pending')]):
            event._liwan_process()

    def customer_message_copies(self, *provider_ids):
        return self.env['liwan.inbox.message'].search([('provider_message_id', 'in', provider_ids), ('direction', '=', 'in')])

    def deliver_both(self, number, *, meta_first):
        """One customer message arriving through Meta and through Twilio; returns its stored copies."""
        wamid, sid = f'wamid.COPY{number}', f'SM{number:032d}'
        delivery = wa.inbound_text(provider_id=wamid)
        delivery['entry'][0]['changes'][0]['value']['metadata']['display_phone_number'] = SENDER
        deliveries = [
            lambda: self.post_meta(wa.body_of(delivery)),
            lambda: self.post({**INBOUND, 'MessageSid': sid, 'Body': 'مرحبا', 'SmsStatus': 'received'}),
        ]
        for deliver in (deliveries if meta_first else deliveries[::-1]):
            deliver()
        self.process_pending_events()
        return self.customer_message_copies(wamid, sid), sid

    def test_one_copy_of_a_customer_message_is_stored_when_twilio_is_errored_next_to_an_idle_meta_channel(self):
        self.twilio_channel.state = 'error'
        number = 0
        for meta_state in ('draft', 'error'):
            for meta_first in (True, False):
                number += 1
                with self.subTest(meta_state=meta_state, meta_first=meta_first):
                    self.channel.state = meta_state
                    copies, sid = self.deliver_both(number, meta_first=meta_first)
                    self.assertEqual(copies.mapped('provider_message_id'), [sid], 'the Twilio channel owns the number')

    def test_a_connected_twilio_channel_still_owns_the_number_and_a_draft_one_leaves_the_meta_copy(self):
        self.channel.state = 'draft'
        copies, sid = self.deliver_both(5, meta_first=True)
        self.assertEqual(copies.mapped('provider_message_id'), [sid])
        self.twilio_channel.state = 'draft'
        self.channel.write({'state': 'connected', 'display_phone_number': SENDER[1:]})
        for meta_first in (True, False):
            with self.subTest(meta_first=meta_first):
                number = 6 if meta_first else 7
                wamid = f'wamid.COPY{number}'
                delivery = wa.inbound_text(provider_id=wamid)
                delivery['entry'][0]['changes'][0]['value']['metadata']['display_phone_number'] = SENDER
                self.post_meta(wa.body_of(delivery))
                refused = self.post({**INBOUND, 'MessageSid': f'SM{number:032d}', 'Body': 'مرحبا', 'SmsStatus': 'received'})
                self.assertError(refused, 403, 'forbidden')
                self.process_pending_events()
                self.assertEqual(self.customer_message_copies(wamid).mapped('provider_message_id'), [wamid])

    def test_a_connected_meta_channel_keeps_the_number_from_an_errored_twilio_channel(self):
        self.twilio_channel.state = 'error'
        self.channel.display_phone_number = SENDER[1:]
        for meta_first in (True, False):
            with self.subTest(meta_first=meta_first):
                number = 8 if meta_first else 9
                wamid = f'wamid.COPY{number}'
                delivery = wa.inbound_text(provider_id=wamid)
                delivery['entry'][0]['changes'][0]['value']['metadata']['display_phone_number'] = SENDER
                self.post_meta(wa.body_of(delivery))
                refused = self.post({**INBOUND, 'MessageSid': f'SM{number:032d}', 'Body': 'مرحبا', 'SmsStatus': 'received'})
                self.assertError(refused, 403, 'forbidden')
                self.process_pending_events()
                self.assertEqual(self.customer_message_copies(wamid).mapped('provider_message_id'), [wamid])

    def test_an_errored_twilio_channel_alone_sends_and_receives_for_a_number_an_errored_meta_channel_shares(self):
        Message = self.env['liwan.inbox.message']
        meta_conversation = self.make_conversation()
        old = Message._liwan_queue_free_form(meta_conversation, {'kind': 'text', 'body': 'queued before the error'})
        self.twilio_channel.state = 'error'
        self.channel.write({'state': 'error', 'display_phone_number': SENDER[1:]})

        self.assertEqual((self.twilio_channel._liwan_route().send, self.channel._liwan_route().send), (True, False))
        with self.assertRaises(LiwanAccessRule):
            Message._liwan_queue_free_form(meta_conversation, {'kind': 'text', 'body': 'reply'})
        with patch.object(whatsapp, 'send_text') as send_text:
            Message._liwan_run_outbox()
        send_text.assert_not_called()
        self.assertEqual(old.delivery_state, 'failed')
        for number, meta_first in ((10, True), (11, False)):
            with self.subTest(meta_first=meta_first):
                copies, sid = self.deliver_both(number, meta_first=meta_first)
                self.assertEqual(copies.mapped('provider_message_id'), [sid])

    def test_an_errored_meta_channel_cannot_send_next_to_a_connected_twilio_channel_with_its_number(self):
        self.channel.write({'state': 'error', 'display_phone_number': SENDER[1:]})
        self.assertEqual((self.twilio_channel._liwan_route().send, self.channel._liwan_route().send), (True, False))
        with self.assertRaises(LiwanAccessRule):
            self.env['liwan.inbox.message']._liwan_queue_free_form(self.make_conversation(), {'kind': 'text', 'body': 'reply'})

    def test_an_errored_twilio_channel_still_hands_its_number_to_a_connected_meta_channel(self):
        self.twilio_channel.state = 'error'
        self.channel.display_phone_number = SENDER[1:]
        self.assertEqual((self.twilio_channel._liwan_route().send, self.channel._liwan_route().send), (False, True))
        with self.assertRaises(LiwanAccessRule):
            self.env['liwan.inbox.message']._liwan_queue_free_form(
                self.make_conversation(self.twilio_channel), {'kind': 'text', 'body': 'reply'},
            )
        self.env['liwan.inbox.message']._liwan_queue_free_form(self.make_conversation(), {'kind': 'text', 'body': 'reply'})

    def test_connected_twilio_suppresses_conflicting_meta_messages_and_reactions_only(self):
        Message = self.env['liwan.inbox.message']
        outgoing = Message._liwan_queue_free_form(self.make_conversation(), {'kind': 'text', 'body': 'Meta'})
        outgoing.write({'provider_message_id': 'wamid.OUT', 'delivery_state': 'sent'})
        self.channel.write({'state': 'error', 'display_phone_number': '+966 (500) 000-001'})
        payload = wa.inbound_text(provider_id='wamid.DUPLICATE')
        value = payload['entry'][0]['changes'][0]['value']
        reaction = wa.inbound_message('reaction', {'message_id': 'wamid.OUT', 'emoji': '👍'})
        value['messages'] += reaction['entry'][0]['changes'][0]['value']['messages']
        value['statuses'] = wa.status('wamid.OUT', 'delivered')['entry'][0]['changes'][0]['value']['statuses']

        self.process_meta(payload)

        self.assertFalse(Message.search([('provider_message_id', '=', 'wamid.DUPLICATE')]))
        self.assertFalse(outgoing.customer_reaction)
        self.assertEqual(outgoing.delivery_state, 'delivered')

    def test_signed_meta_display_number_detects_conflict_before_health_has_populated_it(self):
        self.channel.write({'state': 'draft', 'display_phone_number': False})
        conflicted = wa.inbound_text(provider_id='wamid.DUPLICATE')
        conflicted['entry'][0]['changes'][0]['value']['metadata']['display_phone_number'] = SENDER
        unrelated = wa.inbound_text(provider_id='wamid.KEEP')
        unrelated['entry'][0]['changes'][0]['value']['metadata']['display_phone_number'] = '+966500000004'

        self.process_meta(conflicted)
        self.process_meta(unrelated)

        Message = self.env['liwan.inbox.message']
        self.assertFalse(Message.search([('provider_message_id', '=', 'wamid.DUPLICATE')]))
        self.assertTrue(Message.search([('provider_message_id', '=', 'wamid.KEEP')]))
        self.twilio_channel.state = 'disabled'
        ordinary = wa.inbound_text(provider_id='wamid.AFTER_DISABLE')
        ordinary['entry'][0]['changes'][0]['value']['metadata']['display_phone_number'] = SENDER
        self.process_meta(ordinary)
        self.assertTrue(Message.search([('provider_message_id', '=', 'wamid.AFTER_DISABLE')]))

    def test_meta_event_uses_twilio_ownership_when_the_webhook_was_accepted(self):
        self.channel.state = 'draft'
        Event = self.env['liwan.inbox.event']
        Message = self.env['liwan.inbox.message']
        for before, after, should_ingest, sid in (
            ('disabled', 'connected', True, 'wamid.BEFORE_ACTIVATION'),
            ('connected', 'disabled', False, 'wamid.BEFORE_DISABLE'),
        ):
            with self.subTest(twilio_state_at_receipt=before):
                self.twilio_channel.state = before
                delivery = wa.inbound_text(provider_id=sid)
                delivery['entry'][0]['changes'][0]['value']['metadata']['display_phone_number'] = SENDER
                raw = wa.body_of(delivery)
                self.post_meta(raw)
                event = self.pending_meta_event()
                self.assertEqual(len(event), 1)
                self.assertEqual(event.dedupe_key, Event._liwan_dedupe_key(self.channel, raw))
                self.assertEqual(event.payload.encode() == raw, should_ingest)

                self.twilio_channel.state = after
                self.post_meta(raw)
                self.assertEqual(self.pending_meta_event(), event)
                event._liwan_process()
                self.assertEqual(event.state, 'done')
                self.assertEqual(bool(Message.search([('provider_message_id', '=', sid)])), should_ingest)

    def test_meta_handoff_rejects_replies_and_settles_queued_messages_without_sending(self):
        Message = self.env['liwan.inbox.message']
        self.twilio_channel.state = 'disabled'
        self.channel.display_phone_number = SENDER[1:]
        conversation = self.make_conversation()
        template = self.make_template()
        attachment = self.env['ir.attachment'].create({
            'name': 'sample.pdf', 'mimetype': 'application/pdf', 'type': 'binary', 'raw': b'%PDF-1.4\nsample',
            'company_id': conversation.company_id.id, 'res_model': conversation._name, 'res_id': conversation.id,
        })
        queued = (
            Message._liwan_queue_free_form(conversation, {'kind': 'text', 'body': 'old text'})
            | Message._liwan_queue_template(conversation, template)
            | Message._liwan_queue_free_form(conversation, {'kind': 'document', 'body': '[document]'}, attachment=attachment)
        )

        self.channel.state = 'error'
        self.env.flush_all()  # the connected Meta channel lets the number go before Twilio connects to it
        self.twilio_channel.state = 'connected'
        for state in ('error', 'draft'):
            self.channel.state = state
            with self.subTest(state=state):
                with self.assertRaises(LiwanAccessRule) as raised:
                    Message._liwan_queue_free_form(conversation, {'kind': 'text', 'body': 'after handoff'})
                self.assertEqual(raised.exception.details['reason'], 'inbox_channel_not_connected')
                with self.assertRaises(LiwanAccessRule):
                    Message._liwan_queue_template(conversation, template)
        self.channel.state = 'error'

        separate = self.make_conversation(self.make_channel(phone_id='100000000009', display_phone_number='966500000009'))
        control = Message._liwan_queue_free_form(separate, {'kind': 'text', 'body': 'independent Meta line'})
        with (
            patch.object(whatsapp, 'send_text', return_value='wamid.CONTROL') as send_text,
            patch.object(whatsapp, 'send_template') as send_template,
            patch.object(whatsapp, 'upload_media') as upload_media,
            patch.object(whatsapp, 'send_media') as send_media,
            patch.object(twilio, 'send') as twilio_send,
        ):
            Message._liwan_run_outbox()

        self.assertEqual(set(queued.mapped('delivery_state')), {'failed'})
        self.assertEqual(set(queued.mapped('error')), {'The channel is not connected.'})
        self.assertFalse(any(queued.mapped('provider_message_id')))
        send_text.assert_called_once()
        self.assertEqual(send_text.call_args.args[2], 'independent Meta line')
        self.assertEqual((control.delivery_state, control.provider_message_id), ('sent', 'wamid.CONTROL'))
        send_template.assert_not_called()
        upload_media.assert_not_called()
        send_media.assert_not_called()
        twilio_send.assert_not_called()

    def test_meta_handoff_drops_pending_typing_receipt_and_reaction(self):
        self.twilio_channel.state = 'disabled'
        self.channel.display_phone_number = SENDER[1:]
        conversation = self.make_conversation()
        inbound = conversation.message_ids
        inbound.provider_message_id = 'wamid.BEFORE_HANDOFF'
        inbound._liwan_request_read_receipt()
        inbound._liwan_react('👍')
        conversation._liwan_request_typing()
        self.assertEqual((inbound.read_receipt, inbound.agent_reaction_pending, conversation.typing_pending), ('pending', True, True))

        self.channel.state = 'error'
        self.env.flush_all()  # the connected Meta channel lets the number go before Twilio connects to it
        self.twilio_channel.state = 'connected'
        with patch.object(whatsapp, 'mark_read') as read, patch.object(whatsapp, 'send_reaction') as react:
            self.env['liwan.inbox.message']._liwan_run_outbox()
        read.assert_not_called()
        react.assert_not_called()
        self.assertEqual((inbound.read_receipt, inbound.agent_reaction_pending, conversation.typing_pending), ('failed', False, False))
        inbound.read_receipt = False
        inbound._liwan_request_read_receipt()
        self.assertFalse(inbound.read_receipt)
        with self.assertRaises(LiwanAccessRule):
            inbound._liwan_react('👍')

    def test_disconnected_twilio_refuses_staff_automation_and_campaign_queueing(self):
        Message = self.env['liwan.inbox.message']
        conversation = self.make_conversation(self.twilio_channel)
        template = self.make_template(channel=self.twilio_channel, provider_template_id=CONTENT)
        self.twilio_channel.state = 'draft'

        for enqueue in (
            lambda: Message._liwan_queue_free_form(conversation, {'kind': 'text', 'body': 'reply'}),
            lambda: Message._liwan_queue_automated(conversation, {'body': 'automatic'}),
            lambda: Message._liwan_queue_template(conversation, template, extra={'automated': True}, wake=False),
        ):
            with self.assertRaises(LiwanAccessRule) as raised:
                enqueue()
            self.assertEqual(raised.exception.details['reason'], 'inbox_channel_not_connected')
        self.assertFalse(conversation.message_ids.filtered(lambda message: message.direction == 'out'))

    def test_outbox_refuses_text_and_typing_after_twilio_loses_readiness(self):
        Message = self.env['liwan.inbox.message']
        conversation = self.make_conversation(self.twilio_channel)
        queued = Message._liwan_queue_free_form(conversation, {'kind': 'text', 'body': 'Before health failure'})
        typing_thread = self.make_conversation(self.twilio_channel)
        inbound = typing_thread.message_ids
        inbound.provider_message_id = 'SM' + '6' * 32
        typing_thread.write({'typing_pending': True, 'typing_requested_at': fields.Datetime.now()})

        self.twilio_channel.state = 'draft'
        with (
            patch.object(twilio, 'send') as send,
            patch.object(twilio, 'send_typing') as typing,
            patch.object(whatsapp, 'send_text') as graph,
            patch.object(whatsapp, 'mark_read') as graph_read,
        ):
            Message._liwan_run_outbox()
        send.assert_not_called()
        typing.assert_not_called()
        graph.assert_not_called()
        graph_read.assert_not_called()
        self.assertEqual(queued.delivery_state, 'failed')
        self.assertFalse(queued.provider_message_id or typing_thread.typing_pending or inbound.read_receipt)

    def test_outbox_sends_twilio_text_without_using_meta(self):
        Message = self.env['liwan.inbox.message']
        conversation = self.make_conversation(self.twilio_channel)
        message = Message._liwan_queue_free_form(conversation, {'kind': 'text', 'body': 'رد'})
        with patch.object(client, 'call', return_value={'sid': MESSAGE, 'status': 'queued'}) as call:
            Message._liwan_run_outbox()
        self.assertEqual((message.delivery_state, message.provider_message_id), ('sent', MESSAGE))
        self.assertEqual(call.call_args.args[:2], ('POST', client.account_url(ACCOUNT, '/Messages')))
        self.assertEqual(call.call_args.kwargs['data'], {
            'To': 'whatsapp:+' + conversation.identity_id.address, 'From': 'whatsapp:' + SENDER,
            'Body': 'رد', 'StatusCallback': PUBLIC_URL,
        })
