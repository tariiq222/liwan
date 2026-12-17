# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Vendor withholding (T2) on the other routes: bank matching, advances and refunds, revival, archiving, numbering,
replay and the shared party's root authority."""
from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import company_values
from .test_finance_vendor_withholding import VendorWithholdingCase
from .write_common import PARTNERS, PASSWORD, PAYMENTS
from odoo.addons.liwan_finance.models.account_tax import WITHHOLDING_SEQUENCE_CODE
from odoo.addons.liwan_finance.models.fiscal_position import resolve_template_record
from odoo.addons.liwan_finance.models.posting_gate import PostingRefused

STATEMENTS = '/api/v1/finance/bank-statements'
STATEMENT_LINES = '/api/v1/finance/bank-statement-lines'
TAXES = '/api/v1/finance/taxes'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceWithholdingGuards(VendorWithholdingCase):

    def pay(self, bill, day='2026-10-10', **overrides):
        return self.api('POST', PAYMENTS, json=self.pay_body([bill], payment_date=day, **overrides))

    def advance(self, partner=None, amount=100, **overrides):
        return self.api('POST', f'{PAYMENTS}/standalone', json={
            'payment_type': 'outbound', 'partner_id': (partner or self.overseas).id, 'amount': amount,
            'payment_date': '2026-10-10', 'journal_id': self.bank.id, **overrides,
        })

    def payable(self, bill):
        return self.env['account.move'].browse(bill['id']).line_ids.filtered(
            lambda line: line.account_id.account_type == 'liability_payable',
        )

    def statement_line(self, amount=-1000, ref='Overseas rent'):
        result = self.api('POST', STATEMENTS, json={
            'journal_id': self.bank.id, 'date': '2026-10-10',
            'lines': [{'date': '2026-10-10', 'payment_ref': ref, 'amount': amount, 'partner_id': self.overseas.id}],
        })
        self.assertEqual(result.status_code, 201, result.text)
        return self.env['account.bank.statement'].browse(result.json()['id'])

    def reconcile(self, statement, items):
        return self.api('POST', f'{STATEMENT_LINES}/{statement.line_ids.id}/reconcile', json={'move_line_ids': items.ids})

    def manual_payable_entry(self, amount=1000):
        """A credit on the vendor's payable booked by hand: no bill, no withholding."""
        journal = self._journal(self.company, 'general')
        payable = self.overseas.with_company(self.company).property_account_payable_id
        expense = self.env['account.account'].search([
            ('company_ids', 'in', self.company.ids), ('account_type', '=', 'expense'),
        ], limit=1)
        entry = self.env['account.move'].with_company(self.company).create({
            'move_type': 'entry', 'journal_id': journal.id, 'date': '2026-10-05',
            'line_ids': [
                Command.create({'account_id': expense.id, 'debit': amount, 'partner_id': self.overseas.id}),
                Command.create({'account_id': payable.id, 'credit': amount, 'partner_id': self.overseas.id}),
            ],
        })
        entry.action_post()
        return entry.line_ids.filtered(lambda line: line.account_id == payable)

    # ---- bank: manual and automatic matching ----

    def test_a_bank_line_settles_a_covered_bill_but_never_a_deducted_or_uncovered_one(self):
        self.set_mode('enforce')
        covered = self.bill(self.service_line(self.rent_g))
        result = self.reconcile(self.statement_line(), self.payable(covered))
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(self.env['account.move'].browse(covered['id']).payment_state in ('paid', 'in_payment'), True)
        for bill in (self.bill(self.service_line(self.rent_d)), self.bill(self.service_line())):
            with self.subTest(bill=bill['id']):
                self.assertRefused(self.reconcile(self.statement_line(), self.payable(bill)), 422, 'withholding_required')

    def test_a_bank_line_booked_to_the_vendor_payable_without_a_bill_is_an_advance(self):
        self.set_mode('enforce')
        item = self.manual_payable_entry()
        self.assertRefused(self.reconcile(self.statement_line(), item), 422, 'withholding_required')
        self.set_mode('suggest')
        self.assertEqual(self.reconcile(self.statement_line(), item).status_code, 200)

    def test_automatic_matching_refuses_a_deducted_bill_and_matches_a_covered_one(self):
        self.set_mode('enforce')
        deducted = self.bill(self.service_line(self.rent_d))
        statement = self.statement_line()
        result = self.api('POST', f'{STATEMENTS}/{statement.id}/auto-reconcile', json={'apply': True})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual([row['reason'] for row in result.json()['review']], ['failed'])
        self.assertIn('withholding', result.json()['review'][0]['message'])
        self.assertFalse(statement.line_ids.is_reconciled)
        self.assertEqual(self.env['account.move'].browse(deducted['id']).amount_residual, 1000)
        self.env['account.move'].browse(deducted['id']).button_cancel()
        self.bill(self.service_line(self.rent_g))
        matched = self.api('POST', f'{STATEMENTS}/{statement.id}/auto-reconcile', json={'apply': True}).json()
        self.assertEqual(len(matched['matched']), 1)
        self.assertTrue(statement.line_ids.is_reconciled)

    # ---- advances and refunds: decided by the party and the direction ----

    def test_a_customer_label_does_not_turn_an_advance_into_a_refund(self):
        self.set_mode('enforce')
        self.assertRefused(self.advance(partner_type='customer'), 422, 'withholding_required', 'partner_id')
        self.assertRefused(self.advance(), 422, 'withholding_required', 'partner_id')
        self.assertEqual(self.advance(partner_type='customer', payment_type='inbound').status_code, 201)

    def test_a_refund_to_a_non_resident_customer_fits_its_open_credit(self):
        credit = self.env['account.move'].with_company(self.company).create({
            'move_type': 'out_refund', 'partner_id': self.overseas.id, 'invoice_date': '2026-10-05',
            'invoice_line_ids': [Command.create({'name': 'Returned service', 'quantity': 1, 'price_unit': 500, 'tax_ids': [Command.set([])]})],
        })
        credit.action_post()
        self.set_mode('enforce')
        self.assertEqual(self.advance(partner_type='customer', amount=300).status_code, 201)
        self.assertRefused(self.advance(partner_type='customer', amount=600), 422, 'withholding_required')

    def test_a_draft_made_before_enforce_is_refused_at_post_by_route_offer_and_orm(self):
        self.payment_mode('draft_then_post')
        draft = self.advance().json()
        self.assertEqual(draft['state'], 'draft')
        self.set_mode('enforce')
        detail = self.api('GET', f"{PAYMENTS}/{draft['id']}").json()
        self.assertIn({'action': 'post', 'reason': 'withholding_required'}, detail['blocked_actions'])
        self.assertRefused(self.api('POST', f"{PAYMENTS}/{draft['id']}/post"), 422, 'withholding_required')
        payment = self.env['account.payment'].browse(draft['id']).with_user(self.manager).with_company(self.company)
        with self.assertRaises(PostingRefused) as caught:
            payment.action_post()
        self.assertEqual(caught.exception.code, 'withholding_required')

    def test_a_draft_whose_party_is_flagged_later_is_refused_at_post(self):
        self.payment_mode('draft_then_post')
        self.set_mode('enforce')
        draft = self.advance(partner=self.resident_foreign).json()
        self.resident_foreign.liwan_non_resident = True
        self.assertRefused(self.api('POST', f"{PAYMENTS}/{draft['id']}/post"), 422, 'withholding_required')

    def test_an_edit_that_makes_a_draft_an_advance_is_refused(self):
        self.payment_mode('draft_then_post')
        self.set_mode('enforce')
        draft = self.env['account.payment'].browse(self.advance(partner=self.resident_foreign).json()['id'])
        manager = draft.with_user(self.manager).with_company(self.company)
        for values in ({'partner_id': self.overseas.id}, ):
            with self.subTest(values=values), self.assertRaises(PostingRefused):
                manager.write(values)
        inbound = self.env['account.payment'].browse(
            self.advance(partner=self.overseas, payment_type='inbound', partner_type='customer').json()['id'],
        ).with_user(self.manager).with_company(self.company)
        with self.assertRaises(PostingRefused):
            inbound.write({'payment_type': 'outbound'})
        refund = self.env['account.move'].with_company(self.company).create({
            'move_type': 'out_refund', 'partner_id': self.overseas.id, 'invoice_date': '2026-10-05',
            'invoice_line_ids': [Command.create({'name': 'Returned', 'quantity': 1, 'price_unit': 200, 'tax_ids': [Command.set([])]})],
        })
        refund.action_post()
        small = self.advance(partner_type='customer', amount=150).json()
        self.assertRefused(self.api('PATCH', f"{PAYMENTS}/{small['id']}", json={'amount': 500}), 422, 'withholding_required')

    # ---- revival, archiving, numbering ----

    def test_a_cancelled_withholding_payment_is_not_revived_and_keeps_one_set_of_lines(self):
        payment = self.pay(self.bill(self.service_line(self.rent_d))).json()
        path = f"{PAYMENTS}/{payment['id']}"
        cancelled = self.api('POST', f'{path}/cancel').json()
        self.assertIn({'action': 'reset_to_draft', 'reason': 'payment_intent_stale'}, cancelled['blocked_actions'])
        self.assertRefused(self.api('POST', f'{path}/reset-to-draft'), 422, 'payment_intent_stale')
        record = self.env['account.payment'].browse(payment['id'])
        self.assertEqual((record.state, len(record.withholding_line_ids)), ('canceled', 1))

    def test_a_reset_advance_is_rechecked_when_it_posts_again(self):
        advance = self.advance().json()
        path = f"{PAYMENTS}/{advance['id']}"
        self.assertEqual(self.api('POST', f'{path}/cancel').status_code, 200)
        self.assertEqual(self.api('POST', f'{path}/reset-to-draft').status_code, 200)
        self.set_mode('enforce')
        self.assertRefused(self.api('POST', f'{path}/post'), 422, 'withholding_required')
        self.set_mode('suggest')
        self.assertEqual(self.api('POST', f'{path}/post').status_code, 200)

    def test_a_withholding_tax_used_by_open_bills_is_not_archived(self):
        bill = self.bill(self.service_line(self.royalty_d))
        result = self.api('POST', f'{TAXES}/{self.royalty_d.id}/archive')
        self.assertRefused(result, 422, 'invalid')
        self.assertEqual(result.json()['details']['reason'], 'withholding_in_use')
        with self.assertRaises(PostingRefused) as caught:
            self.royalty_d.with_user(self.manager).with_company(self.company).write({'active': False})
        self.assertEqual(caught.exception.details['reason'], 'withholding_in_use')
        self.assertEqual(self.pay(bill).status_code, 201)
        settled = self.api('POST', f'{TAXES}/{self.royalty_d.id}/archive')
        self.assertEqual(settled.json()['details']['reason'], 'protected_position')
        self.assertTrue(self.royalty_d.active)

    def test_a_clean_company_numbers_its_deducted_withholding_out_of_the_box(self):
        company = self._fresh_company_manager('Fresh withholding company', 'wht_fresh', PASSWORD)
        rent_d = resolve_template_record(self.env, company, 'sa_withholding_tax_5_rental_d')
        sequence = self.env['ir.sequence'].search([('code', '=', WITHHOLDING_SEQUENCE_CODE), ('company_id', '=', company.id)])
        self.assertEqual((rent_d.active, rent_d.withholding_sequence_id), (False, sequence))
        self.env['liwan.finance.settings']._liwan_provision_all()
        self.assertEqual(len(self.env['ir.sequence'].search([('code', '=', WITHHOLDING_SEQUENCE_CODE), ('company_id', '=', company.id)])), 1)
        self.authenticate('wht_fresh', PASSWORD)
        self.assertEqual(self.api('POST', f'{TAXES}/{rent_d.id}/unarchive').status_code, 200)
        rcp = resolve_template_record(self.env, company, 'sa_rcp_tax_15')
        bank = self._journal(company, 'bank')
        bill = self.posted_invoice({
            'move_type': 'in_invoice', 'partner_id': self.overseas.id, 'invoice_date': '2026-10-05',
            'lines': [{'name': 'Office rent', 'quantity': 1, 'price_unit': 1000, 'purchase_nature': 'service',
                       'tax_ids': [rcp.id, rent_d.id]}],
        })
        result = self.api('POST', PAYMENTS, json={
            'invoice_ids': [bill['id']], 'amount': 1000, 'payment_date': '2026-10-10', 'journal_id': bank.id,
        })
        self.assertEqual(result.status_code, 201, result.text)
        line = self.env['account.payment'].browse(result.json()['id']).withholding_line_ids
        self.assertEqual(len(line), 1)
        self.assertTrue(line.name.startswith('WHT/'), line.name)
        self.assertEqual(result.json()['net_amount'], 950)

    def test_a_configured_sequence_is_never_replaced(self):
        configured = self.rent_d.withholding_sequence_id
        self.env['account.tax']._liwan_provision_withholding_sequences(self.company)
        self.assertEqual(self.rent_d.withholding_sequence_id, configured)

    # ---- replay ----

    def test_a_replayed_withholding_registration_answers_the_same_and_creates_nothing(self):
        bill = self.bill(self.service_line(self.rent_d))
        body = self.pay_body([bill], payment_date='2026-10-10')
        headers = {'Content-Type': 'application/json', 'Idempotency-Key': 'wht-replay-1'}
        first = self.url_open(PAYMENTS, json=body, headers=headers, method='POST')
        self.assertEqual(first.status_code, 201, first.text)
        count = self.env['account.payment.withholding.line'].search_count([])
        second = self.url_open(PAYMENTS, json=body, headers=headers, method='POST')
        self.assertEqual((second.status_code, second.json()), (201, first.json()))
        self.assertEqual(self.env['account.payment.withholding.line'].search_count([]), count)
        self.assertEqual(first.json()['net_amount'], 950)

    # ---- shared party ----

    def test_a_branch_manager_alone_cannot_declare_a_shared_party(self):
        branch = self.env['res.company'].create(company_values(
            'Withholding branch office', parent_id=self.company.id, country_id=self.env.ref('base.sa').id,
            currency_id=self.env.ref('base.SAR').id,
        ))
        role = self.env.ref('liwan_finance.role_finance_manager').id
        branch_only = new_test_user(
            self.env, login='wht_branch_only', password=PASSWORD, groups='liwan_core.group_employee',
            company_id=branch.id, company_ids=[Command.set(branch.ids)],
        )
        self.env['liwan.access.service']._liwan_replace_assignments(branch_only, [{'role_id': role, 'company_id': branch.id}])
        both = new_test_user(
            self.env, login='wht_branch_root', password=PASSWORD, groups='liwan_core.group_employee',
            company_id=self.company.id, company_ids=[Command.set((branch | self.company).ids)],
        )
        # Assignments are replaced for the user's working company, one company at a time.
        self.env['liwan.access.service']._liwan_replace_assignments(both, [{'role_id': role, 'company_id': self.company.id}])
        both.company_id = branch
        self.env['liwan.access.service']._liwan_replace_assignments(both, [{'role_id': role, 'company_id': branch.id}])
        self.assertFalse(self.overseas.company_id)
        self.authenticate('wht_branch_only', PASSWORD)
        self.assertRefused(self.api('PATCH', f'{PARTNERS}/{self.overseas.id}', json={'non_resident': False}), 403, 'forbidden')
        self.assertTrue(self.overseas.liwan_non_resident)
        self.authenticate('wht_branch_root', PASSWORD)
        result = self.api('PATCH', f'{PARTNERS}/{self.overseas.id}', json={'non_resident': False})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertFalse(self.overseas.liwan_non_resident)

    def test_branch_payment_and_bank_readers_read_the_roots_withholding_taxes(self):
        branch = self.env['res.company'].create(company_values(
            'Withholding reader branch', parent_id=self.company.id, country_id=self.env.ref('base.sa').id,
            currency_id=self.env.ref('base.SAR').id,
        ))
        for key, permission, reads in (
            ('wht_branch_payments', 'finance.payments.read', True), ('wht_branch_bank', 'finance.bank.read', True),
            ('wht_branch_journals', 'finance.journals.read', False),
        ):
            with self.subTest(permission=permission):
                user = new_test_user(
                    self.env, login=key, password=PASSWORD, groups='liwan_core.group_employee',
                    company_id=branch.id, company_ids=[Command.set(branch.ids)],
                )
                role = self.env['liwan.access.role'].with_company(branch)._liwan_access_create({
                    'key': key, 'name_ar': key,
                    'permission_ids': [Command.set(self.env['liwan.access.permission'].search([('key', '=', permission)]).ids)],
                })
                self.env['liwan.access.service']._liwan_replace_assignments(user, [{'role_id': role.id, 'company_id': branch.id}])
                self.env.invalidate_all()
                visible = self.env['account.tax'].with_user(user).with_company(branch).search([('id', '=', self.rent_d.id)])
                self.assertEqual(bool(visible), reads)
