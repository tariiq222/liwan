# Part of Odoo. See LICENSE file for full copyright and licensing details.
import base64

from odoo.fields import Command
from odoo.tests import tagged
from odoo.tests.common import new_test_user

from odoo.addons.liwan_api.tests.common import LiwanApiCase
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

PDF = b'%PDF-1.7\nprivate chat\n'


@tagged('post_install', '-at_install', 'liwan')
class TestChatSecurity(LiwanApiCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.peer = new_test_user(
            cls.env, login='sec_peer', password='sec_peer_pass_123',
            name='SecPeer', groups='liwan_core.group_employee',
        )
        cls.outsider = new_test_user(
            cls.env, login='sec_out', password='sec_out_pass_123',
            name='Outsider', groups='liwan_core.group_employee',
        )
        cls.liwan_admin = new_test_user(
            cls.env, login='sec_admin', password='sec_admin_pass_123',
            name='LiwanAdmin',
            groups='liwan_core.group_employee,liwan_core.group_access_admin,base.group_system',
        )
        cls.empty_role = cls.env['liwan.access.role']._liwan_access_create({
            'name_ar': 'Chat empty role',
        })
        cls.managed_empty = new_test_user(
            cls.env, login='sec_managed_empty', password='sec_managed_empty_pass_123',
            name='Managed empty', groups='base.group_user',
            company_id=cls.env.company.id,
        )
        cls.env['liwan.access.service']._liwan_replace_assignments(
            cls.managed_empty,
            [{'role_id': cls.empty_role.id, 'company_id': cls.env.company.id}],
        )
        cls.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True}).write({
            'support_access_enabled': True,
        })
        cls.support = new_test_user(
            cls.env, login='sec_support', password='sec_support_pass_123',
            name='SecSupport', groups='liwan_core.group_vendor_support',
        )

    def _direct(self):
        self.authenticate('api_emp', 'api_emp_pass_123')
        return self.api('POST', '/api/v1/chat/conversations', {'user_ids': [self.peer.id]}).json()

    def test_non_member_and_admin_get_the_missing_conversation_answer(self):
        """Every conversation route answers a non-member exactly as it answers an id that does not exist."""
        conversation = self._direct()
        message = self.api('POST', f"/api/v1/chat/conversations/{conversation['id']}/messages", {'body': 'private'}).json()
        message_path = f"/messages/{message['id']}"
        routes = (
            ('GET', '', None), ('PATCH', '', {'muted': True}),
            ('GET', '/messages', None), ('POST', '/messages', {'body': 'nope'}),
            ('PATCH', message_path, {'body': 'nope'}), ('DELETE', message_path, None),
            ('POST', f'{message_path}/reactions', {'content': '👍', 'action': 'add'}),
            ('POST', f'{message_path}/pin', {'pinned': True}), ('POST', f'{message_path}/star', {}),
            ('POST', '/read', {'message_id': message['id']}),
            ('GET', '/members', None), ('POST', '/members', {'user_ids': [self.outsider.id]}),
            ('DELETE', f'/members/{self.peer.id}', None), ('POST', '/leave', {}),
            ('POST', '/typing', {'is_typing': True}),
            ('GET', '/attachments', None), ('GET', f"/attachments/{message['id']}/download", None),
        )
        for login, password in (('sec_out', 'sec_out_pass_123'), ('sec_admin', 'sec_admin_pass_123')):
            self.authenticate(login, password)
            for method, suffix, body in routes:
                hidden, missing = (
                    self.api(method, f'/api/v1/chat/conversations/{conversation_id}{suffix}', body)
                    for conversation_id in (conversation['id'], 999999999)
                )
                self.assertEqual((hidden.status_code, hidden.json()['code']), (404, 'not_found'), f'{login} {method} {suffix}')
                self.assertEqual(hidden.json(), missing.json(), f'{login} {method} {suffix}')

    def test_recipient_domain_matches_the_chat_eligibility_predicate(self):
        """The SQL domain and ``_liwan_is_internal_chat_user`` state one rule: they must pick the same users."""
        current = self.env.company
        other = self.env['res.company'].create({'name': 'Chat other company'})
        both = [Command.set([current.id, other.id])]
        legacy = new_test_user(self.env, login='eq_legacy', groups='base.group_user,liwan_core.group_access_admin')
        no_access = new_test_user(self.env, login='eq_nothing', groups='base.group_user')
        portal = new_test_user(self.env, login='eq_portal', groups='base.group_portal')
        outside = new_test_user(
            self.env, login='eq_outside', groups='liwan_core.group_employee',
            company_id=other.id, company_ids=[Command.set([other.id])],
        )
        legacy_elsewhere = new_test_user(
            self.env, login='eq_legacy_elsewhere', groups='base.group_user,liwan_core.group_access_admin',
            company_id=other.id, company_ids=both,
        )
        managed_elsewhere = new_test_user(
            self.env, login='eq_managed_elsewhere', groups='base.group_user', company_id=other.id, company_ids=both,
        )
        self.env['liwan.access.service'].with_company(other)._liwan_replace_assignments(
            managed_elsewhere, [{'role_id': self.env.ref('liwan_core.role_employee').id, 'company_id': other.id}],
        )
        # An account that holds the employee group beside the support one: the employee group must not bring it back.
        employed_support = new_test_user(
            self.env, login='eq_employed_support', groups='liwan_core.group_employee,liwan_core.group_vendor_support',
        )

        service = self.env['liwan.chat.service'].with_user(self.employee)
        visible = service.env['res.users'].with_context(active_test=False).search([('id', '!=', self.employee.id)])
        by_predicate = set(visible.filtered(service._liwan_is_internal_chat_user).ids)
        by_domain = set(service.env['res.users'].search(service._liwan_recipient_domain()).ids)
        self.assertEqual(by_domain, by_predicate)
        self.assertLessEqual({self.peer.id, self.managed_empty.id, legacy.id}, by_domain)
        self.assertFalse(by_domain & {
            no_access.id, portal.id, outside.id, legacy_elsewhere.id, managed_elsewhere.id, self.support.id,
            employed_support.id,
        })

    def test_recipient_search_never_offers_vendor_support(self):
        self.authenticate('api_emp', 'api_emp_pass_123')
        everyone = self.api('GET', '/api/v1/chat/recipients').json()
        ids = {item['id'] for item in everyone['items']}
        self.assertIn(self.peer.id, ids)
        self.assertNotIn(self.support.id, ids)
        self.assertEqual(self.api('GET', '/api/v1/chat/recipients?q=SecSupport').json(), {'items': [], 'total': 0})

    def test_a_conversation_or_a_new_member_cannot_name_vendor_support(self):
        self.authenticate('api_emp', 'api_emp_pass_123')
        channels = self.env['discuss.channel'].search_count([])
        for payload in ({'user_ids': [self.support.id]}, {'user_ids': [self.peer.id, self.support.id], 'type': 'group'}):
            refused = self.api('POST', '/api/v1/chat/conversations', payload)
            self.assertEqual((refused.status_code, refused.json()['field']), (422, 'user_ids'), refused.text)
        self.assertEqual(self.env['discuss.channel'].search_count([]), channels)
        group = self.api('POST', '/api/v1/chat/conversations', {
            'user_ids': [self.peer.id, self.outsider.id], 'type': 'group',
        }).json()
        path = f"/api/v1/chat/conversations/{group['id']}/members"
        refused = self.api('POST', path, {'user_ids': [self.support.id]})
        self.assertEqual((refused.status_code, refused.json()['field']), (422, 'user_ids'), refused.text)
        self.assertEqual(self.api('POST', path, {'user_ids': [self.managed_empty.id]}).status_code, 200)

    def _conversation_with_support(self):
        """A group that already has support as a member and a message of it, as one made before support left the chat."""
        partners = (self.employee | self.peer | self.support).partner_id
        channel = self.env['discuss.channel'].with_user(self.employee)._create_group(partners.ids, name='With support')
        channel.with_user(self.support).message_post(
            body='from support', message_type='comment', subtype_xmlid='mail.mt_comment',
        )
        return f'/api/v1/chat/conversations/{channel.id}'

    def test_a_conversation_that_has_vendor_support_stays_readable_to_the_customer(self):
        path = self._conversation_with_support()
        self.authenticate('api_emp', 'api_emp_pass_123')
        listed = self.api('GET', '/api/v1/chat/conversations?filter=groups').json()['items']
        self.assertEqual([(item['name'], item['member_count']) for item in listed], [('With support', 3)])
        (message,) = self.api('GET', f'{path}/messages').json()['items']
        self.assertEqual((message['body'], message['author']['name']), ('from support', 'SecSupport'))
        members = {item['id'] for item in self.api('GET', f'{path}/members').json()['items']}
        self.assertEqual(members, {self.employee.id, self.peer.id})
        posted = self.api('POST', f'{path}/messages', {'body': 'still ours'})
        self.assertEqual(posted.status_code, 201, posted.text)

    def test_vendor_support_neither_reads_nor_posts_and_still_administers_the_settings(self):
        path = self._conversation_with_support()
        self.authenticate('sec_support', 'sec_support_pass_123')
        for method, route, body in (
            ('GET', '/api/v1/chat/conversations', None), ('GET', '/api/v1/chat/recipients', None), ('GET', f'{path}/messages', None),
            ('POST', f'{path}/messages', {'body': 'again'}), ('POST', '/api/v1/chat/conversations', {'user_ids': [self.peer.id]}),
        ):
            refused = self.api(method, route, body)
            self.assertEqual((refused.status_code, refused.json()['code']), (403, 'forbidden'), f'{method} {route}')
        settings = self.api('GET', '/api/v1/chat/settings')
        self.assertEqual(settings.status_code, 200, settings.text)
        saved = self.api('PATCH', '/api/v1/chat/settings', {
            'revision': settings.json()['revision'], 'values': {'message_delete_mode': 'permanent'},
        })
        self.assertEqual((saved.status_code, saved.json()['values']), (200, {'message_delete_mode': 'permanent'}), saved.text)

    def test_recipient_search_is_paged(self):
        service = self.env['liwan.chat.service'].with_user(self.employee)
        expected = service.env['res.users'].search(service._liwan_recipient_domain(), order='name, id').ids
        self.authenticate('api_emp', 'api_emp_pass_123')
        paged = []
        for offset in range(0, len(expected) + 2, 2):
            body = self.api('GET', f'/api/v1/chat/recipients?limit=2&offset={offset}').json()
            self.assertEqual((set(body), body['total']), ({'items', 'total'}, len(expected)))
            paged += [item['id'] for item in body['items']]
        self.assertEqual(paged, expected)
        searched = self.api('GET', '/api/v1/chat/recipients?q=SecPeer&limit=1').json()
        self.assertEqual(([item['id'] for item in searched['items']], searched['total']), ([self.peer.id], 1))
        beyond = self.api('GET', '/api/v1/chat/recipients?offset=99999999999999999999')
        self.assertEqual((beyond.status_code, beyond.json()), (200, {'items': [], 'total': len(expected)}))

    def test_nul_search_text_is_invalid(self):
        conversation = self._direct()
        for path in ('recipients', 'conversations', f"conversations/{conversation['id']}/messages"):
            refused = self.api('GET', f'/api/v1/chat/{path}?q=%00')
            self.assertEqual((refused.status_code, refused.json()['code']), (422, 'invalid'), path)

    def test_read_rejects_foreign_message(self):
        first = self._direct()
        self.authenticate('api_emp', 'api_emp_pass_123')
        other = self.api('POST', '/api/v1/chat/conversations', {'user_ids': [self.outsider.id]}).json()
        foreign = self.api('POST', f"/api/v1/chat/conversations/{other['id']}/messages", {
            'body': 'other thread',
        }).json()
        rejected = self.api('POST', f"/api/v1/chat/conversations/{first['id']}/read", {
            'message_id': foreign['id'],
        })
        self.assertEqual(rejected.status_code, 404)
        missing = self.api('POST', f"/api/v1/chat/conversations/{first['id']}/read", {
            'message_id': 99999999,
        })
        self.assertEqual(missing.status_code, 404)

    def test_attachment_download_denied_for_non_member_and_after_revocation(self):
        conversation = self._direct()
        sent = self.api('POST', f"/api/v1/chat/conversations/{conversation['id']}/messages", {
            'body': 'secret',
            'attachment': {
                'name': 'secret.pdf',
                'mimetype': 'application/pdf',
                'data': base64.b64encode(PDF).decode(),
            },
        }).json()
        url = sent['attachments'][0]['url']
        self.authenticate('sec_out', 'sec_out_pass_123')
        self.assertEqual(url, f"/api/v1/chat/conversations/{conversation['id']}/attachments/{sent['attachments'][0]['id']}/download")
        blocked = self.api('GET', url)
        self.assertEqual(blocked.status_code, 404)
        self.authenticate('sec_peer', 'sec_peer_pass_123')
        allowed = self.api('GET', url)
        self.assertEqual(allowed.status_code, 200)
        member = self.env['discuss.channel.member'].search([
            ('channel_id', '=', conversation['id']),
            ('partner_id', '=', self.peer.partner_id.id),
        ])
        member.unlink()
        self.authenticate('sec_peer', 'sec_peer_pass_123')
        revoked_api = self.api('GET', f"/api/v1/chat/conversations/{conversation['id']}")
        self.assertEqual(revoked_api.status_code, 404)
        revoked_file = self.api('GET', url)
        self.assertEqual(revoked_file.status_code, 404)

    def test_non_member_system_admin_cannot_download(self):
        conversation = self._direct()
        sent = self.api('POST', f"/api/v1/chat/conversations/{conversation['id']}/messages", {
            'body': 'admin file',
            'attachment': {
                'name': 'admin.pdf',
                'mimetype': 'application/pdf',
                'data': base64.b64encode(PDF).decode(),
            },
        }).json()
        # The stock administrator is the vendor support account of the workspace, which is no chat user at all.
        for login, password, status in (('sec_admin', 'sec_admin_pass_123', 404), ('admin', 'admin', 403)):
            self.authenticate(login, password)
            self.assertEqual(self.api('GET', sent['attachments'][0]['url']).status_code, status, login)

    def test_inactive_or_self_recipients_are_rejected(self):
        self.authenticate('api_emp', 'api_emp_pass_123')
        self.assertEqual(self.api('POST', '/api/v1/chat/conversations', {
            'user_ids': [self.employee.id],
        }).status_code, 422)
        self.peer.active = False
        self.assertEqual(self.api('POST', '/api/v1/chat/conversations', {
            'user_ids': [self.peer.id],
        }).status_code, 422)

    def test_empty_custom_role_assignment_is_chat_eligible_without_legacy_group(self):
        self.assertFalse(self.managed_empty.has_group('liwan_core.group_employee'))
        self.assertTrue(self.managed_empty.liwan_access_managed)
        self.assertFalse(self.empty_role.permission_ids)

        channel = self.env['discuss.channel'].with_user(self.employee)._get_or_create_chat(
            [self.managed_empty.partner_id.id],
        )
        self.authenticate('sec_managed_empty', 'sec_managed_empty_pass_123')

        listing = self.api('GET', '/api/v1/chat/conversations?filter=all')
        self.assertEqual(listing.status_code, 200)
        self.assertIn(channel.id, [item['id'] for item in listing.json()['items']])
        recipients = self.api('GET', '/api/v1/chat/recipients?q=Sara')
        self.assertEqual(recipients.status_code, 200)
        self.assertIn(self.employee.id, [item['id'] for item in recipients.json()['items']])
        sent = self.api('POST', f'/api/v1/chat/conversations/{channel.id}/messages', {
            'body': 'managed chat message',
        })
        self.assertEqual(sent.status_code, 201)

    def test_managed_account_creates_a_channel_and_is_its_member(self):
        self.assertFalse(self.managed_empty.has_group('liwan_core.group_employee'))
        self.authenticate('sec_managed_empty', 'sec_managed_empty_pass_123')
        created = self.api('POST', '/api/v1/chat/conversations', {
            'type': 'channel', 'name': 'قناة', 'user_ids': [],
        })
        self.assertEqual(created.status_code, 201, created.text)
        channel = self.env['discuss.channel'].browse(created.json()['id'])
        self.assertEqual(channel.channel_type, 'channel')
        self.assertIn(self.managed_empty.partner_id, channel.channel_member_ids.partner_id)
        sent = self.api('POST', f'/api/v1/chat/conversations/{channel.id}/messages', {'body': 'first'})
        self.assertEqual(sent.status_code, 201, sent.text)

    def test_managed_author_deletes_own_message_and_others_cannot_edit_or_delete(self):
        channel = self.env['discuss.channel'].with_user(self.employee)._get_or_create_chat(
            [self.managed_empty.partner_id.id],
        )
        path = f'/api/v1/chat/conversations/{channel.id}/messages'
        self.authenticate('sec_managed_empty', 'sec_managed_empty_pass_123')
        message = self.api('POST', path, {'body': 'see https://example.com/page'})
        self.assertEqual(message.status_code, 201, message.text)
        message_id = message.json()['id']
        self.authenticate('api_emp', 'api_emp_pass_123')
        self.assertEqual(self.api('PATCH', f'{path}/{message_id}', {'body': 'hijacked'}).status_code, 403)
        self.assertEqual(self.api('DELETE', f'{path}/{message_id}').status_code, 403)
        self.authenticate('sec_managed_empty', 'sec_managed_empty_pass_123')
        # A message with a link preview is the case that needs the documented elevation: clearing it reads the previews.
        deleted = self.api('DELETE', f'{path}/{message_id}')
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual((deleted.json()['mode'], deleted.json()['message']['body'], deleted.json()['message']['deleted']), ('placeholder', '', True))

    def test_member_cannot_read_channel_after_switching_company(self):
        conversation = self._direct()
        path = f"/api/v1/chat/conversations/{conversation['id']}"
        company_b = self.env['res.company'].create({'name': 'Chat company B'})
        self.employee.sudo().write({
            'company_ids': [(4, company_b.id)],
            'company_id': company_b.id,
        })
        self.authenticate('api_emp', 'api_emp_pass_123')
        denied = self.api('GET', path)
        self.assertEqual(denied.status_code, 404, denied.text)
