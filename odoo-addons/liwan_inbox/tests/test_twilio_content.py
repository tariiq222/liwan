# Part of Odoo. See LICENSE file for full copyright and licensing details.
import json
from unittest.mock import patch

from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .common import LiwanInboxCase
from odoo.addons.liwan_inbox.adapters import twilio_content, twilio_sender, whatsapp
from odoo.addons.liwan_inbox.controllers.reply_parsing import (
    parse_commerce,
    parse_interactive,
)

SID = 'AC' + 'c' * 32
CONTENT_SID = 'HX' + 'b' * 32
NUMBER = '+966501234568'
FLOW_ID = '270000000001'


@tagged('post_install', '-at_install', 'liwan')
class TestTwilioContent(LiwanInboxCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        account = cls.env['liwan.integration.connection'].create({
            'provider': 'twilio', 'external_id': SID, 'state': 'connected',
        })
        account._liwan_store_secrets({'auth_token': 'twilio-content-test-auth-token'})
        with (
            patch.object(twilio_sender, 'find_sender', return_value={'status': 'ONLINE'}),
            patch.object(whatsapp, 'account_phone_number', return_value=NUMBER),
        ):
            cls.twilio_channel = cls.env['liwan.inbox.channel'].create({
                'name': 'Twilio interactive sender', 'connection_id': account.id, 'phone_number_id': NUMBER,
                'state': 'connected', 'meta_connection_id': cls.channel.connection_id.id,
                'meta_phone_number_id': '400000000001',
            })

    def test_quick_reply_content_reuses_shape_and_keeps_customer_values_out_of_template(self):
        values = parse_interactive({
            'type': 'buttons', 'body': 'Hello first customer', 'header': None, 'footer': None,
            'buttons': [{'id': 'first-choice', 'title': 'Yes please'}],
        })
        conversation = self.make_conversation(channel=self.twilio_channel)
        Message = self.env['liwan.inbox.message']
        first = Message._liwan_queue_free_form(conversation, values)
        second = Message._liwan_queue_free_form(conversation, {**values, 'body': 'Hello second customer'})
        remote = {}

        def twilio_response(method, url, access, account, **options):
            if method == 'GET':
                return {'contents': [remote.copy()] if remote else [], 'meta': {'next_page_url': None}}
            create = options['json']
            self.assertNotIn('first customer', json.dumps(create))
            self.assertNotIn('first-choice', json.dumps(create))
            remote.update(create, sid=CONTENT_SID, account_sid=account)
            return remote

        with patch.object(twilio_content, 'call', side_effect=twilio_response) as call:
            sid, variables = first._liwan_twilio_content()
            self.assertEqual((sid, variables), (CONTENT_SID, {'1': values['body'], '2': 'Yes please', '3': 'first-choice'}))
            self.assertEqual(second._liwan_twilio_content()[0], sid)
        self.assertEqual([args.args[0] for args in call.call_args_list], ['GET', 'POST', 'GET'])

    def test_flow_keeps_first_screen_and_only_sends_the_token_as_a_variable(self):
        flow = self.env['liwan.inbox.flow'].create({
            'name': 'Twilio contact form', 'channel_id': self.twilio_channel.id, 'status': 'published',
            'provider_flow_id': FLOW_ID, 'meta_business_account_id': self.channel.connection_id.external_id,
            'screen_ids': [(0, 0, {'title': 'Your name', 'footer_label': 'Submit'})],
        })
        conversation = self.make_conversation(channel=self.twilio_channel)
        message = self.env['liwan.inbox.message']._liwan_queue_free_form(conversation, {
            'kind': 'interactive', 'interactive_type': 'flow', 'body': 'Open this form', 'flow_id': flow.id,
            'flow_cta': 'Open form',
        })
        with patch.object(twilio_content, 'content_sid', return_value=CONTENT_SID) as create:
            sid, variables = message._liwan_twilio_content()
        payload = create.call_args.args[1]
        content = payload['types']['whatsapp/flows']
        self.assertEqual((sid, content['flow_first_page_id']), (CONTENT_SID, flow.screen_ids.key))
        key = content['flow_token'].removeprefix('{{').removesuffix('}}')
        self.assertEqual(variables[key], message.flow_token)
        self.assertNotIn(message.flow_token, json.dumps(payload))

        other = self.make_connection('298000000001')
        with (
            patch.object(twilio_sender, 'find_sender', return_value={'status': 'ONLINE'}),
            patch.object(whatsapp, 'account_phone_number', return_value=NUMBER),
        ):
            self.twilio_channel.write({'meta_connection_id': other.id, 'meta_phone_number_id': '400000000002'})
        self.assertFalse(flow.sendable)
        with patch.object(whatsapp, 'deprecate_flow') as deprecate, self.assertRaises(ValidationError):
            flow._liwan_deprecate_remote()
        deprecate.assert_not_called()
        with patch.object(twilio_content, 'content_sid') as prepare, self.assertRaises(ValidationError):
            message._liwan_twilio_content()
        prepare.assert_not_called()
        self.assertEqual(flow.meta_business_account_id, self.channel.connection_id.external_id)

    def test_unsupported_interactive_options_fail_before_queue(self):
        conversation = self.make_conversation(channel=self.twilio_channel)
        values = parse_interactive({
            'type': 'cta_url', 'body': 'Open this', 'header': None, 'footer': None,
            'display_text': 'Custom title', 'url': 'https://example.test/private-page',
        })
        with self.assertRaises(ValidationError):
            self.env['liwan.inbox.message']._liwan_queue_free_form(conversation, values)
        self.assertFalse(conversation.message_ids.filtered(lambda message: message.direction == 'out'))

    def test_catalog_uses_sku_ids_and_the_documented_products_variable(self):
        values = parse_commerce({
            'type': 'product_list', 'header': 'Menu', 'body': 'Available items', 'footer': None,
            'sections': [{'title': 'Products', 'product_retailer_ids': ['sku-1', 'sku-2']}],
        })
        values['catalog_id'] = '190000000001'
        payload, variables = twilio_content.build(values, [command[2] for command in values['option_ids']])
        self.assertEqual(payload['types']['twilio/catalog']['dynamic_items'], '{{products}}')
        self.assertEqual(json.loads(variables['products']), [
            {'id': 'sku-1', 'section_title': 'Products'}, {'id': 'sku-2', 'section_title': 'Products'},
        ])
