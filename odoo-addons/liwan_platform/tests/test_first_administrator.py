# Part of Odoo. See LICENSE file for full copyright and licensing details.
import threading
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.fields import Command
from odoo.tests import TransactionCase, new_test_user, tagged

from .test_first_administrator_employee import BEFORE, load_migration
from odoo.addons.liwan_platform.models.first_administrator import (
    EMAIL_VARIABLE,
    NAME_VARIABLE,
    UNDELIVERED_AFTER,
)

LOGIN = 'owner@acme.com.sa'
VALUES = {NAME_VARIABLE: 'Layla Owner', EMAIL_VARIABLE: LOGIN}
ORIGIN = 'https://work.acme.com.sa'


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestFirstAdministrator(TransactionCase):
    """The operator step that gives a non-SaaS workspace its first customer administrator."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.step = cls.env['liwan.first.administrator']
        cls.service = cls.env['liwan.access.service']
        cls.support = cls.env.ref('base.user_admin')
        cls.system_role = cls.env.ref('liwan_core.role_system_admin')
        cls.employee_role = cls.env.ref('liwan_core.role_employee')
        cls.tenant_profile = cls.env.ref('liwan_platform.tenant_profile')
        cls._set_mode('non_saas', 'local_policy')
        cls.env['ir.config_parameter'].set_param('mail.default.from', 'LiwanOS <no-reply@acme.com.sa>')
        cls.env['ir.config_parameter'].set_param('web.base.url', ORIGIN)

    @classmethod
    def _set_mode(cls, mode, source):
        # Fixture-only conversion; production ORM conversion is deliberately forbidden.
        cls.env.cr.execute(
            'UPDATE liwan_tenant_profile SET commercial_mode=%s, entitlement_source=%s, '
            'valid_until=NULL, commercial_valid_until=NULL WHERE id=%s',
            [mode, source, cls.tenant_profile.id],
        )
        cls.tenant_profile.invalidate_recordset()

    def _accounts(self):
        """Every account, contact and account link of the workspace."""
        self.env.flush_all()
        return tuple(
            set(self.env[model].with_context(active_test=False).search([]).ids)
            for model in ('res.users', 'res.partner', 'liwan.account.token')
        )

    def _assert_refused(self, values, *expected):
        before = self._accounts()
        with self.assertRaises(UserError) as caught:
            self.step._liwan_invite(values)
        for text in expected:
            self.assertIn(text, str(caught.exception))
        self.assertEqual(self._accounts(), before)
        return str(caught.exception)

    def _assert_nobody_invited(self, values, before, expected):
        user, message = self.step._liwan_invite(values)
        self.assertFalse(user)
        self.assertIn(expected, message)
        self.assertEqual(self._accounts(), before)

    def _tokens(self, user):
        return self.env['liwan.account.token'].search([('user_id', '=', user.id)], order='id')

    def _expire(self, user):
        self._tokens(user).expires_at = fields.Datetime.now() - timedelta(minutes=1)

    def _age(self, user, age):
        self.env.flush_all()
        self.env.cr.execute(
            'UPDATE liwan_account_token SET create_date=%s WHERE user_id=%s', [fields.Datetime.now() - age, user.id],
        )
        self.env.invalidate_all()

    def _run_postcommit(self):
        """Run the postcommit hooks, then the delivery threads they started (captured, not spawned)."""
        started = []

        class CapturedThread:
            def __init__(thread, target=None, args=(), name=None, daemon=None):
                thread.target, thread.args = target, args

            def start(thread):
                started.append(thread)

        self.env.flush_all()
        with patch.object(threading, 'Thread', CapturedThread), self.enter_registry_test_mode():
            self.env.cr.postcommit.run()
            for thread in started:
                thread.target(*thread.args)
        self.env.invalidate_all()

    def test_a_new_workspace_gets_exactly_one_invitation(self):
        users, partners, tokens = self._accounts()
        user, message = self.step._liwan_invite(VALUES)
        self.assertEqual(message, 'invitation sent')
        self.assertEqual((user.name, user.login, user.email), ('Layla Owner', LOGIN, LOGIN))
        self.assertEqual((user.active, user.company_id), (True, self.tenant_profile.root_company_id))
        self.assertEqual(user.liwan_access_assignment_ids.role_id, self.system_role | self.employee_role)
        self.assertFalse(self.service._liwan_is_vendor_support(user))
        self.env.cr.execute('SELECT password FROM res_users WHERE id = %s', [user.id])
        self.assertFalse(self.env.cr.fetchone()[0])
        self.assertEqual(self.service._liwan_awaiting_users(user), {user.id})
        after = self._accounts()
        self.assertEqual([len(now - then) for now, then in zip(after, (users, partners, tokens), strict=True)], [1, 1, 1])

    def test_a_live_invitation_stops_the_step_and_its_expiry_is_named(self):
        user, _message = self.step._liwan_invite(VALUES)
        expiry = self.service._liwan_invitation_states(user)[user.id]['expires_at']
        before = self._accounts()
        for values in (VALUES, {**VALUES, EMAIL_VARIABLE: 'other@acme.com.sa'}, {}):
            with self.subTest(values=values):
                self._assert_nobody_invited(values, before, expiry)
        self.assertTrue(user.active)
        self.assertFalse(self._tokens(user).revoked_at)

    def test_a_delivery_still_pending_long_after_it_was_issued_is_cancelled_and_sent_again(self):
        user, _message = self.step._liwan_invite(VALUES)
        self._age(user, UNDELIVERED_AFTER - timedelta(minutes=1))
        self._assert_nobody_invited(VALUES, self._accounts(), 'pending until')
        self._age(user, UNDELIVERED_AFTER + timedelta(minutes=1))
        self.assertEqual(self.step._liwan_invite(VALUES), (user, 'invitation sent'))
        old, new = self._tokens(user)
        self.assertTrue(old.revoked_at)
        self.assertFalse(new.revoked_at)

    def test_an_old_invitation_whose_email_left_still_stops_the_step(self):
        user, _message = self.step._liwan_invite(VALUES)
        self._tokens(user).delivery = 'sent'
        self._age(user, UNDELIVERED_AFTER + timedelta(minutes=1))
        self._assert_nobody_invited(VALUES, self._accounts(), 'pending until')

    def test_a_vendor_support_address_is_refused_without_its_value(self):
        self.support.write({'email': 'Support@Vendor.example', 'login': 'operator@vendor.example'})
        for address in ('support@vendor.example', 'Vendor <OPERATOR@vendor.example>'):
            with self.subTest(address=address):
                message = self._assert_refused({**VALUES, EMAIL_VARIABLE: address}, EMAIL_VARIABLE, 'vendor support')
                self.assertNotIn('vendor.example', message.lower())

    def test_an_address_that_has_an_account_is_refused_and_a_failed_invitation_stays(self):
        branch = self.env['res.company'].create({
            'name': 'First admin branch', 'parent_id': self.tenant_profile.root_company_id.id,
        })
        new_test_user(self.env, login='taken@acme.com.sa', groups='base.group_user')
        new_test_user(
            self.env, login='elsewhere@acme.com.sa', groups='base.group_user',
            company_id=branch.id, company_ids=[Command.set(branch.ids)],
        )
        invitee, _message = self.step._liwan_invite(VALUES)
        self._expire(invitee)
        for address in ('taken@acme.com.sa', 'elsewhere@acme.com.sa'):
            with self.subTest(address=address):
                message = self._assert_refused(
                    {**VALUES, EMAIL_VARIABLE: address}, EMAIL_VARIABLE, 'already belongs to an account',
                )
                self.assertNotIn(address, message)
                self.assertTrue(invitee.active)
                self.assertFalse(self._tokens(invitee).revoked_at)

    def test_an_old_upper_case_login_gets_no_second_account(self):
        new_test_user(self.env, login='Owner@Acme.com.sa', groups='base.group_user')
        self._assert_refused(VALUES, EMAIL_VARIABLE, 'already belongs to an account')

    def test_an_expired_invitation_is_cancelled_and_sent_again_to_the_same_account(self):
        user, _message = self.step._liwan_invite(VALUES)
        self._expire(user)
        users, partners, tokens = self._accounts()
        self.assertEqual(self.step._liwan_invite(VALUES), (user, 'invitation sent'))
        after = self._accounts()
        self.assertEqual((after[0], after[1], len(after[2] - tokens)), (users, partners, 1))
        old, new = self._tokens(user)
        self.assertTrue(old.revoked_at)
        self.assertFalse(new.revoked_at)
        self.assertTrue(user.active)
        self.assertEqual(user.liwan_access_assignment_ids.role_id, self.system_role | self.employee_role)
        actions = self.env['liwan.access.audit'].search([('target_type', '=', 'user'), ('target_id', '=', user.id)]).mapped('action')
        self.assertEqual((actions.count('user.invited'), actions.count('user.invitation_cancelled')), (2, 1))

    def test_an_expired_invitation_gives_way_to_a_corrected_address(self):
        old, _message = self.step._liwan_invite(VALUES)
        self._expire(old)
        self._assert_refused({}, NAME_VARIABLE)
        self.assertTrue(old.active)
        new, _message = self.step._liwan_invite({**VALUES, EMAIL_VARIABLE: 'corrected@acme.com.sa'})
        self.assertNotEqual(new, old)
        self.assertEqual((old.active, new.active, new.login), (False, True, 'corrected@acme.com.sa'))
        self.assertTrue(self._tokens(old).revoked_at)

    def test_an_invitee_who_accepted_administers_the_workspace(self):
        user, _message = self.step._liwan_invite(VALUES)
        self._tokens(user).consumed_at = fields.Datetime.now()
        self._expire(user)
        self._assert_nobody_invited(VALUES, self._accounts(), 'already administers')

    def test_a_customer_administrator_stops_the_step_and_other_accounts_do_not(self):
        person = new_test_user(self.env, login='first_admin_person', groups='base.group_user')
        self.assertTrue(self.service._liwan_is_vendor_support(self.support))
        with self.env.cr.savepoint() as savepoint:
            self.assertTrue(self.step._liwan_invite(VALUES)[0])
            savepoint.rollback()
        self.env.invalidate_all()
        self.service._liwan_replace_assignments(
            person, [{'role_id': self.system_role.id, 'company_id': person.company_id.id}],
        )
        before = self._accounts()
        for values in (VALUES, {}):
            self._assert_nobody_invited(values, before, 'already administers')

    def test_missing_mail_configuration_is_named(self):
        with patch.object(type(self.env['liwan.outbound.mail']), '_liwan_sender', return_value=None):
            self._assert_refused(VALUES, 'mail.default.from')
        for origin in ('', 'http://localhost:8069'):
            self.env['ir.config_parameter'].set_param('web.base.url', origin)
            self._assert_refused(VALUES, 'web.base.url')
        self.env['ir.config_parameter'].set_param('web.base.url', ORIGIN)
        with patch.object(type(self.env['ir.mail_server']), '_connect__', side_effect=ConnectionRefusedError):
            self._assert_refused(VALUES, 'no outgoing mail server', 'ConnectionRefusedError')

    def test_a_missing_or_wrong_variable_is_named_without_its_value(self):
        self._assert_refused({}, NAME_VARIABLE, EMAIL_VARIABLE)
        self.assertNotIn(EMAIL_VARIABLE, self._assert_refused({**VALUES, NAME_VARIABLE: ' '}, NAME_VARIABLE))
        self.assertNotIn(NAME_VARIABLE, self._assert_refused({**VALUES, EMAIL_VARIABLE: ''}, EMAIL_VARIABLE))
        address = 'not-an-address'
        self.assertNotIn(address, self._assert_refused({**VALUES, EMAIL_VARIABLE: address}, EMAIL_VARIABLE))

    def test_a_saas_workspace_is_left_alone(self):
        self._set_mode('saas', 'control_plane')
        before = self._accounts()
        for values in ({}, VALUES):
            self._assert_nobody_invited(values, before, 'not a non-SaaS workspace')

    def test_only_the_system_identity_runs_it_and_support_still_invites_nobody(self):
        with self.assertRaises(AccessError):
            self.step.with_user(self.support).sudo()._liwan_invite(VALUES)
        self.step._liwan_invite(VALUES)
        before = self._accounts()
        assignments = [{'role_id': self.system_role.id, 'company_id': self.support.company_id.id}]
        for su in (False, True):
            service = self.service.with_env(self.env(user=self.support.id, su=su))
            with self.subTest(sudo=su), self.assertRaises(AccessError):
                with self.env.cr.savepoint():
                    service._liwan_invite_account('Second', 'second@acme.com.sa', assignments)
        self.assertEqual(self._accounts(), before)

    def test_the_upgrade_makes_an_administrator_invited_before_it_an_employee_too(self):
        owner, _message = self.step._liwan_invite(VALUES)
        company = self.tenant_profile.root_company_id
        system_only = [{'role_id': self.system_role.id, 'company_id': company.id}]
        second = self.service.with_user(owner).with_company(company)._liwan_invite_account('Second', 'second@acme.com.sa', system_only)
        withdrawn = self.service.with_company(company)._liwan_invite_account('Withdrawn', 'withdrawn@acme.com.sa', system_only)
        self.step._liwan_withdraw(withdrawn)
        owner.liwan_access_assignment_ids.filtered(lambda assignment: assignment.role_id == self.employee_role).unlink()
        for _run in range(2):
            load_migration().migrate(self.env.cr, BEFORE)
            self.assertEqual(owner.liwan_access_assignment_ids.role_id, self.system_role | self.employee_role)
        for user in (second, withdrawn, self.support):
            self.assertNotIn(self.employee_role, user.liwan_access_assignment_ids.role_id)

    def test_a_failed_delivery_is_cancelled_and_sent_again(self):
        server = type(self.env['ir.mail_server'])
        user, _message = self.step._liwan_invite(VALUES)
        self.assertEqual(self.step._liwan_delivery(user), 'pending')
        for withdrawn in (True, False):
            # The script withdraws the invitation itself; a run that was cut short leaves it to the next one.
            with self.subTest(withdrawn=withdrawn):
                with patch.object(server, 'send_email', side_effect=OSError):
                    self._run_postcommit()
                self.assertEqual(self.step._liwan_delivery(user), 'failed')
                if withdrawn:
                    self.step._liwan_withdraw(user)
                    self.assertFalse(user.active)
                self.assertEqual(self.step._liwan_invite(VALUES), (user, 'invitation sent'))
                self.assertEqual(len(self._tokens(user).filtered(lambda token: not token.revoked_at)), 1)
        sent = []
        with patch.object(server, 'send_email', lambda _server, message, *args, **kwargs: sent.append(message)):
            self._run_postcommit()
        self.assertEqual(self.step._liwan_delivery(user), 'sent')
        self.assertEqual([message['To'] for message in sent], [LOGIN])
        self.assertIn(f'{ORIGIN}/join?token=', sent[0].get_body(('plain',)).get_content())
