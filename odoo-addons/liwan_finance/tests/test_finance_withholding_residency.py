# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Vendor withholding (T2): the residency a bill is judged by survives a contact moved to another parent and the erase
of its party."""
from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged

from .common import company_values
from .test_finance_vendor_withholding import VendorWithholdingCase
from .write_common import PASSWORD, PAYMENTS


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceWithholdingResidency(VendorWithholdingCase):

    def pay(self, bill):
        return self.api('POST', PAYMENTS, json=self.pay_body([bill], payment_date='2026-10-10'))

    def plain_payment_reconcile(self, bill):
        """A plain payment of the bill's amount reconciled with it through the ORM, as the finance manager."""
        payment = self.env['account.payment'].with_company(self.company).create({
            'payment_type': 'outbound', 'partner_type': 'supplier', 'partner_id': self.resident_foreign.id,
            'amount': 1000, 'date': '2026-10-10', 'journal_id': self.bank.id,
        })
        payment.action_post()
        move = self.env['account.move'].browse(bill['id'])
        payable = (move | payment.move_id).line_ids.filtered(lambda line: line.account_id.account_type == 'liability_payable')
        payable.with_user(self.manager).with_company(self.company).reconcile()

    def assert_settlement_refused(self, bill):
        result = self.pay(bill)
        self.assertRefused(result, 422, 'withholding_required', 'invoice_ids')
        self.assertEqual(result.json()['details']['lines'], {str(bill['id']): [0]})
        with self.assertRaises(UserError) as caught, self.env.cr.savepoint():
            self.plain_payment_reconcile(bill)
        self.assertEqual(caught.exception.code, 'withholding_required')
        self.assertEqual(self.env['account.move'].browse(bill['id']).amount_residual, 1000)

    def test_detaching_or_re_parenting_the_billed_contact_keeps_the_withholding(self):
        self.set_mode('enforce')
        bill = self.bill(self.service_line(), partner=self.overseas_contact)
        for parent in (self.env['res.partner'], self.resident_foreign):
            with self.subTest(parent=parent.name):
                self.overseas_contact.parent_id = parent
                self.assertNotEqual(self.overseas_contact.commercial_partner_id, self.overseas)
                self.assert_settlement_refused(bill)

    def test_a_declared_party_given_a_resident_parent_keeps_its_declaration(self):
        self.set_mode('enforce')
        person = self.env['res.partner'].create({
            'name': 'Overseas consultant', 'supplier_rank': 1, 'liwan_party': True, 'liwan_non_resident': True,
            'country_id': self.env.ref('base.uk').id,
        })
        bill = self.bill(self.service_line(), partner=person)
        person.parent_id = self.resident_foreign
        self.assertEqual(person.commercial_partner_id, self.resident_foreign)
        self.assert_settlement_refused(bill)
        advance = self.api('POST', f'{PAYMENTS}/standalone', json={
            'payment_type': 'outbound', 'partner_id': person.id, 'amount': 100, 'payment_date': '2026-10-10',
            'journal_id': self.bank.id,
        })
        self.assertRefused(advance, 422, 'withholding_bill_first', 'partner_id')

    def test_an_erased_vendor_keeps_its_residency_with_its_bills_and_loses_it_without_them(self):
        """Owner decision 2: the declaration is a tax fact retained with the financial records."""
        self.set_mode('enforce')
        hooks = self.env['liwan.customers.privacy.hooks']
        billed = self.env['res.partner'].create({
            'name': 'Billed overseas vendor', 'is_company': True, 'supplier_rank': 1, 'liwan_party': True,
            'liwan_non_resident': True, 'company_id': self.company.id, 'country_id': self.env.ref('base.uk').id,
        })
        bill = self.bill(self.service_line(), partner=billed)
        hooks._liwan_subject_erase(billed)
        self.assertEqual((billed.active, billed.liwan_non_resident), (False, True))
        self.assertRefused(self.pay(bill), 422, 'withholding_required', 'invoice_ids')
        unbilled = self.env['res.partner'].create({
            'name': 'Unbilled overseas vendor', 'is_company': True, 'liwan_party': True, 'liwan_non_resident': True,
            'company_id': self.company.id,
        })
        hooks._liwan_subject_erase(unbilled)
        self.assertEqual((unbilled.active, unbilled.liwan_non_resident), (False, False))

    def test_an_eraser_without_finance_rights_keeps_the_residency_of_a_billed_vendor(self):
        """Fail closed: the caller of the erase reads no finance document, yet the declaration stays with the bills (in
        any company) and nothing about them reaches the caller."""
        branch = self.env['res.company'].create(company_values(
            'Residency branch', parent_id=self.company.id, country_id=self.env.ref('base.sa').id,
            currency_id=self.env.ref('base.SAR').id,
        ))
        billed, branch_billed, unbilled = self.env['res.partner'].create([{
            'name': name, 'is_company': True, 'supplier_rank': 1, 'liwan_party': True, 'liwan_non_resident': True,
            'country_id': self.env.ref('base.uk').id,
        } for name in ('Billed overseas vendor', 'Branch billed overseas vendor', 'Unbilled overseas vendor')])
        self.bill(self.service_line(), partner=billed)
        self.env['account.move'].with_company(branch).create({
            'move_type': 'in_invoice', 'partner_id': branch_billed.id, 'invoice_date': '2026-10-05',
            'invoice_line_ids': [Command.create({'name': 'Branch rent', 'quantity': 1, 'price_unit': 100})],
        })
        # The erase right is the built-in administrator's (no custom role carries it): a user of the company with no
        # finance role stands for its caller here, the hook checks no capability of its own.
        eraser = new_test_user(
            self.env, login='wht_eraser_only', password=PASSWORD, groups='liwan_core.group_employee',
            company_id=self.company.id, company_ids=[Command.set(self.company.ids)],
        )
        hooks = self.env['liwan.customers.privacy.hooks'].with_user(eraser).with_company(self.company)
        parties = billed | branch_billed | unbilled
        self.assertFalse(hooks._liwan_finance_subject(parties)['finance_documents'])
        self.assertEqual(hooks._liwan_subject_retained_tax_residence(parties), billed | branch_billed)
