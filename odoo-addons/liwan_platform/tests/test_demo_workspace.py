# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta
from email.message import EmailMessage
from unittest.mock import patch

from psycopg2 import IntegrityError

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_platform.models.entitlement_service import (
    OPERATOR_CONTEXT,
    LiwanDemoExpired,
)

PASSWORD = 'demo_emp_pass_123'


class DemoCase(TransactionCase):
    """A SaaS tenant profile that the tests turn into a demo, expired or not, through the operator context."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tenant_profile = cls.env.ref('liwan_platform.tenant_profile')
        # Fixture-only classification: the ORM refuses to change it, as it must in production.
        cls.env.cr.execute("""
            UPDATE liwan_tenant_profile SET commercial_mode='saas', entitlement_source='control_plane',
                valid_until=NULL, commercial_valid_until=NULL WHERE id=%s
        """, [cls.tenant_profile.id])
        cls.tenant_profile.invalidate_recordset()
        cls.service = cls.env['liwan.entitlement.service']
        cls.employee = new_test_user(cls.env, login='demo_emp', password=PASSWORD, groups='liwan_core.group_employee')

    def _operator(self):
        return self.tenant_profile.sudo().with_context(**{OPERATOR_CONTEXT: True})

    def _make_demo(self, expires_in=None):
        """Turn the tenant into a demo; ``expires_in`` is a timedelta from now (negative: already expired)."""
        expires = fields.Datetime.now() + expires_in if expires_in is not None else False
        self._operator().write({'is_demo': True, 'demo_expires_at': expires})
        self.env.flush_all()

    def _make_support(self, user):
        self.env.cr.execute(
            'INSERT INTO res_groups_users_rel (gid, uid) VALUES (%s, %s)',
            [self.env.ref('liwan_core.group_vendor_support').id, user.id],
        )
        user.invalidate_recordset()


@tagged('post_install', '-at_install', 'liwan')
class TestDemoPolicyFields(DemoCase):

    def test_a_new_tenant_is_not_a_demo(self):
        self.assertIs(self.tenant_profile.is_demo, False)
        self.assertFalse(self.tenant_profile.demo_expires_at)
        self.assertFalse(self.tenant_profile._fields['is_demo'].copy)
        self.assertFalse(self.tenant_profile._fields['demo_expires_at'].copy)

    def test_only_the_operator_context_writes_the_two_fields(self):
        admin = new_test_user(self.env, login='demo_sys_admin', groups='liwan_core.group_employee,base.group_system')
        for env_profile in (
            self.tenant_profile.sudo(),
            self.tenant_profile.sudo().with_context(**{OPERATOR_CONTEXT: False}),
            self.tenant_profile.with_user(admin),
            self.tenant_profile.with_user(self.employee),
            self.tenant_profile.with_user(admin).with_context(**{OPERATOR_CONTEXT: True}),
        ):
            for vals in ({'is_demo': True}, {'demo_expires_at': fields.Datetime.now()}):
                with self.subTest(vals=vals), self.assertRaises(AccessError), self.cr.savepoint():
                    env_profile.write(vals)
        self.assertIs(self.tenant_profile.is_demo, False)

    def test_the_operator_marks_a_demo_and_the_policy_revision_moves(self):
        revision = self.tenant_profile.policy_revision
        expires = fields.Datetime.now() + timedelta(hours=24)
        self._operator().write({'is_demo': True, 'demo_expires_at': expires})
        self.assertIs(self.tenant_profile.is_demo, True)
        self.assertEqual(self.tenant_profile.demo_expires_at, expires)
        self.assertGreater(self.tenant_profile.policy_revision, revision)

    def test_an_expiry_without_a_demo_is_refused_by_sql(self):
        with self.assertRaises(IntegrityError), self.cr.savepoint():
            self.cr.execute('UPDATE liwan_tenant_profile SET demo_expires_at = now() WHERE id=%s', [self.tenant_profile.id])

    def test_a_demo_that_is_not_saas_is_refused_by_sql(self):
        with self.assertRaises(IntegrityError), self.cr.savepoint():
            self.cr.execute("""
                UPDATE liwan_tenant_profile SET is_demo = true, commercial_mode='non_saas',
                    entitlement_source='local_policy' WHERE id=%s
            """, [self.tenant_profile.id])

    def test_a_saas_demo_without_expiry_is_allowed_by_sql(self):
        self.cr.execute('UPDATE liwan_tenant_profile SET is_demo = true WHERE id=%s', [self.tenant_profile.id])
        self.cr.execute('UPDATE liwan_tenant_profile SET demo_expires_at = now() WHERE id=%s', [self.tenant_profile.id])


@tagged('post_install', '-at_install', 'liwan')
class TestDemoState(DemoCase):

    def test_the_sealed_template_has_no_expiry_and_stays_active(self):
        self._make_demo()
        self.assertEqual(self.service._liwan_effective_state(), 'active')

    def test_a_demo_before_its_expiry_is_active(self):
        self._make_demo(timedelta(hours=1))
        self.assertEqual(self.service._liwan_effective_state(), 'active')

    def test_a_demo_at_or_after_its_expiry_is_demo_expired(self):
        self._make_demo(timedelta(seconds=-1))
        self.assertEqual(self.service._liwan_effective_state(), 'demo_expired')

    def test_the_state_order_is_suspended_demo_expired_payment_suspended_expired(self):
        self._make_demo(timedelta(seconds=-1))
        self._operator().write({'valid_until': fields.Date.today() - timedelta(days=2)})
        self.assertEqual(self.service._liwan_effective_state(), 'demo_expired')
        self._operator().write({'status': 'suspended', 'suspension_reason': 'non_payment'})
        self.assertEqual(self.service._liwan_effective_state(), 'demo_expired')
        self._operator().write({'status': 'suspended', 'suspension_reason': 'vendor'})
        self.assertEqual(self.service._liwan_effective_state(), 'suspended')

    def test_a_paid_tenant_never_reaches_demo_expired(self):
        self._operator().write({'status': 'suspended', 'suspension_reason': 'non_payment'})
        self.assertEqual(self.service._liwan_effective_state(), 'payment_suspended')
        self._operator().write({'status': 'active', 'valid_until': fields.Date.today() - timedelta(days=2)})
        self.assertEqual(self.service._liwan_effective_state(), 'expired')


@tagged('post_install', '-at_install', 'liwan')
class TestDemoOutwardPredicates(DemoCase):

    def test_a_paid_tenant_may_send_in_every_state_and_act_outward_only_when_active(self):
        self.assertTrue(self.service._liwan_external_comms_allowed())
        self.assertTrue(self.service._liwan_may_act_outward())
        self._operator().write({'status': 'suspended', 'suspension_reason': 'non_payment'})
        self.assertTrue(self.service._liwan_external_comms_allowed())
        self.assertFalse(self.service._liwan_may_act_outward())
        self._operator().write({'status': 'active', 'valid_until': fields.Date.today() - timedelta(days=2)})
        self.assertTrue(self.service._liwan_external_comms_allowed())
        self.assertFalse(self.service._liwan_may_act_outward())

    def test_an_expired_demo_may_not_act_outward(self):
        self._make_demo(timedelta(seconds=-1))
        self.assertEqual(self.service._liwan_effective_state(), 'demo_expired')
        self.assertFalse(self.service._liwan_may_act_outward())

    def test_a_demo_sends_nothing_outward_even_while_active(self):
        self._make_demo()
        self.assertEqual(self.service._liwan_effective_state(), 'active')
        self.assertFalse(self.service._liwan_external_comms_allowed())
        self.assertFalse(self.service._liwan_may_act_outward())

    def test_the_predicate_takes_the_profile_and_tolerates_a_registry_that_is_not_ready(self):
        self._make_demo()
        self.assertFalse(self.service._liwan_external_comms_allowed(self.tenant_profile))
        with patch.object(self.env.registry, 'ready', False):
            self.assertTrue(self.service._liwan_external_comms_allowed())
            self.assertFalse(self.service._liwan_external_comms_allowed(self.tenant_profile))


@tagged('post_install', '-at_install', 'liwan')
class TestDemoTransports(DemoCase):

    @staticmethod
    def _message():
        message = EmailMessage()
        message['From'] = 'no-reply@example.test'
        message['To'] = 'someone@example.test'
        message['Subject'] = 'probe'
        message['Message-Id'] = '<probe@example.test>'
        message.set_content('probe')
        return message

    def test_the_mail_transport_is_blocked_in_a_demo_before_any_socket(self):
        self._make_demo()
        with patch('smtplib.SMTP') as plain, patch('smtplib.SMTP_SSL') as secure, \
                patch.object(type(self.env['ir.mail_server']), '_connect__') as connect, \
                self.assertRaises(UserError):
            self.env['ir.mail_server'].send_email(self._message())
        for opened in (plain, secure, connect):
            opened.assert_not_called()

    def test_the_mail_transport_is_unchanged_for_a_paid_tenant_in_every_state(self):
        for state in ('active', 'payment_suspended', 'expired'):
            with self.subTest(state=state):
                if state == 'payment_suspended':
                    self._operator().write({'status': 'suspended', 'suspension_reason': 'non_payment'})
                elif state == 'expired':
                    self._operator().write({'status': 'active', 'valid_until': fields.Date.today() - timedelta(days=2)})
                # Stock skips the real send under test; reaching that point proves the fence did not stop it.
                self.assertEqual(self.env['ir.mail_server'].send_email(self._message()), '<probe@example.test>')

    def test_a_demo_has_no_sender_and_queues_nothing_after_the_commit(self):
        self.env['ir.config_parameter'].set_param('mail.default.from', 'LiwanOS <no-reply@example.test>')
        outbound = self.env['liwan.outbound.mail']
        self.assertTrue(outbound._liwan_sender())
        built = []

        def build(env):
            built.append(env)

        queued = len(self.cr.postcommit._funcs)
        outbound._liwan_send_after_commit('probe', self.env.uid, build)
        self.assertEqual(len(self.cr.postcommit._funcs), queued + 1)
        self._make_demo()
        self.assertIsNone(outbound._liwan_sender())
        queued = len(self.cr.postcommit._funcs)
        outbound._liwan_send_after_commit('probe', self.env.uid, build)
        self.assertEqual(len(self.cr.postcommit._funcs), queued)
        self.assertEqual(built, [])

    def test_a_payment_suspended_or_expired_tenant_keeps_its_sender_and_its_sms_channel(self):
        self.env['ir.config_parameter'].set_param('mail.default.from', 'LiwanOS <no-reply@example.test>')
        gateway = self.env['liwan.sms.gateway']
        for write in (
            {'status': 'suspended', 'suspension_reason': 'non_payment'},
            {'status': 'active', 'valid_until': fields.Date.today() - timedelta(days=2)},
        ):
            with self.subTest(write=write):
                self._operator().write(write)
                self.assertTrue(self.env['liwan.outbound.mail']._liwan_sender())
                self.assertTrue(gateway._liwan_sms_available())

    def test_a_demo_has_no_sms_channel_and_every_sms_send_is_refused_before_a_provider(self):
        gateway = self.env['liwan.sms.gateway']
        self.assertTrue(gateway._liwan_sms_available())
        self._make_demo()
        self.assertFalse(gateway._liwan_sms_available())
        with patch('requests.post') as post:
            for call in (
                lambda: gateway._liwan_send('sms', '+966500000001', '123456'),
                lambda: gateway._liwan_send_authentica('+966500000001', '123456'),
                lambda: gateway._liwan_send_twilio('+966500000001', '123456'),
            ):
                with self.assertRaises(ValidationError) as refusal:
                    call()
                self.assertIn('channel_unavailable', str(refusal.exception))
        post.assert_not_called()

    def test_a_demo_sign_in_code_by_email_queues_nothing_after_the_commit(self):
        self._make_demo()
        queued = len(self.cr.postcommit._funcs)
        with patch('requests.post') as post:
            self.env['liwan.sms.gateway']._liwan_send('email', 'someone@example.test', '123456')
        self.assertEqual(len(self.cr.postcommit._funcs), queued)
        post.assert_not_called()

    def test_a_paid_tenant_still_sends_its_sms_code(self):
        # The simulator stands in for the provider outside production: reaching it proves the fence stayed open.
        self.assertIsNone(self.env['liwan.sms.gateway']._liwan_send('sms', '+966500000001', '123456'))

    def test_the_mobile_gate_is_off_in_a_demo_and_unchanged_for_a_paid_tenant(self):
        access = self.env['liwan.access.service']
        self.assertTrue(access._liwan_mobile_required(self.employee))
        self._make_demo()
        self.assertFalse(access._liwan_mobile_required(self.employee))


@tagged('post_install', '-at_install', 'liwan')
class TestDemoExpiredLock(DemoCase):

    def test_login_is_refused_with_the_demo_class_for_everyone_including_support(self):
        support = new_test_user(self.env, login='demo_support', groups='liwan_core.group_employee')
        self._make_support(support)
        self.assertTrue(self.service._liwan_support_login_allowed(support))
        self._make_demo(timedelta(seconds=-1))
        for user in (self.employee, support):
            with self.subTest(user=user.login), self.assertRaises(LiwanDemoExpired):
                self.service._liwan_assert_login_allowed(user)

    def test_login_before_the_expiry_is_allowed(self):
        self._make_demo(timedelta(hours=1))
        self.assertTrue(self.service._liwan_assert_login_allowed(self.employee))

    def test_the_session_is_forbidden_for_every_signed_in_user_but_not_for_the_public_user(self):
        support = new_test_user(self.env, login='demo_support_s', groups='liwan_core.group_employee')
        self._make_support(support)
        self.assertFalse(self.service._liwan_session_forbidden(self.employee))
        self._make_demo(timedelta(seconds=-1))
        self.assertTrue(self.service._liwan_session_forbidden(self.employee))
        self.assertTrue(self.service._liwan_session_forbidden(support))
        self.assertFalse(self.service._liwan_session_forbidden(self.env.ref('base.public_user')))

    def test_the_lifecycle_refuses_reads_and_writes_alike_with_demo_expired(self):
        support = new_test_user(self.env, login='demo_support_l', groups='liwan_core.group_employee')
        self._make_support(support)
        self._make_demo(timedelta(seconds=-1))
        for service in (self.service, self.env(user=support)['liwan.entitlement.service']):
            for write in (False, True):
                with self.subTest(write=write), self.assertRaises(LiwanAccessRule) as refusal:
                    service._liwan_assert_lifecycle(write=write)
                self.assertEqual((refusal.exception.code, refusal.exception.status), ('demo_expired', 403))

    def test_a_tokened_download_is_refused_for_the_public_user_and_for_support(self):
        support = new_test_user(self.env, login='demo_support_b', groups='liwan_core.group_employee')
        self._make_support(support)
        attachment = self.env['ir.attachment'].create({
            'name': 'probe.txt', 'raw': b'probe', 'res_model': 'res.partner', 'res_id': self.env.user.partner_id.id,
        })
        token = attachment.generate_access_token()[0]
        public = self.env.ref('base.public_user')

        def download(user):
            return self.env(user=user)['ir.binary']._find_record(
                res_model='ir.attachment', res_id=attachment.id, access_token=token,
            )

        self._make_demo(timedelta(hours=1))
        self.assertEqual(download(public), attachment.with_user(public))
        self._make_demo(timedelta(seconds=-1))
        for user in (public, support, self.employee):
            with self.subTest(user=user.login), self.assertRaises(AccessError) as refusal:
                download(user)
            self.assertEqual(str(refusal.exception), 'demo_expired')
