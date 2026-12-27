# Part of Odoo. See LICENSE file for full copyright and licensing details.
from contextlib import closing

from odoo.exceptions import AccessDenied, AccessError, UserError, ValidationError
from odoo.fields import Command
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT
from odoo.addons.liwan_platform.models.support_account import _names_id

NAME, LOGIN = 'Vendor team', 'team_account@vendor.example'
XMLID = 'liwan_platform.support_account'
PNG = b'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/iZk9HQAAAABJRU5ErkJggg=='
# The tables that hold a credential of an account, with the column naming its holder.
CREDENTIAL_TABLES = (
    ('liwan_account_token', 'user_id'), ('liwan_login_code', 'user_id'), ('liwan_login_device', 'user_id'),
    ('res_users_apikeys', 'user_id'), ('auth_passkey_key', 'create_uid'),
)


class SupportAccountCase(TransactionCase):
    """A workspace with the team account, and the customer's administrator as provisioning leaves the first one."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tenant = cls.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True})
        cls.tenant._liwan_initialize_legacy_policy(cls.env['liwan.feature.registry']._liwan_installed_module_ids())
        cls.tenant.write({'support_access_enabled': True})
        cls.root = cls.tenant.root_company_id
        cls.service = cls.env['liwan.access.service']
        cls.seats = cls.env['liwan.entitlement.service']
        # Provisioning turns the seeded account into the customer's first administrator, which keeps ``base.group_system``.
        cls.admin = new_test_user(
            cls.env, login='team_account_admin', groups='base.group_user,base.group_system', company_id=cls.root.id,
        )
        cls.service.with_company(cls.root)._liwan_replace_assignments(cls.admin, [
            {'role_id': cls.env.ref('liwan_core.role_system_admin').id, 'company_id': cls.root.id},
        ])
        cls.person = new_test_user(cls.env, login='team_account_person', groups='base.group_user', company_id=cls.root.id)

    @classmethod
    def ensure(cls, name=NAME, login=LOGIN):
        return cls.tenant.browse()._liwan_ensure_support_account(name, login)

    def password_of(self, user):
        self.env.flush_all()
        self.env.cr.execute('SELECT password FROM res_users WHERE id = %s', [user.id])
        return self.env.cr.fetchone()[0]


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestSupportAccountCreation(SupportAccountCase):
    """How the operator creates the team account and what it is then."""

    def branches(self, *uids):
        self.tenant.write({'features': {**self.tenant.features, 'branches.extra_limit': None}})
        rows = self.tenant._liwan_apply_branches(
            'op-team', 'rev-1', [{'branch_id': uid, 'name': f'Team branch {uid}'} for uid in uids],
        )
        # Each branch operation is a transaction of its own: what stock computes for the new companies is stored by then.
        self.env.flush_all()
        return self.env['res.company'].browse([row['odoo_company_id'] for row in rows])

    def test_the_account_is_one_active_support_user_without_a_credential(self):
        account = self.ensure()
        self.assertEqual(account, self.env.ref(XMLID))
        self.assertEqual((account.name, account.login, account.active, account.share), (NAME, LOGIN, True, False))
        self.assertEqual(account.company_id, self.root)
        self.assertIn(self.env.ref('liwan_core.group_vendor_support'), account.group_ids)
        self.assertFalse(account.email or account.phone or account.liwan_mobile or self.password_of(account))
        self.assertFalse(account.liwan_access_assignment_ids)
        for table, holder in CREDENTIAL_TABLES:
            self.env.cr.execute(f'SELECT 1 FROM {table} WHERE {holder} = %s', [account.id])
            self.assertFalse(self.env.cr.fetchall(), table)

    def test_only_the_trusted_operator_creates_it(self):
        Profile = self.env['liwan.tenant.profile']
        for profile in (
            Profile, Profile.with_user(self.admin).with_context(**{OPERATOR_CONTEXT: True}),
        ):
            with self.assertRaises(AccessError):
                profile._liwan_ensure_support_account(NAME, LOGIN)
        self.assertFalse(self.env.ref(XMLID, raise_if_not_found=False))

    def test_a_second_call_changes_nothing(self):
        account = self.ensure()
        self.env.flush_all()

        def state():
            self.env.flush_all()
            self.env.cr.execute(
                'SELECT u.*, p.name, p.write_date FROM res_users u JOIN res_partner p ON p.id = u.partner_id ORDER BY u.id',
            )
            return self.env.cr.fetchall(), self.env['liwan.access.audit'].search_count([]), self.tenant.quota_revision
        before = state()
        self.assertEqual(self.ensure(), account)
        self.assertEqual(self.ensure('Another name', 'another@vendor.example'), account)
        self.assertEqual(state(), before)

    def test_a_login_of_another_account_is_refused_whatever_its_case_or_state(self):
        other = new_test_user(self.env, login='Taken_Login@vendor.example', groups='base.group_user')
        for active in (True, False):
            other.active = active
            with self.subTest(active=active), self.assertRaises(ValidationError) as caught:
                self.ensure(login='taken_login@vendor.example')
            self.assertNotIn('vendor.example', str(caught.exception).lower())
        # The underscore is a character of the login, not a wildcard.
        self.assertTrue(self.ensure(login='takenxlogin@vendor.example'))

    def test_an_xml_id_on_an_ordinary_account_is_refused(self):
        self.env['ir.model.data'].create({
            'module': 'liwan_platform', 'name': 'support_account', 'model': 'res.users', 'res_id': self.person.id,
        })
        with self.assertRaises(ValidationError):
            self.ensure()

    def test_it_holds_no_seat_even_when_every_seat_is_taken(self):
        held = self.seats._liwan_count_held_seats()
        self.tenant.write({'features': {**self.tenant.features, 'users.limit': held}})
        read_only = self.env['res.users'].search([('liwan_read_only', '=', True)])
        account = self.ensure()
        self.branches('full')
        self.assertTrue(account.active)
        self.assertFalse(account.liwan_read_only)
        self.assertIn(account.id, self.seats._liwan_excluded_user_ids())
        self.assertEqual(self.seats._liwan_count_held_seats(), held)
        self.assertEqual(self.env['res.users'].search([('liwan_read_only', '=', True)]), read_only)

    def test_it_belongs_to_the_branches_there_are_and_joins_later_ones(self):
        before = self.branches('early', 'archived')
        self.tenant._liwan_archive_branch('op-team-2', 'archived')
        account = self.ensure()
        self.assertLessEqual(self.root | before, account.with_context(active_test=False).company_ids)
        later = self.branches('later')
        self.assertIn(later, account.company_ids)
        self.assertNotIn(later, self.person.company_ids)
        self.tenant._liwan_restore_branch('op-team-3', 'archived')
        # The cached list still leaves the archived branch out; the next request reads it anew.
        self.env.invalidate_all()
        self.assertLessEqual(before | later, account.company_ids)

    def test_it_joins_a_branch_the_customers_administrator_adds_without_a_subscription(self):
        account = self.ensure()
        self.tenant.write({'features': {**self.tenant.features, 'branches.extra_limit': None}})
        # Fixture-only conversion; production never changes the mode.
        self.env.cr.execute(
            "UPDATE liwan_tenant_profile SET commercial_mode='non_saas', entitlement_source='local_policy', valid_until=NULL",
        )
        self.tenant.invalidate_recordset()
        branch = self.seats.with_user(self.admin).with_company(self.root)._liwan_create_branch('Own branch')
        self.assertIn(branch.with_env(self.env), account.company_ids)

    def test_it_administers_while_support_access_is_on_and_nothing_while_it_is_off(self):
        account = self.ensure()
        keys = self.service._liwan_capability_keys(account)
        self.assertIn('settings.company.manage', keys)
        # Support was proven on the seeded account, which stock data puts in more groups than this one.
        reference = self.env.ref('base.user_admin')
        if self.service._liwan_is_vendor_support(reference):
            self.assertLessEqual(self.service._liwan_capability_keys(reference), keys)
            self.assertFalse((reference.all_group_ids - account.all_group_ids).mapped('full_name'))
        self.assertTrue(self.seats._liwan_assert_login_allowed(account))
        self.tenant.write({'support_access_enabled': False})
        self.assertFalse(self.service._liwan_capability_keys(account))
        self.assertTrue(self.seats._liwan_session_forbidden(account))
        with self.assertRaises(AccessDenied):
            self.seats._liwan_assert_login_allowed(account)

    def test_what_support_is_refused_the_team_account_is_refused(self):
        account = self.ensure()
        person = self.person
        for su in (False, True):
            env = self.env(user=account.id, su=su)
            with self.subTest(sudo=su):
                for call in (
                    lambda: person.with_env(env).write({'login': 'moved'}),
                    lambda: env['res.users'].create({'name': 'Planted', 'login': 'planted'}),
                    lambda: person.with_env(env).write({'auth_passkey_key_ids': [
                        Command.create({'name': 'planted', 'credential_identifier': 'planted'}),
                    ]}),
                    lambda: env['liwan.access.service']._liwan_send_reset_link(person.with_env(env), self.service._liwan_user_version(person)),
                    env['liwan.access.service']._liwan_require_decider,
                ):
                    with self.assertRaises(AccessError):
                        call()
        self.assertNotIn(account, self.service._liwan_users_with_capability(self.root, 'settings.company.manage'))
        self.assertIn(account, self.service._liwan_vendor_support_users())
        # It is never the administrator that keeps a company administered.
        with self.assertRaises(ValidationError):
            self.service._liwan_assert_admin_survives(
                self.root, excluding_user=self.env['res.users'].search([('id', '!=', account.id)]),
            )


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestSupportAccountProtection(SupportAccountCase):
    """Nobody of the customer changes the team account, its contact or its access, or gives it a credential."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.account = cls.ensure()
        cls.contact = cls.account.partner_id
        cls.branch = cls.env['res.company'].create({'name': 'Team fence branch', 'parent_id': cls.root.id})
        cls.role = cls.env.ref('liwan_core.role_employee')

    def state(self):
        """Everything stored about the account: its row, contact, links, roles and credentials."""
        self.env.flush_all()
        rows = []
        for query, key in (
            ('SELECT * FROM res_users WHERE id = %s', self.account.id),
            ('SELECT * FROM res_partner WHERE id = %s', self.contact.id),
            ('SELECT gid FROM res_groups_users_rel WHERE uid = %s ORDER BY gid', self.account.id),
            ('SELECT cid FROM res_company_users_rel WHERE user_id = %s ORDER BY cid', self.account.id),
            ('SELECT * FROM liwan_access_assignment WHERE user_id = %s ORDER BY id', self.account.id),
            ('SELECT * FROM res_users_deletion WHERE user_id = %s ORDER BY id', self.account.id),
            ("SELECT id, checksum FROM ir_attachment WHERE res_model = 'res.partner' AND res_id = %s ORDER BY id", self.contact.id),
            *((f'SELECT * FROM {table} WHERE {holder} = %s ORDER BY id', self.account.id) for table, holder in CREDENTIAL_TABLES),
        ):
            self.env.cr.execute(query, [key])
            rows.append((query, self.env.cr.fetchall()))
        return rows

    def model_writes(self):
        """``(label, call(env, user))``: every ORM write that changes USER, its contact, its access or its credentials."""
        def on_user(vals):
            return lambda env, user: user.with_env(env).write(vals)

        def on_contact(vals):
            return lambda env, user: user.partner_id.with_env(env).write(vals)
        group = self.env.ref('liwan_core.group_employee')
        rows = [
            ('user name', on_user({'name': 'Changed'})),
            ('user login', on_user({'login': 'changed@example.com'})),
            ('user email', on_user({'email': 'changed@example.com'})),
            ('user phone', on_user({'phone': '+966500000009'})),
            ('user mobile', on_user({'liwan_mobile': '+966500000009'})),
            ('user image', on_user({'image_1920': PNG})),
            ('user archive', on_user({'active': False})),
            ('user groups', on_user({'group_ids': [Command.link(group.id)]})),
            ('user companies', on_user({'company_ids': [Command.unlink(self.branch.id)]})),
            ('user password', on_user({'password': 'planted_password_123'})),
            ('user sessions', on_user({'liwan_session_version': 7})),
            ('user seat', on_user({'liwan_read_only': True})),
            ('user passkey', on_user({'auth_passkey_key_ids': [
                Command.create({'name': 'planted', 'credential_identifier': 'planted'}),
            ]})),
            ('user unlink', lambda env, user: user.with_env(env).unlink()),
            ('user queued deletion', lambda env, user: env['res.users.deletion'].create({'user_id': user.id})),
            ('group members', lambda env, user: group.with_env(env).write({'user_ids': [Command.link(user.id)]})),
            ('company members', lambda env, user: self.branch.with_env(env).write({'user_ids': [Command.unlink(user.id)]})),
            ('role', lambda env, user: env['liwan.access.assignment']._liwan_access_create(
                {'user_id': user.id, 'role_id': self.role.id, 'company_id': self.root.id},
            )),
            ('contact name', on_contact({'name': 'Changed'})),
            ('contact email', on_contact({'email': 'changed@example.com'})),
            ('contact phone', on_contact({'phone': '+966500000009'})),
            ('contact image', on_contact({'image_1920': PNG})),
            ('contact merge', lambda env, user: self.merge(env, user.partner_id)),
            ('contact merge into it', lambda env, user: self.merge(env, user.partner_id, keep=True)),
            ('reset link', lambda env, user: env['liwan.account.token']._liwan_issue(user.with_env(env), 'reset')),
            ('invitation', lambda env, user: env['liwan.account.token']._liwan_issue(user.with_env(env), 'invite')),
            ('sign-in code', lambda env, user: env['liwan.login.code'].create({
                'user_id': user.id, 'purpose': 'signin', 'channel': 'email', 'destination': 'x@example.com', 'code_hash': 'x',
                'expires_at': '2099-01-01', 'cooldown_until': '2026-01-01',
            })),
            ('remembered device', lambda env, user: env['liwan.login.device']._liwan_issue(user.with_env(env), 'planted')),
        ]
        if 'hr.employee' in self.env:
            employee = self.env['hr.employee'].create({'name': 'Team fence employee', 'company_id': self.root.id})
            rows += [
                ('employee link', lambda env, user: employee.with_env(env).write({'user_id': user.id})),
                ('employee resource link', lambda env, user: employee.resource_id.with_env(env).write({'user_id': user.id})),
            ]
        return rows

    def merge(self, env, contact, keep=False):
        other = self.env['res.partner'].create({'name': 'Duplicate', 'email': contact.email})
        pair = contact | other
        env['base.partner.merge.automatic.wizard']._merge(pair.ids, dst_partner=(contact if keep else other).with_env(env))

    def test_no_customer_write_reaches_the_account(self):
        """Each row is refused to the customer's administrator and to an anonymous visitor, elevated or not, while the
        elevated administrator still does the same to a person of the customer."""
        rows = self.model_writes()
        before = self.state()
        public = self.env.ref('base.public_user')
        for user, su in ((self.admin, False), (self.admin, True), (self.person, True), (public, True)):
            env = self.env(user=user.id, su=su, context={'allowed_company_ids': (self.root | self.branch).ids})
            for label, call in rows:
                with self.subTest(refused=label, by=user.login, sudo=su):
                    with self.assertRaises(UserError), self.env.cr.savepoint(), mute_logger('odoo.sql_db'):
                        call(env, self.account)
                        self.env.flush_all()
                    self.assertEqual(self.state(), before)
        env = self.env(user=self.admin.id, su=True)
        for number, (label, call) in enumerate(rows):
            target = new_test_user(
                self.env, login=f'team_target_{number}', groups='base.group_user', company_id=self.root.id,
                company_ids=[Command.set((self.root | self.branch).ids)],
            )
            with self.subTest(allowed=label), closing(self.env.cr.savepoint()):
                call(env, target)
                self.env.flush_all()
            self.env.invalidate_all()
            self.env.registry.clear_all_caches()

    def test_no_customer_operation_reaches_the_account(self):
        """The account services, as the customer's administrator: disable, reactivate, roles, seat, links, memberships."""
        service = self.service.with_user(self.admin).with_company(self.root)
        account = self.account.with_env(service.env)
        assignments = [{'role_id': self.role.id, 'company_id': self.root.id}]

        def version():
            return service._liwan_user_version(self.account)
        before = self.state()
        for label, call in (
            ('roles', lambda: service._liwan_replace_assignments(account, assignments, version())),
            ('disable', lambda: service._liwan_disable_user(account, version())),
            ('reactivate', lambda: service._liwan_reactivate_user(account, version())),
            ('seat', lambda: service._liwan_set_seat(account, version(), read_only=True)),
            ('reset link', lambda: service._liwan_send_reset_link(account, version())),
            ('second step', lambda: service._liwan_reset_second_step(account, version())),
            ('invite again', lambda: service._liwan_invite_account('Taken', LOGIN, assignments)),
            ('invitation resend', lambda: service._liwan_resend_invitation(account, version())),
            ('invitation login', lambda: service._liwan_change_invitation_login(account, 'x@example.com', version())),
            ('invitation cancel', lambda: service._liwan_cancel_invitation(account, version())),
            ('membership add', lambda: service._liwan_add_membership(LOGIN, [], company_id=self.branch.id)),
            ('membership roles', lambda: service._liwan_replace_membership_roles(self.account.id, [], 'x', company_id=self.branch.id)),
            ('membership remove', lambda: service._liwan_remove_membership(self.account.id, company_id=self.branch.id)),
            ('branch roles', lambda: service._liwan_update_user_branch_access(
                account, service._liwan_user_branch_version(self.account), [{'id': self.branch.id, 'role_ids': [self.role.id]}],
            )),
        ):
            with self.subTest(refused=label):
                with self.assertRaises(UserError), self.env.cr.savepoint():
                    call()
                self.assertEqual(self.state(), before)

    def test_nothing_signs_the_account_in(self):
        """No password, no public reset link, no sign-in code by mail or SMS."""
        # With a sender only the missing address refuses the code: the login of the account is an email address.
        self.env['ir.config_parameter'].set_param('mail.default.from', 'LiwanOS <no-reply@example.test>')
        self.assertEqual(self.account._liwan_account_address(), '')
        before = self.state()
        for password in ('', False, None, 'admin', LOGIN):
            with self.subTest(password=password), self.assertRaises(AccessDenied), mute_logger('odoo.addons.base.models.res_users'):
                self.env['res.users'].with_user(self.account)._check_credentials(
                    {'type': 'password', 'login': LOGIN, 'password': password}, {'interactive': True},
                )
        public = self.env(user=self.env.ref('base.public_user').id)
        for login in (LOGIN, LOGIN.upper()):
            public['liwan.access.service']._liwan_request_password_reset(login)
        for channel in ('email', 'sms'):
            with self.subTest(channel=channel):
                outcome = self.service._liwan_codes()._liwan_issue(self.account, channel)
                self.assertEqual(outcome.error, 'channel_unavailable')
        self.assertEqual(self.state(), before)

    def own_credentials(self):
        """``(label, call(env, account))``: every way an account gives itself something that signs it in."""
        def on_user(vals):
            return lambda env, user: user.with_env(env).write(vals)
        rows = [
            ('login', on_user({'login': 'visitor@example.com'})),
            ('password', on_user({'password': 'visitor_password_123'})),
            ('password change', lambda env, user: user.with_env(env)._change_password('visitor_password_123')),
            ('email', on_user({'email': 'visitor@example.com'})),
            ('contact email', lambda env, user: user.partner_id.with_env(env).write({'email': 'visitor@example.com'})),
            ('mobile', lambda env, user: env['liwan.access.service']._liwan_send_mobile_code('+966500000009')),
            ('api key', lambda env, user: env['res.users.apikeys']._generate(None, 'visitor', None)),
            ('passkey', lambda env, user: env['auth.passkey.key'].create({'name': 'visitor', 'credential_identifier': 'visitor'})),
            ('passkey ceremony', on_user({'auth_passkey_key_ids': [
                Command.create({'name': 'visitor', 'credential_identifier': 'visitor'}),
            ]})),
            ('reset link', lambda env, user: env['liwan.account.token']._liwan_issue(user.with_env(env), 'reset')),
            ('sign-in code', lambda env, user: env['liwan.login.code'].create({
                'user_id': user.id, 'purpose': 'signin', 'channel': 'email', 'destination': 'x@example.com', 'code_hash': 'x',
                'expires_at': '2099-01-01', 'cooldown_until': '2026-01-01',
            })),
            ('remembered device', lambda env, user: env['liwan.login.device']._liwan_issue(user.with_env(env), 'visitor')),
            ('contact merge', lambda env, user: self.merge(env, user.partner_id)),
        ]
        if 'totp_secret' in self.env['res.users']._fields:
            rows += [
                ('second step', on_user({'totp_secret': 'A' * 32})),
                ('trusted device', lambda env, user: env['auth_totp.device']._generate('browser', 'visitor', None)),
            ]
        return rows

    def test_the_account_gives_itself_no_credential(self):
        """A visitor signed in as the account leaves nothing behind that signs in, elevated or not."""
        self.assertFalse(self.account.email)
        before = self.state()
        for su in (False, True):
            env = self.env(user=self.account.id, su=su)
            for label, call in self.own_credentials():
                with self.subTest(refused=label, sudo=su):
                    with self.assertRaises(UserError), self.env.cr.savepoint():
                        call(env, self.account)
                        self.env.flush_all()
                    self.assertEqual(self.state(), before)

    def test_a_visit_keeps_its_preferences_and_its_sign_in_log(self):
        for su in (False, True):
            account = self.account.with_env(self.env(user=self.account.id, su=su))
            account.write({'tz': 'Asia/Riyadh', 'signature': 'Visit'})
            account.write({'lang': 'en_US', 'login': LOGIN, 'email': False})
            account.partner_id.write({'tz': 'Asia/Aden', 'email': False})
            logged = self.env['res.users.log'].search_count([('create_uid', '=', self.account.id)])
            account._update_last_login()
            self.assertEqual(self.env['res.users.log'].search_count([('create_uid', '=', self.account.id)]), logged + 1)
        self.assertEqual(self.account.tz, 'Asia/Aden')
        device = self.env['res.device.log'].with_user(self.account).sudo().create({
            'session_identifier': 'visit', 'user_id': self.account.id, 'first_activity': '2026-01-01', 'last_activity': '2026-01-01',
        })
        self.assertEqual(device.user_id, self.account)

    def test_the_system_still_writes_the_account_and_ends_its_sessions(self):
        self.account.write({'name': 'Vendor team renamed'})
        self.assertEqual(self.contact.name, 'Vendor team renamed')
        self.account._liwan_access_write({'liwan_session_version': 3}, 'access.users.disable')
        self.assertEqual(self.account.liwan_session_version, 3)

    def test_another_support_account_still_manages_its_own_sign_in(self):
        other = new_test_user(self.env, login='team_own_support', groups='liwan_core.group_vendor_support')
        env = self.env(user=other.id, su=True)
        own = other.with_env(env)
        password = self.password_of(other)
        own.write({'password': 'other_support_password_123', 'email': 'other_support@example.com'})
        self.assertNotEqual(self.password_of(other), password)
        self.assertEqual(other.partner_id.email, 'other_support@example.com')
        self.assertTrue(env['res.users.apikeys']._generate(None, 'own key', None))
        self.assertEqual(env['auth.passkey.key'].create({'name': 'own', 'credential_identifier': 'own'}).create_uid, other)

    def test_a_link_the_caller_may_not_read_decides_nothing_but_the_values_it_writes(self):
        """The fence answers instead of raising: the caller's own rights then decide the write."""
        assignment = self.env['liwan.access.assignment'].search([('user_id', '=', self.admin.id)], limit=1)
        unread = assignment.with_user(self.person)
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            unread.user_id.ids  # noqa: B018
        self.env.invalidate_all()
        for vals in ({'role_id': self.role.id}, {'user_id': self.person.id}, {}, None):
            with self.subTest(vals=vals):
                unread._liwan_fence_support(vals)
        with self.assertRaises(AccessError) as caught:
            unread._liwan_fence_support({'user_id': self.account.id})
        self.assertEqual(caught.exception.code, 'protected_user')
        for value, named in (
            (self.account.id, True), (self.account, True), ([self.account.id], True), ([Command.set(self.account.ids)], True),
            ([Command.link(self.account.id)], True), ([Command.unlink(self.account.id)], True),
            (self.person.id, False), (False, False), ([Command.clear()], False), ([Command.create({'name': 'x'})], False),
        ):
            with self.subTest(value=value):
                self.assertEqual(_names_id(value, self.account.id), named)
        # The number of a command is not an id.
        self.assertFalse(_names_id([Command.set([99])], Command.SET))

    def test_another_support_account_does_not_change_it(self):
        other = new_test_user(self.env, login='team_other_support', groups='liwan_core.group_vendor_support')
        before = self.state()
        for su in (False, True):
            env = self.env(user=other.id, su=su)
            for call in (
                lambda: self.account.with_env(env).write({'login': 'moved'}),
                lambda: self.contact.with_env(env).write({'name': 'moved'}),
            ):
                with self.subTest(sudo=su), self.assertRaises(AccessError):
                    call()
        self.assertEqual(self.state(), before)
