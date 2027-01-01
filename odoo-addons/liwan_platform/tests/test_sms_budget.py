# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields
from odoo.tests import TransactionCase, new_test_user, tagged

from . import test_commercial_mode
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

OWN_MOBILE = '+966590000201'
NEW_MOBILE = '+966590000202'
OTHER_MOBILE = '+966590000299'


@tagged('post_install', '-at_install', 'liwan', 'liwan_sms_budget')
class TestTenantSmsBudget(TransactionCase):
    """The tenant's daily SMS budgets follow the purchased seats, in every tenant state that still sends codes."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tenant_profile = cls.env.ref('liwan_platform.tenant_profile')
        cls.tenant_profile._liwan_initialize_legacy_policy(cls.env['liwan.feature.registry']._liwan_installed_module_ids())
        cls.service = cls.env['liwan.entitlement.service'].sudo()
        cls.user = new_test_user(cls.env, login='sms_budget_user', groups='liwan_core.group_employee')
        cls.user.write({'liwan_mobile': OWN_MOBILE, 'liwan_mobile_verified_at': fields.Datetime.now()})
        cls.other = new_test_user(cls.env, login='sms_budget_other', groups='liwan_core.group_employee')

    def setUp(self):
        super().setUp()
        self.sent = []
        self.patch(
            type(self.env['liwan.sms.gateway']), '_liwan_send',
            lambda model, channel, destination, body: self.sent.append((channel, destination)),
        )

    def _set_seats(self, seats):
        self.tenant_profile.with_context(**{OPERATOR_CONTEXT: True}).write(
            {'features': {**self.tenant_profile.features, 'users.limit': seats}},
        )

    def _spend(self, count, purpose='signin'):
        """Record COUNT SMS codes of PURPOSE sent today to another account, so only the tenant budget counts them."""
        now = fields.Datetime.now()
        self.env['liwan.login.code'].create([{
            'user_id': self.other.id, 'purpose': purpose, 'channel': 'sms', 'destination': OTHER_MOBILE,
            'code_hash': 'spent', 'expires_at': now, 'cooldown_until': now, 'revoked_at': now,
        } for _ in range(count)])

    def _sign_in_code(self):
        """The issue exactly as the second sign-in step performs it: no session yet, system-only table."""
        codes = self.env['liwan.login.code'].with_user(self.env.ref('base.public_user')).sudo()
        codes.search([('user_id', '=', self.user.id)]).write({'cooldown_until': fields.Datetime.now()})
        return codes._liwan_issue(self.user, 'sms')

    def _alert(self, purpose='signin'):
        return self.env['liwan.login.code.alert'].search([('purpose', '=', purpose)])

    def _assert_daily_budget(self, budget):
        self._spend(budget - 1)
        self.assertEqual(self._sign_in_code().error, '', 'the last code of the budget goes out')
        self.assertEqual(self._sign_in_code().error, 'daily_send_cap')
        self.assertEqual(len(self.sent), 1)

    def test_forty_purchased_seats_allow_120_sign_in_codes_a_day(self):
        self._set_seats(40)
        self._assert_daily_budget(120)

    def test_five_purchased_seats_keep_the_floor_of_50(self):
        self._set_seats(5)
        self._assert_daily_budget(50)

    def test_a_plan_without_a_seat_limit_is_sized_by_its_active_accounts(self):
        self._set_seats(None)
        missing = 20 - len(self.service._liwan_seat_users())
        accounts = [
            new_test_user(self.env, login=f'sms_seat_{index}', groups='liwan_core.group_employee')
            for index in range(missing)
        ]
        self.assertEqual(len(self.service._liwan_seat_users()), 20)
        self._assert_daily_budget(60)
        # An archived account holds no seat, so the budget follows the accounts down.
        accounts[0].action_archive()
        self.assertEqual(self.env['liwan.login.code.quota']._liwan_tenant_budget(), 57)

    def test_an_independent_installation_is_sized_by_its_own_seat_policy(self):
        self._set_seats(40)
        # The one fixture conversion of the mode: the classification is immutable through the ORM.
        test_commercial_mode.TestCommercialMode.independent(self)
        self.assertEqual(self.tenant_profile.commercial_mode, 'non_saas')
        self.assertEqual(self.env['liwan.login.code.quota']._liwan_tenant_budget(), 120)

    def test_a_payment_suspended_tenant_still_signs_in_across_the_warning_and_the_cap(self):
        self._set_seats(5)
        self.tenant_profile.with_context(**{OPERATOR_CONTEXT: True}).write(
            {'status': 'suspended', 'suspension_reason': 'non_payment'},
        )
        self._spend(39)
        self.assertEqual(self._sign_in_code().error, '')
        self.assertEqual(self._alert().level, 'near')
        self._spend(10)
        self.assertEqual(self._sign_in_code().error, 'daily_send_cap')
        self.assertEqual((self._alert().level, self._alert().attempts), ('reached', 1))

    def test_a_read_only_account_verifies_its_number_across_the_warning(self):
        self._set_seats(5)
        self.service._liwan_apply_flags(self.user, {'liwan_read_only': True})
        self._spend(39, purpose='verify_mobile')
        outcome = self.env['liwan.access.service'].with_user(self.user)._liwan_send_mobile_code(NEW_MOBILE)
        self.assertEqual(outcome.error, '')
        self.assertEqual(self._alert('verify_mobile').level, 'near')
        self.assertFalse(self._alert('signin'))
