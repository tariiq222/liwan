# Part of Odoo. See LICENSE file for full copyright and licensing details.
import unittest

from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_platform.models.entitlement_service import (
    OPERATOR_CONTEXT,
    LiwanTenantSuspended,
)

BASE_APP = 'liwan_meetings'
PAID_APP = 'liwan_pmo'
BASE_KEY = 'meetings.enabled'
PAID_KEYS = ('pmo.enabled', 'pmo.change_control', 'pmo.baselines', 'pmo.evm')


class RetainedReadCase(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        installed = {
            module.name for module in cls.env['ir.module.module'].sudo().search([
                ('name', 'in', [BASE_APP, PAID_APP]), ('state', '=', 'installed'),
            ])
        }
        if {BASE_APP, PAID_APP} - installed:
            raise unittest.SkipTest(f'needs {BASE_APP} and {PAID_APP} installed')
        cls.service = cls.env['liwan.entitlement.service'].sudo()
        cls.record = cls.env.ref('liwan_platform.tenant_profile')
        cls.record._liwan_initialize_legacy_policy(cls.env['liwan.feature.registry']._liwan_installed_module_ids())
        cls.employee = new_test_user(cls.env, login='retained_read_emp', groups='liwan_core.group_employee')

    def _push(self, **changes):
        features = {**self.record.features, **changes}
        self.record.with_context(**{OPERATOR_CONTEXT: True}).write({'features': features})


@tagged('post_install', '-at_install', 'liwan')
class TestRetainedAfterWithdrawal(RetainedReadCase):
    """A tenant whose paid application was withdrawn stays active and keeps reading it (issue 491).

    The control plane closes the paid keys in the pushed ``features``; ``retained_read_features`` is derived
    locally from every key that was ever granted, so the closed application stays readable and exportable
    (read gates) and refuses writes (write gates), while sign-in and the base applications are untouched.
    A key opened by a delivery of paid grants is retained; one opened by a trial's delivery is not (see
    ``TestTrialGrantsAreNotRetained``). Only a manual suspension refuses sign-in.
    """

    def _paid_granted(self):
        self._push(**{key: True for key in (BASE_KEY, *PAID_KEYS)})

    def _paid_withdrawn(self):
        self._push(**{key: False for key in PAID_KEYS})

    def test_withdrawal_keeps_sign_in_and_the_whole_tenant_active(self):
        self._paid_granted()
        self._paid_withdrawn()
        self.assertEqual(self.record.status, 'active')
        self.assertEqual(self.service._liwan_effective_state(), 'active')
        self.assertTrue(self.service._liwan_assert_login_allowed(self.employee))
        self.assertFalse(self.service._liwan_session_forbidden(self.employee))
        self.service._liwan_assert_lifecycle(write=True)

    def test_withdrawal_leaves_the_base_application_writable(self):
        self._paid_granted()
        self._paid_withdrawn()
        self.service.require(BASE_KEY)
        self.service.require_read(BASE_KEY)
        self.assertIn(BASE_KEY, self.service._liwan_writable_features())

    def test_withdrawal_locks_the_paid_application_to_reads_and_exports(self):
        self._paid_granted()
        self._paid_withdrawn()
        for key in PAID_KEYS:
            self.assertIn(key, self.record.retained_read_features)
            self.service.require_read(key)
            with self.assertRaises(LiwanAccessRule) as error:
                self.service.require(key)
            self.assertEqual(error.exception.code, 'feature_not_included')
            self.assertEqual(error.exception.status, 403)
            self.assertEqual(error.exception.details, {'reason': 'feature', 'feature': key})

    def test_me_lists_the_locked_application_as_readable_but_not_writable(self):
        self._paid_granted()
        self._paid_withdrawn()
        readable = set(self.service._liwan_readable_features())
        writable = set(self.service._liwan_writable_features())
        self.assertEqual(set(PAID_KEYS) & readable, set(PAID_KEYS))
        self.assertFalse(set(PAID_KEYS) & writable)
        self.assertIn(BASE_KEY, writable)

    def test_a_later_push_without_the_paid_keys_open_keeps_them_readable(self):
        self._paid_granted()
        self._paid_withdrawn()
        self._push(**{BASE_KEY: True})
        self.service.require_read('pmo.enabled')

    def test_upgrade_after_the_withdrawal_unlocks_writes_again(self):
        self._paid_granted()
        self._paid_withdrawn()
        self._push(**{key: True for key in PAID_KEYS})
        for key in PAID_KEYS:
            self.service.require(key)

    def test_only_a_manual_suspension_refuses_sign_in(self):
        self._paid_granted()
        self._paid_withdrawn()
        self.record.with_context(**{OPERATOR_CONTEXT: True}).write({'status': 'suspended'})
        with self.assertRaises(LiwanTenantSuspended):
            self.service._liwan_assert_login_allowed(self.employee)
        self.assertTrue(self.service._liwan_session_forbidden(self.employee))


@tagged('post_install', '-at_install', 'liwan')
class TestTrialGrantsAreNotRetained(RetainedReadCase):
    """An application opened only in a trial and never bought is neither readable nor visible once it closes (owner 2026-11-18).

    The control plane marks a trial's delivery (``trial``); the delivery effect then writes ``retained_read_features``
    as it was instead of merging the open keys, which is what ``_trial_push`` does here. A paid delivery, the
    operator and a non-SaaS policy write ``features`` alone and the platform merges them (``_push``). The data of a
    closed application stays stored and is back when the application is bought.
    """

    def _trial_push(self, **changes):
        features = {**self.record.features, **changes}
        self.record.with_context(**{OPERATOR_CONTEXT: True}).write({
            'features': features, 'retained_read_features': list(self.record.retained_read_features or []),
        })

    def _assert_closed(self, key):
        self.assertNotIn(key, self.record.retained_read_features)
        self.assertNotIn(key, self.service._liwan_readable_features())
        self.assertFalse(self.service._liwan_feature_read(key))
        with self.assertRaises(LiwanAccessRule) as error:
            self.service.require_read(key)
        self.assertEqual((error.exception.code, error.exception.status), ('feature_not_included', 403))

    def setUp(self):
        super().setUp()
        # A tenant that bought nothing before: the paid keys start closed and not retained.
        retained = [key for key in self.record.retained_read_features or [] if key not in PAID_KEYS]
        features = {**self.record.features, **{key: False for key in PAID_KEYS}}
        self.record.with_context(**{OPERATOR_CONTEXT: True}).write({'features': features, 'retained_read_features': retained})

    def test_trial_only_then_not_bought_is_closed_for_reads_and_identity(self):
        self._trial_push(**{key: True for key in PAID_KEYS})
        self.service.require_read('pmo.enabled')  # open while the trial runs
        self._trial_push(**{key: False for key in PAID_KEYS})
        for key in PAID_KEYS:
            self._assert_closed(key)
            with self.assertRaises(LiwanAccessRule):
                self.service.require(key)

    def test_trial_then_bought_is_retained_from_the_paid_delivery(self):
        self._trial_push(**{key: True for key in PAID_KEYS})
        self._push(**{key: True for key in PAID_KEYS})  # the paid delivery of the same applications
        self._trial_push(**{key: False for key in PAID_KEYS})
        for key in PAID_KEYS:
            self.assertIn(key, self.record.retained_read_features)
            self.service.require_read(key)

    def test_paid_then_dropped_stays_readable_through_a_later_trial(self):
        self._push(**{key: True for key in PAID_KEYS})
        self._push(**{key: False for key in PAID_KEYS})
        self._trial_push(**{key: True for key in PAID_KEYS})
        self._trial_push(**{key: False for key in PAID_KEYS})
        for key in PAID_KEYS:
            self.service.require_read(key)

    def test_bought_later_opens_the_application_again_with_its_data(self):
        self._trial_push(**{key: True for key in PAID_KEYS})
        self._trial_push(**{key: False for key in PAID_KEYS})
        self._push(**{key: True for key in PAID_KEYS})
        for key in PAID_KEYS:
            self.service.require(key)
            self.assertIn(key, self.record.retained_read_features)
