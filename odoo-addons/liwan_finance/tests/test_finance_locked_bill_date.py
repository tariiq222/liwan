# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import tagged

from .oca_common import ASSETS, LiwanFinanceOcaCase
from .write_common import INVOICES
from odoo.addons.liwan_finance.models.posting_gate import PostingRefused

LOCKED_DAY = '2026-10-10'
LOCK = '2026-10-31'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceLockedBillDate(LiwanFinanceOcaCase):
    """locked_bill_date: first_open_period (default) vs refuse for purchase documents; sale/entries/payments always refused."""

    def set_mode(self, mode, company=None):
        company = company or self.company
        self.env['liwan.finance.settings']._liwan_ensure(company).write({'locked_bill_date': mode})

    # --- refuse mode ------------------------------------------------------------------------------------

    def test_refuse_mode_blocks_purchase_documents_on_invoice_date(self):
        self.set_mode('refuse')
        self.force_lock(LOCK)
        for move_type in ('in_invoice', 'in_refund'):
            with self.subTest(move_type=move_type):
                res = self.api('POST', INVOICES, json=self.bill_body(move_type=move_type, invoice_date=LOCKED_DAY))
                self.assertRefused(res, 422, 'period_locked', 'invoice_date')
        # Existing draft created before lock is refused on PATCH and POST.
        self.company.fiscalyear_lock_date = False
        draft = self.create_invoice(self.bill_body(invoice_date=LOCKED_DAY))
        self.force_lock(LOCK)
        self.assertRefused(self.api('PATCH', f'{INVOICES}/{draft["id"]}', json={'ref': 'Late'}), 422, 'period_locked', 'invoice_date')
        self.assertRefused(self.api('POST', f'{INVOICES}/{draft["id"]}/post', json={}), 422, 'period_locked', 'invoice_date')
        detail = self.api('GET', f'{INVOICES}/{draft["id"]}').json()
        self.assertIn({'action': 'post', 'reason': 'period_locked'}, detail['blocked_actions'])

        # Purchase receipt via ORM is also refused in refuse mode.
        receipt = self.env['account.move'].with_company(self.company).create({
            'move_type': 'in_receipt',
            'partner_id': self.vendor.id,
            'invoice_date': LOCKED_DAY,
            'invoice_line_ids': [Command.create({'name': 'Receipt', 'quantity': 1, 'price_unit': 50, 'tax_ids': [Command.clear()]})],
        })
        with self.assertRaises(PostingRefused) as refusal:
            receipt.action_post()
        self.assertEqual((refusal.exception.code, refusal.exception.field), ('period_locked', 'date'))

    # --- first_open_period mode (default) ---------------------------------------------------------------

    def test_first_open_period_posts_late_vendor_bill_and_refund_with_invoice_date_kept_and_date_moved(self):
        self.force_lock(LOCK)
        for move_type in ('in_invoice', 'in_refund'):
            with self.subTest(move_type=move_type):
                created = self.api('POST', INVOICES, json=self.bill_body(move_type=move_type, invoice_date=LOCKED_DAY))
                self.assertEqual(created.status_code, 201, created.text)
                draft = created.json()
                self.assertEqual(draft['invoice_date'], LOCKED_DAY)
                self.assertGreater(draft['date'], LOCK)
                self.assertIn('post', draft['allowed_actions'])
                patched = self.api('PATCH', f'{INVOICES}/{draft["id"]}', json={'ref': 'SUP-1'})
                self.assertEqual(patched.status_code, 200, patched.text)
                posted = self.api('POST', f'{INVOICES}/{draft["id"]}/post', json={})
                self.assertEqual(posted.status_code, 200, posted.text)
                body = posted.json()
                self.assertEqual((body['state'], body['invoice_date']), ('posted', LOCKED_DAY))
                self.assertGreater(body['date'], LOCK)
                move = self.env['account.move'].browse(body['id'])
                self.assertEqual(move.date.isoformat(), body['date'])
                self.assertTrue(all(line.date == move.date for line in move.line_ids))

        # List endpoint also exposes accounting `date`.
        listed = self.api('GET', f'{INVOICES}?move_type=in_invoice').json()['items']
        self.assertTrue(all('date' in item and item['date'] for item in listed))

    def test_first_open_period_handles_tax_lock_date_and_purchase_receipt(self):
        self.force_lock('2026-10-31', 'tax_lock_date')
        taxed = self.api('POST', INVOICES, json=self.bill_body(invoice_date=LOCKED_DAY))
        self.assertEqual(taxed.status_code, 201, taxed.text)
        posted = self.api('POST', f'{INVOICES}/{taxed.json()["id"]}/post', json={})
        self.assertEqual(posted.status_code, 200, posted.text)
        self.assertEqual(posted.json()['invoice_date'], LOCKED_DAY)
        self.assertGreater(posted.json()['date'], '2026-10-31')

        # in_receipt via ORM also moves date past the lock and keeps invoice_date.
        self.force_lock('2026-10-31', 'fiscalyear_lock_date')
        receipt = self.env['account.move'].with_company(self.company).create({
            'move_type': 'in_receipt',
            'partner_id': self.vendor.id,
            'invoice_date': LOCKED_DAY,
            'invoice_line_ids': [Command.create({'name': 'Receipt', 'quantity': 1, 'price_unit': 50, 'tax_ids': [Command.clear()]})],
        })
        receipt.action_post()
        self.assertEqual((receipt.state, receipt.invoice_date.isoformat()), ('posted', LOCKED_DAY))
        self.assertGreater(receipt.date.isoformat(), '2026-10-31')

    def test_asset_from_late_bill_starts_on_the_moved_accounting_date(self):
        profile = self.asset_profile(self.company)
        self.force_lock(LOCK)
        body = self.bill_body(
            invoice_date=LOCKED_DAY,
            lines=[{
                'name': 'Laptop', 'quantity': 1, 'price_unit': 6000,
                'account_id': self.account('106002').id, 'asset_profile_id': profile.id, 'tax_ids': [],
            }],
        )
        created = self.api('POST', INVOICES, json=body)
        self.assertEqual(created.status_code, 201, created.text)
        posted = self.api('POST', f'{INVOICES}/{created.json()["id"]}/post', json={})
        self.assertEqual(posted.status_code, 200, posted.text)
        moved_date = posted.json()['date']
        self.assertGreater(moved_date, LOCK)
        asset_ref = posted.json()['lines'][0]['asset']
        self.assertIsNotNone(asset_ref)
        asset_detail = self.api('GET', f'{ASSETS}/{asset_ref["id"]}').json()
        self.assertEqual(asset_detail['date_start'], moved_date)

    def test_vendor_credit_and_debit_notes_follow_locked_bill_date_while_customer_notes_always_refuse(self):
        posted_bill = self.posted_invoice(self.bill_body(invoice_date='2026-10-15'))
        posted_sale = self.posted_invoice(self.invoice_body(invoice_date='2026-10-15'))
        self.force_lock(LOCK)

        # first_open_period (default): vendor credit & debit notes with locked date succeed and move date past lock.
        v_credit = self.api('POST', f'{INVOICES}/{posted_bill["id"]}/credit-note', json={'date': LOCKED_DAY})
        self.assertEqual(v_credit.status_code, 201, v_credit.text)
        self.assertEqual(v_credit.json()['invoice_date'], LOCKED_DAY)
        self.assertGreater(v_credit.json()['date'], LOCK)
        v_credit_posted = self.api('POST', f'{INVOICES}/{v_credit.json()["id"]}/post', json={})
        self.assertEqual(v_credit_posted.status_code, 200, v_credit_posted.text)
        self.assertGreater(v_credit_posted.json()['date'], LOCK)

        v_debit = self.api('POST', f'{INVOICES}/{posted_bill["id"]}/debit-note', json={'date': LOCKED_DAY, 'copy_lines': True})
        self.assertEqual(v_debit.status_code, 201, v_debit.text)
        self.assertEqual(v_debit.json()['invoice_date'], LOCKED_DAY)
        self.assertGreater(v_debit.json()['date'], LOCK)
        v_debit_posted = self.api('POST', f'{INVOICES}/{v_debit.json()["id"]}/post', json={})
        self.assertEqual(v_debit_posted.status_code, 200, v_debit_posted.text)
        self.assertGreater(v_debit_posted.json()['date'], LOCK)

        # Customer notes remain refused even in first_open_period mode.
        self.assertRefused(
            self.api('POST', f'{INVOICES}/{posted_sale["id"]}/credit-note', json={'date': LOCKED_DAY}),
            422, 'period_locked', 'date',
        )
        self.assertRefused(
            self.api('POST', f'{INVOICES}/{posted_sale["id"]}/debit-note', json={'date': LOCKED_DAY, 'copy_lines': True}),
            422, 'period_locked', 'date',
        )

        # refuse mode: vendor credit & debit notes are refused with 422 period_locked on date.
        self.set_mode('refuse')
        self.assertRefused(
            self.api('POST', f'{INVOICES}/{posted_bill["id"]}/credit-note', json={'date': LOCKED_DAY}),
            422, 'period_locked', 'date',
        )
        self.assertRefused(
            self.api('POST', f'{INVOICES}/{posted_bill["id"]}/debit-note', json={'date': LOCKED_DAY, 'copy_lines': True}),
            422, 'period_locked', 'date',
        )

    # --- sale documents, manual entries and payments are ALWAYS refused ---------------------------------

    def test_sale_documents_manual_entries_and_payments_are_always_refused_in_both_modes(self):
        self.force_lock(LOCK)
        for mode in ('first_open_period', 'refuse'):
            self.set_mode(mode)
            with self.subTest(mode=mode):
                for move_type in ('out_invoice', 'out_refund'):
                    res = self.api('POST', INVOICES, json=self.invoice_body(move_type=move_type, invoice_date=LOCKED_DAY))
                    self.assertRefused(res, 422, 'period_locked', 'invoice_date')
                sale_receipt = self.env['account.move'].with_company(self.company).create({
                    'move_type': 'out_receipt',
                    'partner_id': self.partner.id,
                    'invoice_date': LOCKED_DAY,
                    'invoice_line_ids': [Command.create({'name': 'Sale', 'quantity': 1, 'price_unit': 100, 'tax_ids': [Command.clear()]})],
                })
                with self.assertRaises(PostingRefused):
                    sale_receipt.action_post()
                entry = self.env['account.move'].with_company(self.company).create({
                    'move_type': 'entry', 'date': LOCKED_DAY, 'journal_id': self._journal(self.company, 'general').id,
                    'line_ids': [
                        Command.create({'account_id': self.account('101001').id, 'debit': 10, 'credit': 0, 'name': 'x'}),
                        Command.create({'account_id': self.account('500001').id, 'debit': 0, 'credit': 10, 'name': 'x'}),
                    ],
                })
                with self.assertRaises(PostingRefused):
                    entry.action_post()
                payment = self.env['account.payment'].with_company(self.company).create({
                    'payment_type': 'outbound', 'partner_type': 'supplier', 'partner_id': self.vendor.id,
                    'amount': 10, 'date': LOCKED_DAY, 'journal_id': self.bank.id,
                })
                with self.assertRaises(PostingRefused):
                    payment.action_post()

    # --- per-company branch isolation -------------------------------------------------------------------

    def test_locked_bill_date_is_read_for_the_moves_company_not_the_working_company(self):
        branch = self.env['res.company'].create({'name': 'Bill Date Branch', 'parent_id': self.company.id})
        accounts = self.env['account.account'].search([('company_ids', 'in', self.company.ids)])
        payable = accounts.filtered(lambda account: account.account_type == 'liability_payable')[:1]
        expense = accounts.filtered(lambda account: account.account_type == 'expense')[:1]
        self.vendor.with_company(branch).write({'property_account_payable_id': payable.id})
        branch_journal = self._journal(branch, 'purchase')
        self.manager.company_ids = [Command.set((self.company | branch).ids)]
        role = self.env['liwan.access.role'].with_company(branch)._liwan_access_create({
            'key': 'branch_bills_iso', 'name_ar': 'مدير فواتير الفرع',
            'permission_ids': [Command.set(self.env['liwan.access.permission'].search([
                ('key', 'in', ('finance.invoices.read', 'finance.invoices.manage', 'finance.invoices.post')),
            ]).ids)],
        })
        self.env['liwan.access.assignment']._liwan_access_create({
            'user_id': self.manager.id, 'role_id': role.id, 'company_id': branch.id,
        })
        self.force_lock(LOCK, company=self.company)

        def make_bill(company, journal):
            return self.env['account.move'].with_company(company).create({
                'move_type': 'in_invoice',
                'partner_id': self.vendor.id,
                'journal_id': journal.id,
                'invoice_date': LOCKED_DAY,
                'invoice_date_due': LOCKED_DAY,
                'company_id': company.id,
                'invoice_line_ids': [Command.create({
                    'name': 'Supply', 'quantity': 1, 'price_unit': 50,
                    'account_id': expense.id, 'tax_ids': [Command.clear()],
                })],
            })

        parent_journal = self._journal(self.company, 'purchase')

        # Parent first_open_period, branch refuse: acting from PARENT session (env.company != record.company_id).
        self.set_mode('first_open_period', self.company)
        self.set_mode('refuse', branch)
        branch_bill = make_bill(branch, branch_journal)
        bound_branch_bill = branch_bill.with_company(self.company)
        self.assertNotEqual(bound_branch_bill.env.company, bound_branch_bill.company_id)
        with self.assertRaises(PostingRefused):
            bound_branch_bill.action_post()
        self.assertRefused(
            self.api('POST', f'{INVOICES}/{branch_bill.id}/post', json={}),
            422, 'period_locked', 'invoice_date',
        )

        # Inverse: parent refuse, branch first_open_period; still acting from PARENT session.
        self.set_mode('refuse', self.company)
        self.set_mode('first_open_period', branch)
        parent_refused = make_bill(self.company, parent_journal)
        with self.assertRaises(PostingRefused):
            parent_refused.action_post()
        self.assertNotEqual(bound_branch_bill.env.company, bound_branch_bill.company_id)
        posted = self.api('POST', f'{INVOICES}/{branch_bill.id}/post', json={})
        self.assertEqual(posted.status_code, 200, posted.text)
        branch_bill.invalidate_recordset()
        self.assertEqual((branch_bill.state, branch_bill.invoice_date.isoformat()), ('posted', LOCKED_DAY))
        self.assertGreater(branch_bill.date.isoformat(), LOCK)
