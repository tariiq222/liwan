# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Who may write the tenant's inbound destination.

The channel row is the tenant's webhook routing record: `phone_number_id` is the unique number the hook resolves a
delivery by before any company context exists, and the connection account is the other key it routes by (a TikTok
channel is its account, and a delivery that names an account reaches every channel of it). Either value carries
that account's conversations into the company that owns the row, so writing one — or deleting a row, which always
names an account — is authorized in the owning company's tenant root. The rest of the row (its name, its state, its
automation) keeps the capability of the route that writes it.
"""
from odoo.tests import new_test_user, tagged

from .common import BUSINESS_ACCOUNT_ID, PASSWORD, PHONE_ID, LiwanInboxCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

CHANNELS = '/api/v1/inbox/channels'
BRANCH_PHONE_ID = '600000000001'
BRANCH_BUSINESS_ID = 'business-destination-branch'
BRANCH_FREE_BUSINESS_ID = 'business-destination-rebind'


@tagged('post_install', '-at_install', 'liwan')
class TestInboundDestinationOwner(LiwanInboxCase):
    """P is the tenant root, P1 its branch; each has its own connected accounts and one channel per kind."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.root = cls.env.company
        cls.branch = cls.env['res.company'].sudo().create({'name': 'Destination branch', 'parent_id': cls.root.id})
        cls.branch_connection = cls.make_connection(BUSINESS_ACCOUNT_ID, cls.branch)
        cls.branch_channel = cls.make_channel(phone_id=BRANCH_PHONE_ID, owner_company_id=cls.branch.id)
        cls.branch_tiktok = cls.make_tiktok_channel(BRANCH_BUSINESS_ID, owner_company_id=cls.branch.id)
        # A second branch account, connected but serving no channel yet: the account a rebind would name.
        cls.branch_free_connection = cls.make_tiktok_connection(BRANCH_FREE_BUSINESS_ID, company=cls.branch)
        cls.branch_manager = cls._member('inbox_destination_branch', cls.branch)
        cls.branch_member = cls._member('inbox_destination_branch_member', cls.branch, member_of=cls.branch)
        cls.tenant_manager = cls._member('inbox_destination_tenant', cls.root)
        cls.parent_manager = cls._member('inbox_destination_parent', cls.root | cls.branch)

    @classmethod
    def _member(cls, login, granted_in, member_of=None):
        """A user holding the inbox manager role in `granted_in`; a member of the root and its branch by default."""
        companies = member_of or cls.root | cls.branch
        user = new_test_user(
            cls.env, login=login, password=PASSWORD, name=login, groups='liwan_core.group_employee',
            company_id=companies[:1].id, company_ids=[(6, 0, companies.ids)],
        )
        role = cls.env.ref('liwan_inbox.role_inbox_manager')
        for company in granted_in:
            cls.env['liwan.access.assignment'].sudo().create({
                'user_id': user.id, 'role_id': role.id, 'company_id': company.id,
            })
        return user

    def login_in(self, user, company):
        """Authenticate `user` with `company` as the session's working company."""
        user.company_id = company.id
        self.authenticate(user.login, PASSWORD)

    def create_channel(self, connection, phone_id, name='Destination line'):
        return self.api('POST', CHANNELS, {
            'name': name, 'kind': 'whatsapp', 'phone_number_id': phone_id, 'connection_id': connection.id,
        })

    def channel_row(self, channel):
        """The stored row, read again after a refused request."""
        channel.invalidate_recordset()
        return channel.name, channel.state, channel.phone_number_id, channel.owner_company_id, channel.connection_id

    def assertRefusedWrite(self, user, channel, values):
        """A refused destination write of `user`: 403 and the row is left as it was."""
        before = self.channel_row(channel)
        with self.assertRaises(LiwanAccessRule) as raised:
            channel.with_user(user).write(values)
        self.assertEqual((raised.exception.code, raised.exception.status), ('forbidden', 403))
        self.assertEqual(self.channel_row(channel), before)

    def test_a_branch_grant_in_a_parent_session_cannot_write_the_tenant_destination(self):
        """A grant held in the branch, worked from the root, leaves the tenant's own destination alone."""
        self.login_in(self.branch_manager, self.root)
        result = self.create_channel(self.channel.connection_id, '600000000011', 'Tenant line hijacked')
        self.assertError(result, 403, 'forbidden')
        self.assertFalse(self.env['liwan.inbox.channel'].search([('phone_number_id', '=', '600000000011')]))
        self.assertEqual(self.channel_row(self.channel), self.root_channel_row())
        self.assertError(self.api('PATCH', f'{CHANNELS}/{self.channel.id}', {'state': 'disabled'}), 404, 'not_found')
        self.assertError(self.api('DELETE', f'{CHANNELS}/{self.channel.id}'), 404, 'not_found')
        self.assertEqual(self.channel_row(self.channel), self.root_channel_row())

    def test_a_branch_grant_never_claims_a_destination_from_its_own_session(self):
        """The branch grant alone does not authorize the branch's destination: the tenant root does.

        `branch_manager` is a member of the root without a grant there; `branch_member` does not belong to it at all.
        Both are refused the number and the account, on create, on a rebind and on a deletion.
        """
        for user in (self.branch_manager, self.branch_member):
            self.login_in(user, self.branch)
            result = self.create_channel(self.branch_connection, '600000000012', 'Branch line hijacked')
            self.assertError(result, 403, 'forbidden')
            self.assertFalse(self.env['liwan.inbox.channel'].search([('phone_number_id', '=', '600000000012')]))
            tiktok = self.api('POST', CHANNELS, {
                'name': 'TikTok hijacked', 'kind': 'tiktok', 'connection_id': self.branch_free_connection.id,
            })
            self.assertError(tiktok, 403, 'forbidden')
            self.assertFalse(self.env['liwan.inbox.channel'].search(
                [('connection_id', '=', self.branch_free_connection.id)]))
            self.assertError(self.api('DELETE', f'{CHANNELS}/{self.branch_channel.id}'), 403, 'forbidden')
            self.assertError(self.api('DELETE', f'{CHANNELS}/{self.branch_tiktok.id}'), 403, 'forbidden')
            self.assertEqual(self.channel_row(self.branch_channel), self.branch_channel_row())
            self.assertEqual(self.channel_row(self.branch_tiktok), self.branch_tiktok_row())
            # Re-pointing the number or the account is the destination write itself, at the layer that owns the rule.
            self.assertRefusedWrite(user, self.branch_channel, {'phone_number_id': '600000000099'})
            self.assertRefusedWrite(user, self.branch_tiktok, {'connection_id': self.branch_free_connection.id})

    def test_a_parent_grant_with_a_branch_destination_is_refused(self):
        """The root's session never re-points the branch's number or account, even holding both capabilities."""
        self.login_in(self.parent_manager, self.root)
        self.assertRefusedWrite(self.parent_manager, self.branch_channel, {'phone_number_id': '600000000098'})
        self.assertRefusedWrite(self.parent_manager, self.branch_channel, {'owner_company_id': self.root.id})
        self.assertRefusedWrite(self.parent_manager, self.branch_tiktok, {'connection_id': self.branch_free_connection.id})
        # Everything else about the row is the branch's own business, under the ordinary capability of its route.
        renamed = self.api('PATCH', f'{CHANNELS}/{self.branch_channel.id}', {'name': 'Renamed by the parent'})
        self.assertEqual(renamed.status_code, 200, renamed.text)

    def test_the_tenant_root_writes_its_own_destination(self):
        """The legitimate case: the company that owns the destination writes it from its own session."""
        self.login_in(self.tenant_manager, self.root)
        result = self.create_channel(self.channel.connection_id, '600000000013')
        self.assertEqual(result.status_code, 200, result.text)
        created = self.env['liwan.inbox.channel'].browse(result.json()['id'])
        self.assertEqual(
            self.channel_row(created),
            ('Destination line', 'draft', '600000000013', self.root, self.channel.connection_id),
        )
        self.assertEqual(self.api('PATCH', f'{CHANNELS}/{created.id}', {'name': 'Renamed line'}).status_code, 200)
        self.assertEqual(self.api('DELETE', f'{CHANNELS}/{created.id}').status_code, 204)
        self.assertEqual(self.channel_row(self.channel), self.root_channel_row())

    def test_the_tenant_root_writes_the_branch_destination_from_the_branch(self):
        """The tenant root's capability, working in the branch that owns the row, stays allowed."""
        self.login_in(self.parent_manager, self.branch)
        result = self.create_channel(self.branch_connection, '600000000014', 'Branch line')
        self.assertEqual(result.status_code, 200, result.text)
        created = self.env['liwan.inbox.channel'].browse(result.json()['id'])
        self.assertEqual(
            self.channel_row(created), ('Branch line', 'draft', '600000000014', self.branch, self.branch_connection),
        )
        self.assertEqual(self.api('PATCH', f'{CHANNELS}/{created.id}', {'state': 'disabled'}).status_code, 200)
        self.assertEqual(
            self.channel_row(created), ('Branch line', 'disabled', '600000000014', self.branch, self.branch_connection),
        )

    def root_channel_row(self):
        return 'Main WhatsApp', 'connected', PHONE_ID, self.root, self.channel.connection_id

    def branch_channel_row(self):
        return 'Main WhatsApp', 'connected', BRANCH_PHONE_ID, self.branch, self.branch_connection

    def branch_tiktok_row(self):
        return 'TikTok shop', 'connected', False, self.branch, self.branch_tiktok.connection_id
