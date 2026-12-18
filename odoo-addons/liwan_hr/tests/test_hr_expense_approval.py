# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .expense_claim_case import CLAIMS, ExpenseClaimCase
from odoo.addons.liwan_hr.models.expense_approval_process import APPROVERS, MANAGER


@tagged('post_install', '-at_install', 'liwan')
class TestHrExpenseApproval(ExpenseClaimCase):
    """The three approval modes: automatic, the direct manager (or the approvers), and the published approval process."""

    def decide(self, user, claim, action, **body):
        return self.call(user, 'POST', f"{CLAIMS}/{claim['id']}/approval", {'action': action, 'revision': claim['revision'], **body})

    # --- automatic ---------------------------------------------------------------------------------------

    def test_a_claim_is_approved_at_once_when_the_company_has_no_approval(self):
        self.policy(claim_approval='off')
        claim = self.submitted()
        self.assertEqual((claim['state'], claim['approval_mode'], claim['decided_by']), ('approved', 'auto', None))
        self.assertTrue(claim['decided_at'])
        self.assertEqual(claim['approval']['mode'], 'auto')
        self.assertEqual(claim['allowed_actions'], [])

    def test_a_claim_under_the_threshold_skips_approval_and_one_at_it_does_not(self):
        self.policy(claim_threshold=100)
        small = self.submitted(lines=[self.line(99.99, self.category)])
        self.assertEqual((small['state'], small['approval_mode']), ('approved', 'auto'))
        big = self.submitted(lines=[self.line(100, self.category)])
        self.assertEqual((big['state'], big['approval_mode']), ('submitted', 'manager'))

    # --- the direct manager ------------------------------------------------------------------------------

    def test_the_direct_manager_approves_and_the_claim_records_the_decision(self):
        claim = self.submitted()
        self.assertEqual(self.get(self.manager, claim['id'])['allowed_actions'], ['approve', 'refuse'])
        self.assertTrue(self.get(self.manager, claim['id'])['approval']['can_review'])
        self.assertFalse(claim['approval']['can_review'])
        approved = self.ok(self.step(self.manager, claim, 'approve'))
        self.assertEqual((approved['state'], approved['decided_by']), ('approved', {'id': self.manager.id, 'name': 'clm_manager'}))
        self.assertTrue(approved['decided_at'])
        self.assertEqual((approved['revision'], approved['allowed_actions']), (claim['revision'] + 1, []))

    def test_the_direct_manager_refuses_with_a_reason_and_it_is_final(self):
        claim = self.submitted()
        self.refused(self.step(self.manager, claim, 'refuse'), 422, 'invalid')
        self.refused(self.step(self.manager, claim, 'refuse', reason='  '), 422, 'invalid')
        refused = self.ok(self.step(self.manager, claim, 'refuse', reason='Not a business trip'))
        self.assertEqual((refused['state'], refused['refusal_reason']), ('refused', 'Not a business trip'))
        for user, action in ((self.manager, 'approve'), (self.claimant, 'withdraw'), (self.claimant, 'cancel'), (self.claimant, 'submit')):
            with self.subTest(action=action):
                self.refused(self.step(user, refused, action), 409, 'conflict')

    def test_nobody_decides_a_claim_but_its_manager(self):
        claim = self.submitted()
        # The claimant never decides their own claim; HR holds the approval permission yet the manager decides.
        for user in (self.claimant, self.hr, self.colleague):
            for action, body in (('approve', {}), ('refuse', {'reason': 'No'})):
                with self.subTest(user=user.login, action=action):
                    res = self.step(user, claim, action, **body)
                    self.assertIn(res.status_code, (403, 404), res.text)
        self.assertEqual(self.row(claim).state, 'submitted')

    def test_a_decision_at_a_stale_revision_or_on_a_decided_claim_is_a_conflict(self):
        claim = self.submitted()
        stale = dict(claim)
        self.ok(self.step(self.manager, claim, 'approve'))
        self.refused(self.step(self.manager, stale, 'approve'), 409, 'conflict')
        self.refused(self.step(self.manager, stale, 'refuse', reason='No'), 409, 'conflict')
        self.refused(self.step(self.claimant, stale, 'withdraw'), 409, 'conflict')
        self.assertEqual(self.row(claim).state, 'approved')

    def test_a_withdrawn_claim_cannot_be_approved_at_its_old_revision(self):
        claim = self.submitted()
        self.ok(self.step(self.claimant, claim, 'withdraw'))
        # A draft is its claimant's own: the manager no longer sees it.
        self.refused(self.step(self.manager, claim, 'approve'), 404)

    def test_without_a_manager_the_approvers_decide_and_the_claimant_never_does(self):
        # A claimant who is the only approver has no one to decide their claim.
        claim = self.draft(user=self.hr)
        self.receipt(self.hr, claim)
        self.refused(self.step(self.hr, claim, 'submit'), 422, 'no_approver')
        # An employee with no manager is decided by the approve holders.
        self.claimant_emp.parent_id = False
        submitted = self.submitted()
        self.assertEqual(self.get(self.hr, submitted['id'])['allowed_actions'], ['approve', 'refuse'])
        self.assertNotIn('approve', self.get(self.claimant, submitted['id'])['allowed_actions'])
        self.assertEqual(self.ok(self.step(self.hr, submitted, 'approve'))['state'], 'approved')

    def test_no_approver_when_there_is_no_manager_and_no_one_holds_the_permission(self):
        self.claimant_emp.parent_id = False
        self.env['liwan.access.service']._liwan_replace_assignments(self.hr, [])
        claim = self.draft()
        self.receipt(self.claimant, claim)
        self.refused(self.step(self.claimant, claim, 'submit'), 422, 'no_approver')
        self.assertEqual(self.row(claim).state, 'draft')

    # --- the approval process ----------------------------------------------------------------------------

    def test_a_process_claim_goes_to_its_request_and_the_direct_routes_answer_governed(self):
        self.publish_process()
        claim = self.submitted()
        self.assertEqual((claim['state'], claim['approval_mode']), ('submitted', 'process'))
        approval = claim['approval']
        self.assertEqual((approval['mode'], approval['state']), ('process', 'pending'))
        self.assertEqual([step['status'] for step in approval['steps']], ['pending', 'waiting'])
        self.assertTrue(approval['request_id'])
        self.assertEqual(claim['allowed_actions'], ['withdraw'])
        for user in (self.manager, self.hr):
            for action, body in (('approve', {}), ('refuse', {'reason': 'No'})):
                with self.subTest(user=user.login, action=action):
                    self.refused(self.step(user, claim, action, **body), 409, 'governed_by_process')
        self.assertEqual(self.get(self.manager, claim['id'])['allowed_actions'], [])
        self.assertTrue(self.get(self.manager, claim['id'])['approval']['can_review'])
        self.assertFalse(self.get(self.hr, claim['id'])['approval']['can_review'])

    def test_an_approved_process_claim_is_not_refused_directly(self):
        self.publish_process()
        claim = self.submitted()
        approved = self.ok(self.decide(self.hr, self.ok(self.decide(self.manager, claim, 'approve')), 'approve'))
        self.assertEqual((approved['state'], approved['approval_mode']), ('approved', 'process'))
        self.assertNotIn('refuse', self.get(self.hr, claim['id'])['allowed_actions'])
        self.refused(self.step(self.hr, approved, 'refuse', reason='No'), 409, 'governed_by_process')
        self.assertEqual(self.row(claim).state, 'approved')

    def test_each_stage_of_the_process_decides_and_the_last_approves_the_claim(self):
        self.publish_process()
        claim = self.submitted()
        stage_one = self.ok(self.decide(self.manager, claim, 'approve'))
        self.assertEqual((stage_one['state'], stage_one['revision']), ('submitted', claim['revision']))
        self.assertEqual([step['status'] for step in stage_one['approval']['steps']], ['approved', 'pending'])
        self.assertFalse(self.get(self.manager, claim['id'])['approval']['can_review'])
        self.assertTrue(self.get(self.hr, claim['id'])['approval']['can_review'])
        approved = self.ok(self.decide(self.hr, stage_one, 'approve'))
        self.assertEqual((approved['state'], approved['decided_by']), ('approved', {'id': self.hr.id, 'name': 'clm_hr'}))
        self.assertEqual((approved['revision'], approved['approval']['state']), (claim['revision'] + 1, 'done'))

    def test_a_reviewer_refuses_through_the_process_with_a_reason(self):
        self.publish_process()
        claim = self.submitted()
        self.refused(self.decide(self.manager, claim, 'refuse'), 422, 'invalid')
        refused = self.ok(self.decide(self.manager, claim, 'refuse', reason='Over the allowance'))
        self.assertEqual((refused['state'], refused['refusal_reason']), ('refused', 'Over the allowance'))
        self.assertEqual(refused['approval']['state'], 'rejected')
        self.refused(self.decide(self.hr, refused, 'approve'), 409, 'conflict')

    def test_the_claimant_and_outsiders_never_decide_through_the_process(self):
        self.publish_process()
        claim = self.submitted()
        for user in (self.claimant, self.colleague):
            with self.subTest(user=user.login):
                res = self.decide(user, claim, 'approve')
                self.assertIn(res.status_code, (403, 404), res.text)
        # HR waits for its own stage.
        self.refused(self.decide(self.hr, claim, 'approve'), 403)
        self.assertEqual(self.row(claim).state, 'submitted')

    def test_a_decision_at_a_stale_revision_or_without_a_process_is_a_conflict(self):
        self.publish_process()
        claim = self.submitted()
        self.refused(self.call(self.manager, 'POST', f"{CLAIMS}/{claim['id']}/approval", {'action': 'approve', 'revision': 99}), 409, 'conflict')
        self.refused(self.call(self.manager, 'POST', f"{CLAIMS}/{claim['id']}/approval", {'action': 'drop', 'revision': 1}), 422, 'invalid')
        self.policy(claim_approval='manager')
        self.refused(self.decide(self.manager, self.submitted(), 'approve'), 409, 'conflict')

    def test_a_claim_changed_after_filing_voids_the_decision_of_its_request(self):
        self.publish_process()
        claim = self.submitted()
        self.ok(self.decide(self.manager, claim, 'approve'))
        self.env.cr.execute('UPDATE liwan_hr_expense_claim SET revision = revision + 1 WHERE id = %s', [claim['id']])
        self.env.invalidate_all()
        # The last stage runs the effect, which finds the claim is no longer the one that was filed.
        self.refused(self.decide(self.hr, self.get(self.hr, claim['id']), 'approve'), 422, 'invalid')
        self.assertEqual(self.row(claim).state, 'submitted')

    def test_withdrawing_a_process_claim_withdraws_its_request_and_a_new_submit_files_another(self):
        self.publish_process()
        claim = self.submitted()
        request_id = claim['approval']['request_id']
        back = self.ok(self.step(self.claimant, claim, 'withdraw'))
        self.assertEqual((back['state'], back['approval']), ('draft', None))
        self.assertEqual(self.env['liwan.operation.request'].browse(request_id).state, 'withdrawn')
        self.refused(self.step(self.manager, claim, 'approve'), 404)
        again = self.ok(self.step(self.claimant, back, 'submit'))
        self.assertNotEqual(again['approval']['request_id'], request_id)
        self.assertEqual(again['approval']['state'], 'pending')

    def test_a_process_that_is_archived_after_the_setting_refuses_the_submit(self):
        process = self.publish_process()
        claim = self.draft()
        self.receipt(self.claimant, claim)
        process.action_archive(process.revision)
        self.refused(self.step(self.claimant, claim, 'submit'), 422, 'approval_process_missing')
        self.assertEqual(self.row(claim).state, 'draft')

    def test_a_process_stage_with_no_reviewer_refuses_the_submit_as_no_approver(self):
        self.publish_process([{'name': 'HR', 'reviewer_ids': [], 'resolver': APPROVERS}])
        self.env['liwan.access.service']._liwan_replace_assignments(self.hr, [])
        claim = self.draft()
        self.receipt(self.claimant, claim)
        self.refused(self.step(self.claimant, claim, 'submit'), 422, 'no_approver')
        self.assertEqual(self.row(claim).state, 'draft')

    def test_a_claimant_without_a_manager_skips_the_manager_stage(self):
        self.publish_process()
        self.claimant_emp.parent_id = False
        claim = self.submitted()
        self.assertEqual([step['status'] for step in claim['approval']['steps']], ['skipped', 'pending'])
        self.assertEqual(self.ok(self.decide(self.hr, claim, 'approve'))['state'], 'approved')

    def test_the_process_kind_is_offered_and_managed_by_the_expense_config_holder(self):
        kinds = [kind['key'] for kind in self.env['liwan.operation.process']._operations_execution_kinds()]
        self.assertIn('hr_expense_claim', kinds)
        resolvers = {entry['key'] for entry in self.env['liwan.operation.process']._operations_reviewer_resolvers('hr_expense_claim')}
        self.assertEqual(resolvers, {MANAGER, APPROVERS})
        processes = self.env['liwan.operation.process'].with_user(self.hr)
        self.assertEqual(processes._operations_manage_capability('hr_expense_claim'), 'hr.expenses.config')
        other = self.env['liwan.operation.process'].with_user(self.claimant)
        self.assertNotEqual(other._operations_manage_capability('hr_expense_claim'), 'hr.expenses.config')
