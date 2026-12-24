# Part of Odoo. See LICENSE file for full copyright and licensing details.
import threading
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_platform.models.first_administrator import (
    EMAIL_VARIABLE,
    NAME_VARIABLE,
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
        outcome, user = self.step._liwan_invite(VALUES)
        self.assertEqual(outcome, 'invited')
        self.assertEqual((user.name, user.login, user.email), ('Layla Owner', LOGIN, LOGIN))
        self.assertEqual((user.active, user.company_id), (True, self.tenant_profile.root_company_id))
        self.assertEqual(user.liwan_access_assignment_ids.role_id, self.system_role)
        self.assertFalse(self.service._liwan_is_vendor_support(user))
        self.env.cr.execute('SELECT password FROM res_users WHERE id = %s', [user.id])
        self.assertFalse(self.env.cr.fetchone()[0])
        self.assertEqual(self.service._liwan_awaiting_users(user), {user.id})
        after = self._accounts()
        self.assertEqual([len(now - then) for now, then in zip(after, (users, partners, tokens), strict=True)], [1, 1, 1])

    def test_a_second_run_does_nothing_whatever_it_is_given(self):
        self.step._liwan_invite(VALUES)
        before = self._accounts()
        for values in (VALUES, {**VALUES, EMAIL_VARIABLE: 'other@acme.com.sa'}, {}):
            with self.subTest(values=values):
                self.assertEqual(self.step._liwan_invite(values), ('administered', self.env['res.users']))
                self.assertEqual(self._accounts(), before)

    def test_a_customer_administrator_stops_the_step_and_other_accounts_do_not(self):
        person = new_test_user(self.env, login='first_admin_person', groups='base.group_user')
        self.assertTrue(self.service._liwan_is_vendor_support(self.support))
        with self.env.cr.savepoint() as savepoint:
            self.assertEqual(self.step._liwan_invite(VALUES)[0], 'invited')
            savepoint.rollback()
        self.env.invalidate_all()
        self.service._liwan_replace_assignments(
            person, [{'role_id': self.system_role.id, 'company_id': person.company_id.id}],
        )
        self.assertEqual(self.step._liwan_invite(VALUES)[0], 'administered')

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
        for address in ('not-an-address', 'owner@gmail.com', 'owner@mail.gmail.com'):
            with self.subTest(address=address):
                self.assertNotIn(address, self._assert_refused({**VALUES, EMAIL_VARIABLE: address}, EMAIL_VARIABLE))

    def test_a_saas_workspace_is_left_alone(self):
        self._set_mode('saas', 'control_plane')
        before = self._accounts()
        for values in ({}, VALUES):
            self.assertEqual(self.step._liwan_invite(values), ('commercial', self.env['res.users']))
        self.assertEqual(self._accounts(), before)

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

    def test_an_undelivered_invitation_is_withdrawn_and_the_step_runs_again(self):
        server = type(self.env['ir.mail_server'])
        _outcome, user = self.step._liwan_invite(VALUES)
        self.assertEqual(self.step._liwan_delivery(user), 'pending')
        with patch.object(server, 'send_email', side_effect=OSError):
            self._run_postcommit()
        self.assertEqual(self.step._liwan_delivery(user), 'failed')
        self.step._liwan_withdraw(user)
        self.assertFalse(user.active)
        sent = []
        self.assertEqual(self.step._liwan_invite(VALUES), ('invited', user))
        with patch.object(server, 'send_email', lambda _server, message, *args, **kwargs: sent.append(message)):
            self._run_postcommit()
        self.assertEqual(self.step._liwan_delivery(user), 'sent')
        self.assertEqual([message['To'] for message in sent], [LOGIN])
        self.assertIn(f'{ORIGIN}/join?token=', sent[0].get_body(('plain',)).get_content())
