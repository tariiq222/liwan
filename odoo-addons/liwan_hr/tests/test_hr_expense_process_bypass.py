# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .expense_claim_case import ExpenseClaimCase


@tagged('post_install', '-at_install', 'liwan')
class TestHrExpenseProcessBypass(ExpenseClaimCase):
    """A claim filed under a process stays governed by it, whatever the company policy becomes afterwards."""

    def test_switching_the_policy_after_filing_does_not_open_the_direct_route(self):
        self.publish_process()
        claim = self.submitted()
        self.policy(claim_approval='manager', process_id=False)
        for user in (self.manager, self.hr):
            for action, body in (('approve', {}), ('refuse', {'reason': 'No'})):
                with self.subTest(user=user.login, action=action):
                    self.refused(self.step(user, claim, action, **body), 409, 'governed_by_process')
        self.assertEqual(self.row(claim).state, 'submitted')

    def test_switching_to_no_approval_does_not_approve_a_filed_claim(self):
        claim = self.submitted()
        self.policy(claim_approval='off')
        self.assertEqual(self.row(claim).state, 'submitted')
        self.refused(self.step(self.claimant, claim, 'approve'), 403)
        self.assertEqual(self.row(claim).state, 'submitted')
