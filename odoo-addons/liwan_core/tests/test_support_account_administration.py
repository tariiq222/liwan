# Part of Odoo. See LICENSE file for full copyright and licensing details.
from contextlib import closing
from datetime import timedelta
from unittest import mock

from odoo import fields
from odoo.exceptions import AccessError
from odoo.fields import Command
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import SQL

from odoo.addons.liwan_core.models.access_branch import BRANCH_POLICY_MARKER
from odoo.addons.liwan_core.models.access_service import (
    ACCOUNT_ADMINISTRATION_PERMISSIONS,
    SUPPORT_ROLE,
    LiwanAccessRule,
)
from odoo.addons.liwan_core.models.protected_write import marked

REFUSAL = ('forbidden', 403)
SCOPE = 'fence_probe'
# Without sudo, the protected write of ``res.company`` in this addon refuses these rows before the fence is reached.
REFUSED_BEFORE_THE_FENCE = ('company branch mode', 'company self-grant policy', 'company support approval settings')
# Every table that says who has an account, what it may do and how it signs in.
IDENTITY_TABLES = (
    'res_users', 'res_groups', 'res_groups_users_rel', 'res_groups_implied_rel', 'res_company_users_rel',
    'liwan_access_role', 'liwan_access_role_permission_rel', 'liwan_access_permission', 'liwan_access_assignment',
    'liwan_access_branch_rule', 'liwan_access_branch_role_rel', 'liwan_access_branch_strict',
    'liwan_account_token', 'liwan_login_code', 'liwan_login_device', 'res_users_apikeys', 'res_users_deletion',
    'ir_model_access', 'ir_rule', 'rule_group_rel',
)
IDENTITY_COLUMNS = (
    ('res_partner', ('id', 'email')),
    ('res_company', ('id', 'liwan_branch_access_mode', 'liwan_self_grant_policy', 'liwan_support_approval_settings')),
)


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestSupportAccountAdministration(TransactionCase):
    """Vendor support reads the customer's users and roles; it adds no person and changes no account or role."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.branch = cls.env['res.company'].create({'name': 'Support branch', 'parent_id': cls.company.id})
        cls.both = cls.company | cls.branch
        cls.service = cls.env['liwan.access.service']
        cls.support = cls._user('accounts_support', groups='liwan_core.group_vendor_support')
        cls.admin = cls._user('accounts_admin')
        cls.person = cls._user('accounts_person')
        cls.pending = cls._user('accounts_pending')
        cls.stopped = cls._user('accounts_stopped')
        cls.newcomer = cls._user('accounts_newcomer', home=cls.branch, companies=cls.branch)
        cls.member = cls._user('accounts_member', home=cls.branch)
        cls.employee_role = cls.env.ref('liwan_core.role_employee')
        cls.role, cls.spare_role = cls.env['liwan.access.role'].create([
            {'name_ar': 'دور لا يغيّره الدعم', 'company_id': cls.company.id},
            {'name_ar': 'دور بلا أحد', 'company_id': cls.company.id},
        ])
        Assignment = cls.env['liwan.access.assignment']
        Assignment.create({
            'user_id': cls.admin.id, 'role_id': cls.env.ref('liwan_core.role_system_admin').id, 'company_id': cls.company.id,
        })
        cls.assignment = Assignment.create({
            'user_id': cls.person.id, 'role_id': cls.role.id, 'company_id': cls.company.id,
        })
        for user in (cls.newcomer, cls.member):
            Assignment.create({'user_id': user.id, 'role_id': cls.employee_role.id, 'company_id': cls.branch.id})
        cls.stopped.active = False
        cls.invitation = cls.service._liwan_tokens()._liwan_issue(cls.pending, 'invite')[0]
        cls.device = cls.service._liwan_devices()._liwan_issue(cls.person, 'browser')[0]
        cls.env['res.users.apikeys'].with_user(cls.person).sudo()._generate('rpc', 'Key', False)
        cls.api_key = cls.env['res.users.apikeys'].search([('user_id', '=', cls.person.id)])
        cls.rule = cls.env['liwan.access.branch.rule'].create({'company_id': cls.company.id, 'branch_id': cls.branch.id})
        # One group that opens something (it implies the administrator group) and one that opens nothing.
        cls.admin_group = cls.env.ref('liwan_core.group_access_admin')
        cls.wrapper_group, cls.feature_group = cls.env['res.groups'].create([
            {'name': 'Fence wrapper', 'implied_ids': [Command.link(cls.admin_group.id)]}, {'name': 'Fence feature'},
        ])
        cls.probe_model = cls.env.ref('base.model_res_partner_category')
        cls.access = cls.env['ir.model.access'].create({
            'name': 'Fence access', 'model_id': cls.probe_model.id, 'group_id': cls.admin_group.id, 'perm_read': True,
        })
        cls.record_rule = cls.env['ir.rule'].create({
            'name': 'Fence rule', 'model_id': cls.probe_model.id, 'groups': [Command.link(cls.admin_group.id)],
            'domain_force': '[(1, "=", 1)]',
        })
        cls.contact = cls.env['res.partner'].create({'name': 'Contact', 'email': 'contact@example.com'})
        cls.person.partner_id.email = 'accounts_person@example.com'

    @classmethod
    def _user(cls, login, groups='base.group_user', home=None, companies=None):
        return new_test_user(
            cls.env, login=login, groups=groups, company_id=(home or cls.company).id,
            company_ids=[Command.set((companies or cls.both).ids)],
        )

    def setUp(self):
        super().setUp()
        service = type(self.service)
        definitions = service._liwan_branch_strict_definitions
        self.patch(service, '_liwan_branch_strict_definitions', lambda model: {**definitions(model), SCOPE: ('fence.', ())})
        self.patch(type(self.env['liwan.account.mail']), '_liwan_send', lambda model, token, raw: None)

    def env_of(self, user, su=False):
        return self.env(user=user.id, su=su, context={'allowed_company_ids': self.both.ids})

    def assert_refused(self, call, label=None):
        with self.assertRaises(LiwanAccessRule, msg=label) as caught:
            call()
        self.assertEqual((caught.exception.code, caught.exception.status), REFUSAL, label)

    def assert_access_refused(self, call, label=None):
        with self.assertRaises(AccessError, msg=label) as caught:
            call()
        self.assertIs(type(caught.exception), AccessError, label)

    def state(self):
        """A digest of every identity table."""
        self.env.flush_all()
        sources = [(table, SQL.identifier(table)) for table in IDENTITY_TABLES] + [
            (table, SQL('(SELECT %s FROM %s)', SQL(', ').join(map(SQL.identifier, columns)), SQL.identifier(table)))
            for table, columns in IDENTITY_COLUMNS
        ]
        digests = {}
        for table, source in sources:
            self.env.cr.execute(SQL("SELECT md5(string_agg(line::text, '|' ORDER BY line::text)) FROM %s line", source))
            digests[table] = self.env.cr.fetchone()[0]
        return digests

    # --- what support is refused -----------------------------------------------------------------------------

    def service_operations(self):
        """Every operation of the access service on accounts, memberships and policies: ``(label, call)``."""
        def on_service(name, *arguments):
            return name, lambda env: getattr(env['liwan.access.service'], name)(*arguments)

        def grant(role, company=self.company):
            return [{'role_id': role.id, 'company_id': company.id}]

        def version(user):
            return self.service._liwan_user_version(user)
        policy = self.service._liwan_branch_policy_version()
        return [
            on_service('_liwan_invite_account', 'Invitee', 'accounts.invitee@example.com', grant(self.employee_role)),
            on_service('_liwan_resend_invitation', self.pending, version(self.pending)),
            on_service('_liwan_change_invitation_login', self.pending, 'accounts.moved@example.com', version(self.pending)),
            on_service('_liwan_cancel_invitation', self.pending, version(self.pending)),
            on_service('_liwan_replace_assignments', self.person, grant(self.employee_role), version(self.person)),
            on_service('_liwan_send_reset_link', self.person, version(self.person)),
            on_service('_liwan_reset_second_step', self.person, version(self.person)),
            on_service('_liwan_forget_devices', self.person),
            on_service('_liwan_disable_user', self.person, version(self.person)),
            on_service('_liwan_reactivate_user', self.stopped, version(self.stopped)),
            on_service('_liwan_add_membership', self.newcomer.login, grant(self.employee_role)),
            on_service(
                '_liwan_replace_membership_roles', self.member.id, grant(self.employee_role),
                self.service._liwan_membership_version(self.member, self.company),
            ),
            on_service('_liwan_remove_membership', self.member.id),
            on_service(
                '_liwan_update_user_branch_access', self.person, self.service._liwan_user_branch_version(self.person),
                [{'id': self.branch.id, 'role_ids': [self.employee_role.id]}],
            ),
            on_service('_liwan_update_branch_policy', policy, 'isolated', []),
            on_service('_liwan_apply_branch_preset', policy, 'group_of_companies'),
            on_service('_liwan_set_self_grant_policy', self.service._liwan_access_policy_version(), 'allowed'),
            on_service('_liwan_set_support_approval_settings', self.service._liwan_access_policy_version(), True),
            on_service('_liwan_set_branch_strict', SCOPE, True),
        ]

    def role_writes(self):
        """The protected writes of roles and assignments, which the role routes call: ``(label, call)``."""
        values = {'user_id': self.person.id, 'role_id': self.employee_role.id, 'company_id': self.company.id}

        def role(env):
            return self.role.with_env(env)
        return [
            ('role create', lambda env: env['liwan.access.role']._liwan_access_create({'name_ar': 'دور جديد'})),
            ('role write', lambda env: role(env)._liwan_access_write({'description': 'Changed'})),
            ('role unlink', lambda env: self.spare_role.with_env(env)._liwan_access_unlink()),
            ('assignment create', lambda env: env['liwan.access.assignment']._liwan_access_create(values)),
            ('assignment write', lambda env: self.assignment.with_env(env)._liwan_access_write({'role_id': self.employee_role.id})),
            ('assignment unlink', lambda env: self.assignment.with_env(env)._liwan_access_unlink()),
        ]

    def model_writes(self):
        """The generic ORM on every table a later route could reach, stock side effects included: ``(label, call)``."""
        expiry = fields.Datetime.now() + timedelta(days=1)
        permission = self.env['liwan.access.permission'].search([('key', '=', 'access.users.read')])

        def write(label, record, vals):
            return label, lambda env: record.with_env(env).write(vals)

        def under_policy(call):
            """CALL with the branch policy open, as the policy operation opens it."""
            def run(env):
                with marked(env, {BRANCH_POLICY_MARKER: {self.company.id}}):
                    return call(env)
            return run
        code = {
            'user_id': self.person.id, 'channel': 'email', 'destination': 'accounts_person@example.com',
            'code_hash': 'x', 'expires_at': expiry, 'cooldown_until': expiry,
        }
        return [
            ('user create', lambda env: env['res.users'].create({'name': 'New', 'login': 'accounts_new'})),
            write('user disable', self.person, {'active': False}),
            write('user login', self.person, {'login': 'accounts_renamed'}),
            write('user password', self.person, {'password': 'another_password_123'}),
            write('user name', self.person, {'name': 'Renamed'}),
            write('user groups', self.person, {'group_ids': [Command.link(self.admin_group.id)]}),
            write('user companies', self.person, {'company_ids': [Command.unlink(self.branch.id)]}),
            # An account support can read, so the fence answers in every install; for one it cannot read see
            # ``test_support_cannot_delete_an_account_it_cannot_read``.
            ('user unlink', lambda env: self.stopped.with_env(env).unlink()),
            ('user deletion queued', lambda env: env['res.users.deletion'].create({'user_id': self.person.id})),
            write('contact email', self.person.partner_id, {'email': 'redirected@example.com'}),
            write('contact email emptied', self.person.partner_id, {'email': False}),
            write('contact taken by an account', self.contact, {'user_ids': [Command.link(self.person.id)]}),
            write('group members', self.admin_group, {'user_ids': [Command.link(self.person.id)]}),
            write('group implication', self.feature_group, {'implied_ids': [Command.link(self.admin_group.id)]}),
            write('group implied by', self.admin_group, {'implied_by_ids': [Command.link(self.feature_group.id)]}),
            ('group create', lambda env: env['res.groups'].create({
                'name': 'Fence new', 'implied_ids': [Command.link(self.admin_group.id)],
                'user_ids': [Command.link(self.person.id)],
            })),
            ('group unlink', lambda env: self.wrapper_group.with_env(env).unlink()),
            write('group record rules', self.feature_group, {'rule_groups': [Command.link(self.record_rule.id)]}),
            write('company members', self.company, {'user_ids': [Command.link(self.newcomer.id)]}),
            write('company branch mode', self.company, {'liwan_branch_access_mode': 'isolated'}),
            write('company self-grant policy', self.company, {'liwan_self_grant_policy': 'allowed'}),
            write('company support approval settings', self.company, {'liwan_support_approval_settings': True}),
            write('permission write', permission, {'sensitive': not permission.sensitive}),
            ('permission create', lambda env: env['liwan.access.permission'].create({
                'key': 'fence.items.read', 'name_ar': 'Probe', 'domain': 'fence', 'resource': 'items', 'action': 'read',
                'group_xmlid': 'liwan_core.group_access_admin', 'description_ar': 'Probe',
            })),
            ('branch rule write', under_policy(lambda env: self.rule.with_env(env).write({'inherit': True}))),
            ('branch rule unlink', under_policy(lambda env: self.rule.with_env(env).unlink())),
            ('branch strict create', under_policy(
                lambda env: env['liwan.access.branch.strict'].create({'company_id': self.company.id, 'scope': SCOPE}),
            )),
            ('link create', lambda env: env['liwan.account.token']._liwan_issue(self.person, 'reset')),
            write('link write', self.invitation, {'expires_at': expiry}),
            ('sign-in code create', lambda env: env['liwan.login.code'].create(code)),
            ('device create', lambda env: env['liwan.login.device']._liwan_issue(self.person, 'planted')),
            write('device write', self.device, {'expires_at': expiry}),
            ('device unlink', lambda env: self.device.with_env(env).unlink()),
            ('API key unlink', lambda env: self.api_key.with_env(env).unlink()),
            ('access right create', lambda env: env['ir.model.access'].create({
                'name': 'Fence new access', 'model_id': self.probe_model.id, 'group_id': self.admin_group.id,
                'perm_write': True,
            })),
            write('access right write', self.access, {'perm_write': True}),
            ('access right unlink', lambda env: self.access.with_env(env).unlink()),
            ('record rule create', lambda env: env['ir.rule'].create({
                'name': 'Fence new rule', 'model_id': self.probe_model.id, 'domain_force': '[(1, "=", 1)]',
                'groups': [Command.link(self.admin_group.id)],
            })),
            write('record rule write', self.record_rule, {'domain_force': '[(0, "=", 1)]'}),
            ('record rule unlink', lambda env: self.record_rule.with_env(env).unlink()),
        ]

    def test_support_is_refused_every_change_the_customers_administrator_makes(self):
        """Each row is refused to support, with sudo and without, and changes something for the customer's administrator.

        With sudo the fence refuses every row; without it, the protected company write answers three rows first.

        The access service answers the administrator as such. The generic ORM is closed to people, so those rows run in
        the administrator's elevated environment, the one stock side effects and services run in.
        """
        customer, elevated = self.env_of(self.admin), self.env_of(self.admin, su=True)
        rows = [
            *((label, call, customer) for label, call in self.service_operations() + self.role_writes()),
            *((label, call, elevated) for label, call in self.model_writes()),
        ]
        before = self.state()
        # Whatever capability it still carries.
        with mock.patch.object(type(self.service), '_liwan_has_capability', lambda *args, **kwargs: True):
            for su in (False, True):
                env = self.env_of(self.support, su)
                for label, call, _allowed in rows:
                    with self.subTest(refused=label, sudo=su):
                        refused_earlier = not su and label in REFUSED_BEFORE_THE_FENCE
                        check = self.assert_access_refused if refused_earlier else self.assert_refused
                        check(lambda: call(env), label)
                        self.assertEqual(self.state(), before)
        for label, call, allowed in rows:
            with self.subTest(allowed=label):
                # The savepoint takes the change back; the caches it filled go with it.
                with closing(self.env.cr.savepoint()):
                    call(allowed)
                    self.assertNotEqual(self.state(), before)
                self.env.invalidate_all()
                self.env.registry.clear_all_caches()

    def test_support_cannot_delete_an_account_it_cannot_read(self):
        """Without sudo the refusing layer is not pinned: stock ``mail`` reads the contact of a deleted user before the
        fence, so where it is installed the read rule answers first, and elsewhere the fence does.
        """
        before = self.state()
        with self.subTest(sudo=False):
            with self.assertRaises(AccessError):
                self.newcomer.with_env(self.env_of(self.support)).unlink()
            self.assertEqual(self.state(), before)
        with self.subTest(sudo=True):
            self.assert_refused(lambda: self.newcomer.with_env(self.env_of(self.support, su=True)).unlink())
            self.assertEqual(self.state(), before)

    def test_support_gives_itself_nothing(self):
        for su in (False, True):
            env = self.env_of(self.support, su)
            own = self.support.with_env(env)
            for vals in (
                {'group_ids': [Command.link(self.admin_group.id)]}, {'login': 'accounts_other'},
                {'company_ids': [Command.unlink(self.branch.id)]},
            ):
                with self.subTest(vals=vals, sudo=su):
                    self.assert_refused(lambda: own.write(vals))
            with self.subTest(sudo=su):
                self.assert_refused(lambda: self.admin_group.with_env(env).write({'user_ids': [Command.link(own.id)]}))

    def test_support_neither_leaves_its_group_nor_takes_more(self):
        support_group = self.env.ref('liwan_core.group_vendor_support')
        system_group = self.env.ref('base.group_system')
        company = self.env['res.company'].create({'name': 'Not joined by support', 'parent_id': self.company.id})
        before = self.state()
        for su in (False, True):
            env = self.env_of(self.support, su)
            own = self.support.with_env(env)
            for label, record, vals in (
                ('leaves the support group', own, {'group_ids': [Command.unlink(support_group.id)]}),
                ('takes system on itself', own, {'group_ids': [Command.link(system_group.id)]}),
                ('takes system on the group', system_group, {'user_ids': [Command.link(own.id)]}),
                ('is removed on the group', support_group, {'user_ids': [Command.unlink(own.id)]}),
                ('joins a company', own, {'company_ids': [Command.link(company.id)]}),
            ):
                with self.subTest(refused=label, sudo=su):
                    self.assert_refused(lambda: record.with_env(env).write(vals), label)
                    self.assertEqual(self.state(), before)

    def test_support_takes_no_legacy_capability_from_an_unmanaged_account(self):
        """Empty roles for an account without any write nothing through the ORM: only the raw managed mark."""
        legacy = self._user('accounts_legacy')

        def replace(env):
            env['liwan.access.service']._liwan_replace_assignments(legacy.with_env(env), [])
        before = self.state()
        with mock.patch.object(type(self.service), '_liwan_has_capability', lambda *args, **kwargs: True):
            for su in (False, True):
                with self.subTest(sudo=su):
                    self.assert_refused(lambda: replace(self.env_of(self.support, su)))
                    self.assertEqual(self.state(), before)
        replace(self.env_of(self.admin))
        self.assertTrue(legacy.liwan_access_managed)

    def test_support_merges_no_contact_that_has_an_account(self):
        """The merge repoints the account of a contact with raw SQL, so the fence never sees it."""
        partner = self.person.partner_id
        pairs = [(partner, self.contact), (self.contact, partner)]

        def merge(env, source, destination):
            wizard = env['base.partner.merge.automatic.wizard']
            wizard._merge((source | destination).ids, destination.with_env(env))
        before = self.state()
        for su in (False, True):
            for source, destination in pairs:
                with self.subTest(destination=destination.name, sudo=su):
                    self.assert_refused(lambda: merge(self.env_of(self.support, su), source, destination))
                    self.assertEqual(self.state(), before)
        merge(self.env_of(self.admin, su=True), partner, self.contact)
        self.assertEqual(self.person.partner_id, self.contact)

    def test_support_merges_contacts_without_accounts(self):
        other = self.env['res.partner'].create({'name': 'Duplicate', 'email': 'contact@example.com'})
        wizard = self.env_of(self.support, su=True)['base.partner.merge.automatic.wizard']
        wizard._merge((other | self.contact).ids, self.contact.with_env(wizard.env))
        self.assertFalse(other.exists())
        self.assertTrue(self.contact.exists())

    # --- what support keeps ----------------------------------------------------------------------------------

    def test_the_support_role_reads_and_holds_no_account_administration(self):
        keys = self.service._liwan_builtin_role_grants()[SUPPORT_ROLE]
        self.assertFalse(keys & ACCOUNT_ADMINISTRATION_PERMISSIONS)
        self.assertLessEqual({'access.users.read', 'access.roles.read', 'access.audit.read'}, keys)
        stored = set(self.env.ref(SUPPORT_ROLE).permission_ids.mapped('key'))
        self.assertFalse(stored & ACCOUNT_ADMINISTRATION_PERMISSIONS)

    def test_support_keeps_its_own_account(self):
        env = self.env_of(self.support)
        own = env.user
        own.write({'tz': 'Asia/Riyadh', 'name': 'Support renamed', 'email': 'support@example.com'})
        self.assertEqual((own.tz, own.name, own.partner_id.email), ('Asia/Riyadh', 'Support renamed', 'support@example.com'))
        own._change_password('another_password_123')
        own.write({'liwan_mobile': '+966590000077'})
        self.assertEqual(own.liwan_mobile, '+966590000077')
        service = env['liwan.access.service']
        device = service._liwan_devices()._liwan_issue(own, 'own browser')[0]
        service._liwan_forget_devices(own)
        self.assertTrue(device.revoked_at)

    def test_support_keeps_what_changes_no_other_account(self):
        env = self.env_of(self.support, su=True)
        # Stock writes the address a contact already has; the use of a device is stamped before its account is known.
        self.person.partner_id.with_env(env).write({'email': 'accounts_person@example.com'})
        self.device.with_env(env).write({'last_used_at': fields.Datetime.now()})
        self.contact.with_env(env).write({'email': 'moved@example.com'})
        self.assertEqual(self.contact.email, 'moved@example.com')

    def test_support_turns_a_feature_group_on_and_off_for_everyone(self):
        """The way stock switches milestones, currencies or warehouses: a group that opens nothing."""
        env = self.env_of(self.support, su=True)
        everyone, feature = env.ref('base.group_user'), self.feature_group.with_env(env)
        everyone.write({'implied_ids': [Command.link(feature.id)]})
        self.assertIn(feature, everyone.implied_ids)
        feature.write({'user_ids': [Command.link(self.person.id)]})
        everyone.write({'implied_ids': [Command.unlink(feature.id)]})
        feature.write({'user_ids': [Command.clear()]})
        self.assertNotIn(feature, everyone.implied_ids)
        self.assertFalse(feature.user_ids)

    def test_support_creates_a_company_and_its_machine_accounts_follow(self):
        machine_group = self.env['res.groups'].create({'name': 'Support test machine'})
        machine = self.env['res.users'].create({
            'name': 'Machine', 'login': 'accounts_machine', 'group_ids': [Command.set(machine_group.ids)],
        })
        Company = self.env['res.company'].with_user(self.support)
        company = Company.create({'name': 'Created by support'})
        self.assertIn(company, self.support.company_ids)
        machine.with_user(self.support).write({'company_ids': [Command.link(company.id)]})
        self.assertIn(company, machine.company_ids)
        for call in (
            lambda: machine.with_user(self.support).write({'group_ids': [Command.link(self.env.ref('base.group_user').id)]}),
            lambda: Company.create({'name': 'With a member', 'user_ids': [Command.link(self.person.id)]}),
            lambda: self.person.with_user(self.support).write({'company_ids': [Command.link(company.id)]}),
        ):
            self.assert_refused(call)

    def test_the_system_and_the_people_of_the_customer_pass(self):
        for service in (self.service, self.service.with_user(self.person)):
            service._liwan_require_account_administrator()
        administrator = new_test_user(self.env, login='accounts_odoo_admin', groups='base.group_system')
        self.person.with_user(administrator).write({'name': 'Renamed by an Odoo administrator'})
        self.assertEqual(self.person.name, 'Renamed by an Odoo administrator')
