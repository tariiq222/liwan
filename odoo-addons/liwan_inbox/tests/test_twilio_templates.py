# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest.mock import patch

from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import LiwanInboxCase
from odoo.addons.liwan_inbox.adapters import twilio_sender, twilio_templates
from odoo.addons.liwan_inbox.adapters.errors import ProviderError

ACCOUNT = 'AC' + 'a' * 32
CONTENT = 'HX' + 'b' * 32
ACCESS = {'external_id': ACCOUNT, 'auth_token': 'test-token'}
TEMPLATE = {
    'sid': CONTENT,
    'account_sid': ACCOUNT,
    'language': 'ar',
    'friendly_name': 'ready',
    'types': {'twilio/text': {'body': 'Order {{1}} is ready.'}},
    'variables': {'1': 'ABC'},
    'approval_requests': {'whatsapp': {'name': 'ready', 'status': 'approved', 'category': 'utility'}},
}


@tagged('post_install', '-at_install', 'liwan')
class TestTwilioTemplates(LiwanInboxCase):

    def test_pagination_is_complete_and_bound_to_content_api(self):
        url = f'{twilio_templates.LIST_URL}?PageToken=next'
        with patch.object(twilio_templates, '_call', side_effect=[
            {'contents': [], 'meta': {'next_page_url': url}},
            {'contents': [TEMPLATE], 'meta': {'next_page_url': None}},
        ]) as call:
            self.assertEqual(twilio_templates.list_templates(ACCESS), [TEMPLATE])
            self.assertEqual(call.call_args.args, ('GET', url, ACCESS))
        with patch.object(twilio_templates, '_call', return_value={
            'contents': [TEMPLATE], 'meta': {'next_page_url': 'https://twilio.com/other'},
        }) as call:
            with self.assertRaises(ProviderError):
                twilio_templates.list_templates(ACCESS)
            call.assert_called_once()

    def test_wrong_account_or_malformed_page_refuses_the_whole_sync(self):
        with patch.object(twilio_templates, '_call', return_value={
            'contents': [{**TEMPLATE, 'account_sid': 'AC' + 'c' * 32}], 'meta': {'next_page_url': None},
        }):
            with self.assertRaises(ProviderError):
                twilio_templates.list_templates(ACCESS)
        with patch.object(twilio_templates, '_call', return_value={'contents': []}):
            with self.assertRaises(ProviderError):
                twilio_templates.list_templates(ACCESS)

    def test_template_support_requires_exclusively_text_with_contiguous_positional_variables(self):
        Template = self.env['liwan.inbox.template']
        values = Template._liwan_values_from_twilio(TEMPLATE)
        self.assertEqual((values['status'], values['supported'], values['provider_template_id']), ('approved', True, CONTENT))
        self.assertFalse(Template._liwan_values_from_twilio({
            **TEMPLATE, 'types': {'twilio/text': {'body': 'Hello {{2}}'}},
        })['supported'])
        self.assertFalse(Template._liwan_values_from_twilio({
            **TEMPLATE, 'types': {**TEMPLATE['types'], 'twilio/media': {'media': ['sample']}},
        })['supported'])
        self.assertIsNone(Template._liwan_values_from_twilio({**TEMPLATE, 'approval_requests': {}}))
        self.assertIsNone(Template._liwan_values_from_twilio({**TEMPLATE, 'friendly_name': 'liwan_session_test'}))

    def test_create_and_approval_requests_use_json_and_whatsapp_status(self):
        with patch.object(twilio_templates, '_call', side_effect=[TEMPLATE, {'status': 'received'}]) as call:
            sid = twilio_templates.create_content(ACCESS, 'ready', 'ar', 'Order {{1}} is ready.', ['ABC'])
            self.assertEqual(sid, CONTENT)
            self.assertEqual(twilio_templates.submit_content(ACCESS, sid, 'ready', 'utility'), {'status': 'received'})
        self.assertEqual(call.call_args_list[0].kwargs['json']['variables'], {'1': 'ABC'})
        self.assertEqual(call.call_args_list[1].kwargs['json'], {'name': 'ready', 'category': 'UTILITY'})
        self.assertTrue(call.call_args_list[1].args[1].endswith(f'{CONTENT}/ApprovalRequests/whatsapp'))

    def test_delete_first_verifies_the_content_account(self):
        with patch.object(twilio_templates, '_call', return_value={**TEMPLATE, 'account_sid': 'AC' + 'c' * 32}) as call:
            with self.assertRaises(ProviderError):
                twilio_templates.delete_content(ACCESS, CONTENT)
            call.assert_called_once()

    def make_twilio_channel(self, number):
        connections = self.env['liwan.integration.connection']
        connection = connections.search([('provider', '=', 'twilio'), ('external_id', '=', ACCOUNT)], limit=1)
        if not connection:
            connection = connections.create({'provider': 'twilio', 'external_id': ACCOUNT, 'state': 'connected'})
            connection._liwan_store_secrets({'auth_token': ACCESS['auth_token']})
        with patch.object(twilio_sender, 'find_sender', return_value={'status': 'ONLINE'}):
            return self.env['liwan.inbox.channel'].create({
                'kind': 'whatsapp', 'name': number, 'phone_number_id': number, 'connection_id': connection.id,
            })

    def test_imported_template_is_read_only_and_cannot_be_deleted_remotely(self):
        channel = self.make_twilio_channel('+966500000001')
        Template = self.env['liwan.inbox.template']
        with patch.object(twilio_templates, 'list_templates', return_value=[TEMPLATE]):
            template = Template._liwan_sync_twilio(channel)
        self.assertTrue(template.supported)
        self.assertFalse(template.editable)
        self.assertFalse(template.twilio_created_here)
        with patch.object(twilio_templates, 'delete_content') as delete:
            with self.assertRaises(AccessError):
                template._liwan_delete_remote()
        delete.assert_not_called()

    def test_creation_tracks_content_even_when_approval_is_uncertain_and_shared_delete_is_refused(self):
        channel = self.make_twilio_channel('+966500000001')
        Template = self.env['liwan.inbox.template']
        message = 'approval uncertain'
        error = ProviderError(message, False, unconfirmed=True)
        with patch.object(twilio_templates, 'create_content', return_value=CONTENT), patch.object(
            twilio_templates, 'submit_content', side_effect=error,
        ):
            template = Template._liwan_create_remote(channel, {
                'name': 'ready', 'language': 'ar', 'body': 'Order is ready.',
            })
        self.assertEqual((template.provider_template_id, template.status, template.twilio_created_here), (CONTENT, 'pending', True))
        self.assertFalse(template.with_user(self.templates_only)._liwan_can_delete_twilio())
        other = self.make_twilio_channel('+966500000002')
        with patch.object(twilio_templates, 'list_templates', return_value=[TEMPLATE]):
            Template._liwan_sync_twilio(other)
        with patch.object(twilio_templates, 'delete_content') as delete:
            with self.assertRaises(AccessError):
                template._liwan_delete_remote()
        delete.assert_not_called()

    def test_other_company_connection_blocks_delete_even_when_template_is_invisible(self):
        channel = self.make_twilio_channel('+966500000001')
        Template = self.env['liwan.inbox.template']
        own = Template.create({
            'channel_id': channel.id, 'name': 'ready', 'language': 'ar', 'body': 'Order is ready.',
            'provider_template_id': CONTENT, 'twilio_created_here': True,
        })
        manager = own.with_user(self.manager)
        self.assertTrue(manager._liwan_can_delete_twilio())
        other_company = self.env['res.company'].create({'name': 'Shared account, separate company'})
        self.env['liwan.integration.connection'].with_company(other_company).create({
            'company_id': other_company.id, 'provider': 'twilio', 'external_id': ACCOUNT, 'state': 'connected',
        })
        self.assertFalse(manager._liwan_twilio_shared())
        self.assertFalse(manager._liwan_can_delete_twilio())
        with patch.object(twilio_templates, 'delete_content') as delete:
            with self.assertRaises(AccessError):
                manager._liwan_delete_remote()
        delete.assert_not_called()
