# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Scheduled vendor bills (R1) recheck their vendor withholding (T2) when the cron posts them."""
from odoo import Command
from odoo.tests import tagged

from .test_finance_recurring_cron import RecurringCase
from odoo.addons.liwan_finance.models.fiscal_position import (
    SA_TAX_RCP_15,
    resolve_template_record,
)


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceRecurringWithholding(RecurringCase):

    def setUp(self):
        super().setUp()
        self.rent_d = resolve_template_record(self.env, self.company, 'sa_withholding_tax_5_rental_d')
        self.rent_d.active = True
        self.rcp = resolve_template_record(self.env, self.company, SA_TAX_RCP_15)
        self.overseas = self.env['res.partner'].create({
            'name': 'Overseas Consulting LLC', 'country_id': self.env.ref('base.uk').id, 'supplier_rank': 1,
            'is_company': True, 'liwan_party': True, 'liwan_non_resident': True,
        })
        self.resident = self.env['res.partner'].create({
            'name': 'Local Landlord', 'country_id': self.env.ref('base.sa').id, 'supplier_rank': 1, 'liwan_party': True,
        })

    def scheduled_bill(self, partner, taxes=(), nature='service'):
        bill = self.env['account.move'].with_company(self.company).create({
            'move_type': 'in_invoice', 'partner_id': partner.id, 'invoice_date': self.today,
            'invoice_line_ids': [Command.create({
                'name': 'Consulting', 'quantity': 1, 'price_unit': 1000, 'liwan_purchase_nature': nature,
                'tax_ids': [Command.set([tax.id for tax in taxes])],
            })],
        })
        bill.with_user(self.manager).auto_post = 'monthly'
        return bill

    def test_a_scheduled_bill_missing_its_withholding_is_held_under_enforce_and_the_run_goes_on(self):
        self.configure(vendor_withholding='enforce')
        uncovered = self.scheduled_bill(self.overseas)
        # A cross-border service carries its reverse-charge VAT as well, so it still waits for the supplier invoice.
        covered = self.scheduled_bill(self.overseas, [self.rcp, self.rent_d])
        resident = self.scheduled_bill(self.resident)
        self.run_cron()
        self.assertEqual((uncovered.state, uncovered.liwan_hold_reason), ('draft', 'withholding_required'))
        self.assertEqual(self.copies(uncovered).auto_post, 'monthly')
        self.assertEqual((covered.state, covered.liwan_hold_reason), ('draft', 'supplier_invoice_required'))
        self.assertEqual(resident.state, 'posted')
        answer = self.api('GET', f'/api/v1/finance/invoices/{uncovered.id}').json()
        self.assertEqual(answer['schedule']['held'], {'reason': 'withholding_required'})

    def test_a_vendor_flagged_after_scheduling_is_rechecked_and_suggest_still_posts(self):
        bill = self.scheduled_bill(self.resident)
        self.resident.liwan_non_resident = True
        self.configure(vendor_withholding='suggest')
        self.run_cron()
        self.assertEqual(bill.state, 'posted')
        later = self.scheduled_bill(self.resident)
        self.configure(vendor_withholding='enforce')
        self.run_cron()
        self.assertEqual((later.state, later.liwan_hold_reason), ('draft', 'withholding_required'))

    def test_a_wrong_withholding_selection_is_held_in_every_mode(self):
        self.configure(vendor_withholding='off')
        goods = self.scheduled_bill(self.overseas, [self.rent_d], nature='goods')
        fine = self.scheduled_bill(self.resident)
        self.run_cron()
        self.assertEqual((goods.state, goods.liwan_hold_reason), ('draft', 'withholding_invalid'))
        self.assertEqual(fine.state, 'posted')
