# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .expense_claim_case import ExpenseClaimCase


@tagged('post_install', '-at_install', 'liwan')
class TestHrExpenseRefuseApproved(ExpenseClaimCase):
    """An approved claim that is not booked yet can still be refused by an approve holder who is not its claimant."""

    def setUp(self):
        super().setUp()
        self.policy(claim_approval='off')

    def test_an_approver_refuses_an_approved_claim_with_a_reason_and_it_is_final(self):
        claim = self.submitted()
        self.assertEqual(claim['state'], 'approved')
        self.assertEqual(self.get(self.hr, claim['id'])['allowed_actions'], ['refuse'])
        self.refused(self.step(self.hr, claim, 'refuse'), 422, 'invalid')
        refused = self.ok(self.step(self.hr, claim, 'refuse', reason='Receipt does not match'))
        self.assertEqual((refused['state'], refused['refusal_reason']), ('refused', 'Receipt does not match'))
        self.assertEqual((refused['refused_by'], bool(refused['refused_at'])), ({'id': self.hr.id, 'name': 'clm_hr'}, True))
        self.assertEqual(refused['decided_by'], None)
        self.assertEqual(self.get(self.hr, claim['id'])['allowed_actions'], [])
        self.refused(self.step(self.hr, refused, 'refuse', reason='Again'), 409, 'conflict')

    def test_the_refuser_is_recorded_apart_and_the_first_approver_stays(self):
        self.policy(claim_approval='manager')
        approved = self.ok(self.step(self.manager, self.submitted(), 'approve'))
        refused = self.ok(self.step(self.hr, approved, 'refuse', reason='Receipt does not match'))
        self.assertEqual(refused['decided_by'], {'id': self.manager.id, 'name': 'clm_manager'})
        self.assertEqual(refused['refused_by'], {'id': self.hr.id, 'name': 'clm_hr'})
        self.assertTrue(refused['decided_at'] and refused['refused_at'])

    def test_a_manager_refusal_of_a_submitted_claim_records_the_refuser_not_an_approver(self):
        self.policy(claim_approval='manager')
        refused = self.ok(self.step(self.manager, self.submitted(), 'refuse', reason='Not a business trip'))
        self.assertEqual((refused['decided_by'], refused['decided_at']), (None, None))
        self.assertEqual((refused['refused_by'], bool(refused['refused_at'])), ({'id': self.manager.id, 'name': 'clm_manager'}, True))

    def test_the_claimant_and_those_who_do_not_approve_never_refuse_an_approved_claim(self):
        claim = self.submitted()
        for user in (self.claimant, self.officer, self.manager):
            with self.subTest(user=user.login):
                self.assertNotIn('refuse', self.get(user, claim['id'])['allowed_actions'])
                self.refused(self.step(user, claim, 'refuse', reason='No'), 409, 'conflict')
        self.refused(self.step(self.colleague, claim, 'refuse', reason='No'), 404)
        self.assertEqual(self.row(claim).state, 'approved')

    def test_an_approver_never_refuses_their_own_approved_claim(self):
        claim = self.draft(user=self.hr)
        self.receipt(self.hr, claim)
        claim = self.ok(self.step(self.hr, claim, 'submit'))
        self.assertEqual((claim['state'], claim['allowed_actions']), ('approved', []))
        self.refused(self.step(self.hr, claim, 'refuse', reason='Mine'), 409, 'conflict')
        self.assertEqual(self.row(claim).state, 'approved')

    def test_a_stale_revision_is_a_conflict(self):
        claim = self.submitted()
        self.refused(self.step(self.hr, {**claim, 'revision': claim['revision'] + 5}, 'refuse', reason='No'), 409, 'conflict')
        self.assertEqual(self.row(claim).state, 'approved')
