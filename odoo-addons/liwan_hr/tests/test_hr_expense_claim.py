# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .expense_claim_case import CLAIM_KEYS, CLAIMS, SUMMARY_KEYS, ExpenseClaimCase


@tagged('post_install', '-at_install', 'liwan')
class TestHrExpenseClaim(ExpenseClaimCase):
    """The claim routes: filing and editing a draft, the state machine and its races, receipts and custody checks, who reads what."""

    # --- filing and editing ------------------------------------------------------------------------------

    def test_a_claimant_files_a_draft_for_their_own_employee(self):
        claim = self.draft()
        self.assertEqual(set(claim), CLAIM_KEYS)
        self.assertEqual((claim['state'], claim['total'], claim['line_count'], claim['revision']), ('draft', 40, 1, 1))
        self.assertEqual(claim['employee'], {'id': self.claimant_emp.id, 'name': 'Clm Claimant'})
        self.assertTrue(claim['name'].startswith('EXP/'))
        self.assertEqual(claim['allowed_actions'], ['edit', 'submit', 'cancel'])
        self.assertIsNone(claim['approval'])
        self.assertIsNone(claim['finance'])

    def test_a_draft_may_start_without_lines_and_the_employee_is_never_named(self):
        self.assertEqual(self.draft(lines=[])['line_count'], 0)
        body = {'date': '2026-12-01', 'funding': 'out_of_pocket', 'employee_id': self.colleague_emp.id}
        self.refused(self.call(self.claimant, 'POST', CLAIMS, body), 422, 'invalid')

    def test_a_claim_is_refused_when_its_body_is_wrong(self):
        good = self.line(category=self.category)
        for body in (
            {'funding': 'out_of_pocket'},
            {'date': '2026-12-01', 'funding': 'barter'},
            {'date': 'soon', 'funding': 'out_of_pocket'},
            {'date': '2026-12-01', 'funding': 'out_of_pocket', 'custody_id': 5},
            {'date': '2026-12-01', 'funding': 'custody'},
            {'date': '2026-12-01', 'funding': 'out_of_pocket', 'lines': [{**good, 'amount': 0}]},
            {'date': '2026-12-01', 'funding': 'out_of_pocket', 'lines': [{**good, 'amount': True}]},
            {'date': '2026-12-01', 'funding': 'out_of_pocket', 'lines': [{**good, 'color': 'red'}]},
            {'date': '2026-12-01', 'funding': 'out_of_pocket', 'lines': [{**good, 'category_id': 999999}]},
            {'date': '2026-12-01', 'funding': 'out_of_pocket', 'lines': [{**good, 'id': 999999}]},
        ):
            with self.subTest(body=body):
                self.refused(self.call(self.claimant, 'POST', CLAIMS, body), 422)

    def test_only_an_employee_with_the_capability_and_an_employee_record_files_a_claim(self):
        body = {'date': '2026-12-01', 'funding': 'out_of_pocket'}
        self.refused(self.call(self.officer, 'POST', CLAIMS, body), 422, 'invalid')
        nobody = self._user('clm_nobody', [])
        self.refused(self.call(nobody, 'POST', CLAIMS, body), 403)

    def test_a_patch_replaces_the_lines_updating_creating_and_deleting(self):
        claim = self.draft(lines=[self.line(10, self.category), self.line(20, self.category, description='Parking')])
        keep, drop = claim['lines']
        self.receipt(self.claimant, claim, drop)
        patched = self.ok(self.call(self.claimant, 'PATCH', f"{CLAIMS}/{claim['id']}", {
            'revision': claim['revision'],
            'lines': [{**self.line(15, self.meals, description='Lunch'), 'id': keep['id']}, self.line(5, self.category)],
        }))
        self.assertEqual([(line['amount'], line['description']) for line in patched['lines']], [(15, 'Lunch'), (5, 'Taxi to the client')])
        self.assertEqual(patched['lines'][0]['id'], keep['id'])
        self.assertEqual((patched['total'], patched['revision']), (20, claim['revision'] + 1))
        # The dropped line took its receipt with it.
        self.assertFalse(self.env['ir.attachment'].search([('res_model', '=', 'liwan.hr.expense.line'), ('res_id', '=', drop['id'])]))

    def test_a_patch_changes_the_day_and_the_funding_and_carries_the_revision(self):
        claim = self.draft()
        path = f"{CLAIMS}/{claim['id']}"
        self.refused(self.call(self.claimant, 'PATCH', path, {'date': '2026-12-02'}), 422, 'invalid')
        self.refused(self.call(self.claimant, 'PATCH', path, {'revision': 1}), 422, 'invalid')
        patched = self.ok(self.call(self.claimant, 'PATCH', path, {'revision': 1, 'date': '2026-12-02'}))
        self.assertEqual((patched['date'], patched['revision']), ('2026-12-02', 2))
        self.refused(self.call(self.claimant, 'PATCH', path, {'revision': 1, 'date': '2026-12-03'}), 409, 'conflict')
        self.refused(self.call(self.claimant, 'PATCH', path, {'revision': 2, 'funding': 'custody'}), 422, 'invalid')
        self.refused(self.call(self.claimant, 'PATCH', path, {'revision': 2, 'lines': [{**self.line(5, self.category), 'id': 999999}]}), 422, 'invalid')

    def test_only_the_claimant_edits_and_only_a_draft(self):
        claim = self.draft()
        path = f"{CLAIMS}/{claim['id']}"
        self.refused(self.call(self.colleague, 'PATCH', path, {'revision': 1, 'date': '2026-12-02'}), 404)
        self.refused(self.call(self.manager, 'PATCH', path, {'revision': 1, 'date': '2026-12-02'}), 404)
        submitted = self.submitted()
        self.refused(self.call(self.claimant, 'PATCH', f"{CLAIMS}/{submitted['id']}", {'revision': submitted['revision'], 'date': '2026-12-02'}), 409, 'conflict')

    # --- the state machine -------------------------------------------------------------------------------

    def test_a_claim_is_submitted_withdrawn_and_cancelled_by_its_claimant(self):
        claim = self.draft()
        self.receipt(self.claimant, claim)
        submitted = self.ok(self.step(self.claimant, claim, 'submit'))
        self.assertEqual((submitted['state'], submitted['approval_mode'], submitted['revision']), ('submitted', 'manager', 2))
        self.assertTrue(submitted['submitted_at'])
        self.assertEqual(submitted['allowed_actions'], ['withdraw'])
        self.assertEqual(submitted['approval']['mode'], 'manager')
        back = self.ok(self.step(self.claimant, submitted, 'withdraw'))
        self.assertEqual((back['state'], back['approval_mode'], back['submitted_at']), ('draft', None, None))
        cancelled = self.ok(self.step(self.claimant, back, 'cancel'))
        self.assertEqual((cancelled['state'], cancelled['allowed_actions']), ('cancelled', []))
        for action in ('submit', 'withdraw', 'cancel'):
            with self.subTest(action=action):
                self.refused(self.step(self.claimant, cancelled, action), 409, 'conflict')

    def test_a_step_at_a_stale_revision_or_in_the_wrong_state_is_a_conflict(self):
        claim = self.draft()
        self.receipt(self.claimant, claim)
        self.refused(self.step(self.claimant, claim, 'withdraw'), 409, 'conflict')
        stale = dict(claim)
        self.ok(self.step(self.claimant, claim, 'submit'))
        # Two requests read the same revision: the one that lost the race is refused, never applied twice.
        self.refused(self.step(self.claimant, stale, 'submit'), 409, 'conflict')
        self.refused(self.step(self.claimant, stale, 'cancel'), 409, 'conflict')
        self.assertEqual(self.row(claim).state, 'submitted')

    def test_a_step_names_the_revision_and_nothing_else(self):
        claim = self.draft()
        path = f"{CLAIMS}/{claim['id']}/submit"
        for body in ({}, {'revision': 0}, {'revision': '1'}, {'revision': 1, 'state': 'approved'}):
            with self.subTest(body=body):
                self.refused(self.call(self.claimant, 'POST', path, body), 422, 'invalid')

    def test_nobody_but_the_claimant_submits_withdraws_or_cancels(self):
        claim = self.draft()
        self.receipt(self.claimant, claim)
        for user in (self.manager, self.hr, self.colleague):
            with self.subTest(user=user.login):
                self.refused(self.step(user, claim, 'submit'), 404)
        submitted = self.ok(self.step(self.claimant, claim, 'submit'))
        for user in (self.manager, self.hr):
            for action in ('withdraw', 'cancel'):
                with self.subTest(user=user.login, action=action):
                    self.refused(self.step(user, submitted, action), 403)

    def test_a_claim_without_lines_is_not_submitted(self):
        claim = self.draft(lines=[])
        self.refused(self.step(self.claimant, claim, 'submit'), 422, 'invalid')

    # --- receipts ----------------------------------------------------------------------------------------

    def test_a_receipt_is_required_by_the_company_policy(self):
        claim = self.draft()
        self.refused(self.step(self.claimant, claim, 'submit'), 422, 'receipt_required')
        self.policy(receipt_required='off')
        self.ok(self.step(self.claimant, claim, 'submit'))

    def test_a_receipt_above_an_amount_is_required_for_the_lines_above_it(self):
        self.policy(receipt_required='above_amount', receipt_threshold=100)
        claim = self.draft(lines=[self.line(100, self.category), self.line(100.5, self.meals)])
        self.refused(self.step(self.claimant, claim, 'submit'), 422, 'receipt_required')
        self.receipt(self.claimant, claim, claim['lines'][1])
        self.ok(self.step(self.claimant, claim, 'submit'))

    def test_a_category_overrides_the_company_policy_in_both_directions(self):
        self.category.write({'requires_receipt': 'not_required'})
        self.assertEqual(self.ok(self.step(self.claimant, self.draft(), 'submit'))['state'], 'submitted')
        self.policy(receipt_required='off')
        self.meals.write({'requires_receipt': 'required'})
        claim = self.draft(lines=[self.line(5, self.meals)])
        self.refused(self.step(self.claimant, claim, 'submit'), 422, 'receipt_required')

    # --- custody -----------------------------------------------------------------------------------------

    def custody(self, amount=100, state='issued', employee=None):
        custody = self.env['liwan.hr.custody'].create({
            'employee_id': (employee or self.claimant_emp).id, 'amount': amount, 'purpose': 'Site visits',
        })
        # The finance bridge issues a custody; here it is left as the bridge's action leaves it.
        self.env.cr.execute('UPDATE liwan_hr_custody SET state = %s WHERE id = %s', [state, custody.id])
        self.env.invalidate_all()
        return custody

    def custody_claim(self, custody, amount):
        return self.draft(funding='custody', custody_id=custody.id, lines=[self.line(amount, self.category)])

    def test_a_custody_claim_needs_custody_on_and_the_claimants_own_custody(self):
        custody = self.custody()
        self.refused(self.call(self.claimant, 'POST', CLAIMS, {
            'date': '2026-12-01', 'funding': 'custody', 'custody_id': custody.id,
        }), 409, 'custody_off')
        self.policy(custody='on')
        theirs = self.custody(employee=self.colleague_emp)
        self.refused(self.call(self.claimant, 'POST', CLAIMS, {
            'date': '2026-12-01', 'funding': 'custody', 'custody_id': theirs.id,
        }), 422, 'invalid')
        self.assertEqual(self.custody_claim(custody, 10)['custody'], {'id': custody.id, 'name': custody.name})

    def test_a_custody_claim_fits_the_balance_after_the_claims_waiting_on_it(self):
        self.policy(custody='on', receipt_required='off')
        custody = self.custody(100)
        first = self.custody_claim(custody, 70)
        second = self.custody_claim(custody, 40)
        self.ok(self.step(self.claimant, first, 'submit'))
        self.refused(self.step(self.claimant, second, 'submit'), 422, 'custody_insufficient')
        # A claim that is withdrawn gives its share back.
        self.ok(self.step(self.claimant, self.get(self.claimant, first['id']), 'withdraw'))
        self.ok(self.step(self.claimant, second, 'submit'))

    def test_a_custody_claim_needs_an_issued_custody(self):
        self.policy(custody='on', receipt_required='off')
        for state in ('draft', 'cancelled', 'closed'):
            with self.subTest(state=state):
                claim = self.custody_claim(self.custody(100, state), 10)
                self.refused(self.step(self.claimant, claim, 'submit'), 422, 'custody_insufficient')

    def test_a_custody_with_a_draft_claim_against_it_is_not_cancelled(self):
        self.policy(custody='on')
        custody = self.custody(100, 'draft')
        claim = self.custody_claim(custody, 10)
        path = f'/api/v1/hr/expenses/custody/{custody.id}/cancel'
        self.refused(self.call(self.officer, 'POST', path, {'revision': custody.revision}), 409, 'conflict')
        self.ok(self.step(self.claimant, claim, 'cancel'))
        self.assertEqual(self.ok(self.call(self.officer, 'POST', path, {'revision': custody.revision}))['state'], 'cancelled')

    def test_custody_turned_off_after_filing_refuses_the_submit(self):
        self.policy(custody='on', receipt_required='off')
        claim = self.custody_claim(self.custody(), 10)
        self.policy(custody='off')
        self.refused(self.step(self.claimant, claim, 'submit'), 409, 'custody_off')

    # --- who reads what ----------------------------------------------------------------------------------

    def test_a_draft_is_read_by_its_claimant_only_and_a_submitted_claim_by_its_reviewers(self):
        draft = self.draft()
        for user in (self.manager, self.hr, self.colleague, self.officer):
            with self.subTest(user=user.login):
                self.refused(self.call(user, 'GET', f"{CLAIMS}/{draft['id']}"), 404)
        submitted = self.submitted()
        for user in (self.claimant, self.manager, self.hr):
            with self.subTest(user=user.login):
                self.assertEqual(self.get(user, submitted['id'])['id'], submitted['id'])
        for user in (self.colleague, self.officer):
            with self.subTest(user=user.login):
                self.refused(self.call(user, 'GET', f"{CLAIMS}/{submitted['id']}"), 404)

    def test_the_list_filters_by_state_employee_and_mine_and_pages(self):
        draft = self.draft()
        submitted = self.submitted()
        self.ok(self.step(self.claimant, self.draft(), 'cancel'))
        everything = self.ok(self.call(self.claimant, 'GET', CLAIMS))
        self.assertEqual((everything['total'], len(everything['items'])), (3, 3))
        self.assertEqual(set(everything['items'][0]), SUMMARY_KEYS)
        by_state = self.ok(self.call(self.claimant, 'GET', f'{CLAIMS}?state=draft'))
        self.assertEqual([row['id'] for row in by_state['items']], [draft['id']])
        self.refused(self.call(self.claimant, 'GET', f'{CLAIMS}?state=lost'), 422, 'invalid')
        mine = self.ok(self.call(self.manager, 'GET', f'{CLAIMS}?mine=1'))
        self.assertEqual(mine, {'items': [], 'total': 0})
        reports = self.ok(self.call(self.manager, 'GET', CLAIMS))
        self.assertEqual([row['id'] for row in reports['items']], [submitted['id']])
        employee = self.ok(self.call(self.hr, 'GET', f"{CLAIMS}?employee_id={self.claimant_emp.id}"))
        self.assertEqual(employee['total'], 1)
        page = self.ok(self.call(self.claimant, 'GET', f'{CLAIMS}?limit=1&offset=1'))
        self.assertEqual((page['total'], len(page['items'])), (3, 1))

    def test_the_routes_need_a_capability_and_the_feature(self):
        claim = self.draft()
        nobody = self._user('clm_nobody', [])
        self.refused(self.call(nobody, 'GET', CLAIMS), 403)
        self.refused(self.call(nobody, 'GET', f"{CLAIMS}/{claim['id']}"), 403)
        self.refused(self.call(nobody, 'POST', f"{CLAIMS}/{claim['id']}/submit", {'revision': 1}), 403)
        # The post holder reads the claims it posts but files none.
        self.assertEqual(self.ok(self.call(self.officer, 'GET', CLAIMS))['total'], 0)
        self.refused(self.call(self.officer, 'POST', CLAIMS, {'date': '2026-12-01', 'funding': 'out_of_pocket'}), 422)
