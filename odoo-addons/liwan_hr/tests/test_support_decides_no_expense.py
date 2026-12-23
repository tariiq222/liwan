# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import live_support_user
from .expense_claim_case import CLAIMS, ExpenseClaimCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

CUSTODY = '/api/v1/hr/expenses/custody'
SUPPORT_CODE = 'support_cannot_decide'


@tagged('post_install', '-at_install', 'liwan')
class TestSupportDecidesNoExpense(ExpenseClaimCase):
    """Vendor support reads claims and custody and drafts custody; the customer decides them."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.support = live_support_user(cls.env, 'expense_support_dec')

    def test_a_submitted_claim_is_decided_by_its_manager(self):
        claim = self.submitted()
        seen = self.get(self.support, claim['id'])
        self.assertEqual((seen['allowed_actions'], seen['approval']['can_review']), ([], False))
        self.refused(self.step(self.support, claim, 'approve'), 403, SUPPORT_CODE)
        self.refused(self.step(self.support, claim, 'refuse', reason='No'), 403, SUPPORT_CODE)
        self.assertEqual(self.row(claim).state, 'submitted')
        self.assertEqual(self.ok(self.step(self.manager, claim, 'approve'))['state'], 'approved')

    def test_an_approved_claim_is_refused_by_an_approver_of_the_customer(self):
        self.policy(claim_approval='off')
        claim = self.submitted()
        self.assertEqual(claim['state'], 'approved')
        self.assertNotIn('refuse', self.get(self.support, claim['id'])['allowed_actions'])
        self.refused(self.step(self.support, claim, 'refuse', reason='No'), 403, SUPPORT_CODE)
        self.assertEqual(self.row(claim).state, 'approved')
        self.assertIn('refuse', self.get(self.hr, claim['id'])['allowed_actions'])
        self.assertEqual(self.ok(self.step(self.hr, claim, 'refuse', reason='No'))['state'], 'refused')

    def test_a_claim_in_a_process_is_decided_by_its_reviewer(self):
        self.publish_process()
        claim = self.submitted()
        self.assertFalse(self.get(self.support, claim['id'])['approval']['can_review'])
        request = self.env['liwan.operation.request'].browse(claim['approval']['request_id'])
        path = f"{CLAIMS}/{claim['id']}/approval"
        for action in ('approve', 'refuse'):
            with self.subTest(action=action):
                decision = {'action': action, 'revision': claim['revision'], 'reason': 'No'}
                self.refused(self.call(self.support, 'POST', path, decision), 403, SUPPORT_CODE)
        with self.assertRaises(LiwanAccessRule) as caught:
            request.with_user(self.support).action_return(request.revision, 'Again')
        self.assertEqual((caught.exception.code, caught.exception.status), (SUPPORT_CODE, 403))
        self.assertEqual(request.state, 'pending')
        self.assertTrue(self.get(self.manager, claim['id'])['approval']['can_review'])
        self.ok(self.call(self.manager, 'POST', path, {'action': 'approve', 'revision': claim['revision']}))

    def test_a_custody_is_drafted_by_support_and_cancelled_by_the_customer(self):
        self.policy(custody='on')
        drafted = self.ok(self.call(self.support, 'POST', CUSTODY, {
            'employee_id': self.claimant_emp.id, 'amount': 100, 'purpose': 'Site visits',
        }), 201)
        self.assertEqual(drafted['allowed_actions'], ['edit'])
        body = {'revision': drafted['revision']}
        self.refused(self.call(self.support, 'POST', f"{CUSTODY}/{drafted['id']}/cancel", body), 403, SUPPORT_CODE)
        self.assertIn('cancel', self.ok(self.call(self.officer, 'GET', f"{CUSTODY}/{drafted['id']}"))['allowed_actions'])
        self.assertEqual(self.ok(self.call(self.officer, 'POST', f"{CUSTODY}/{drafted['id']}/cancel", body))['state'], 'cancelled')
