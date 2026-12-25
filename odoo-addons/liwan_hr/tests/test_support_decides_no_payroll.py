# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date

from odoo.tests import tagged

from .common import live_support_user
from .payroll_common import PayrollCase

RUNS = '/api/v1/hr/payroll/runs'
EOS = '/api/v1/hr/payroll/eos'
SUPPORT_CODE = 'support_cannot_decide'


@tagged('post_install', '-at_install', 'liwan')
class TestSupportDecidesNoPayroll(PayrollCase):
    """Vendor support prepares payroll; the customer approves the run and confirms the final settlement."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.support = live_support_user(cls.env, 'payroll_support_dec')
        cls.approver = cls.payroll_user(cls, 'payroll_approver_dec', ['hr.payroll.read', 'hr.payroll.approve', 'hr.employees.read'])
        cls.worker = cls.make_employee(cls, 'Support Worker', start=date(2023, 12, 1))
        cls.set_compensation(
            cls, cls.worker, 8000, 2000, 500, iban='SA0380000000608010167519', gosi_registration_date=date(2020, 1, 1),
        )

    def call_as(self, user, method, path, body=None):
        self.authenticate(user.login, f'{user.login}_pass_123')
        return self.api(method, path, body)

    def test_a_run_support_computes_is_approved_by_the_customer(self):
        run = self.call_as(self.support, 'POST', RUNS, {'month': '2026-11'}).json()
        computed = self.call_as(self.support, 'POST', f"{RUNS}/{run['id']}/compute")
        self.assertEqual((computed.status_code, computed.json()['state']), (200, 'computed'), computed.text)
        self.assertNotIn('approve', computed.json()['allowed_actions'])
        self.assertIn('compute', computed.json()['allowed_actions'])
        refused = self.call_as(self.support, 'POST', f"{RUNS}/{run['id']}/approve")
        self.assertEqual((refused.status_code, refused.json()['code']), (403, SUPPORT_CODE), refused.text)
        self.assertIn('approve', self.call_as(self.approver, 'GET', f"{RUNS}/{run['id']}").json()['allowed_actions'])
        approved = self.call_as(self.approver, 'POST', f"{RUNS}/{run['id']}/approve")
        self.assertEqual((approved.status_code, approved.json()['state']), (200, 'approved'), approved.text)

    def test_a_final_settlement_support_drafts_is_confirmed_by_the_customer(self):
        self.worker.write({'departure_date': date(2026, 11, 30), 'departure_reason_id': self.env.ref('hr.departure_resigned').id})
        path = f'{EOS}/{self.worker.id}/settlement'
        drafted = self.call_as(self.support, 'PUT', path, {'case': 'resignation', 'open_deductions': 0, 'revision': 0})
        self.assertEqual((drafted.status_code, drafted.json()['can_confirm']), (200, False), drafted.text)
        refused = self.call_as(self.support, 'POST', f'{path}/confirm', {'revision': 1})
        self.assertEqual((refused.status_code, refused.json()['code']), (403, SUPPORT_CODE), refused.text)
        self.assertTrue(self.call_as(self.approver, 'GET', path).json()['can_confirm'])
        confirmed = self.call_as(self.approver, 'POST', f'{path}/confirm', {'revision': 1})
        self.assertEqual((confirmed.status_code, confirmed.json()['state']), (200, 'confirmed'), confirmed.text)
