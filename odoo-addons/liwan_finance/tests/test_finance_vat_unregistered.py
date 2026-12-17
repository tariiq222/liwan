# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A Saudi establishment that is not registered for VAT (the default) issues invoices and credit notes without tax.

Its sale journals do not carry the ZATCA format, which follows the registration, and a sales line of it carries only
the taxes it keeps: those of the invoice its credit note reverses. Nothing here unlinks the format by hand.
"""
import importlib.util
from pathlib import Path

from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from .common import SAUDI_VAT, LiwanFinanceCase
from .zatca_common import LiwanZatcaCase

LOGIN = 'finance_unregistered_manager'
PASSWORD = 'finance_unregistered_pass_123'
INVOICES = '/api/v1/finance/invoices'
MIGRATIONS = Path(__file__).parents[1] / 'migrations' / '19.0.1.11.0'
PREVIOUS_VERSION = '19.0.1.10.0'
LINE = {'name': 'Consulting', 'quantity': 1, 'price_unit': 1000}


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceVatUnregistered(LiwanFinanceCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.fresh = cls._fresh_company_manager('Unregistered Finance Co', LOGIN, PASSWORD)
        cls.zatca = cls.env.ref('l10n_sa_edi.edi_sa_zatca')
        cls.sale_vat = cls.env['account.tax'].search([
            ('company_id', '=', cls.fresh.id), ('type_tax_use', '=', 'sale'), ('amount', '=', 15),
        ], limit=1)
        cls.customer = cls.env['res.partner'].create({'name': 'Untaxed Customer', 'liwan_party': True})

    def setUp(self):
        super().setUp()
        self.authenticate(LOGIN, PASSWORD)

    def sale_journals(self, company):
        return self.env['account.journal'].search([('company_id', '=', company.id), ('type', '=', 'sale')])

    def body(self, **overrides):
        return {
            'move_type': 'out_invoice', 'partner_id': self.customer.id, 'invoice_date': '2026-10-18',
            'lines': [LINE], **overrides,
        }

    def call(self, method, path, json=None, status=200):
        result = self.api(method, path, json=json)
        self.assertEqual(result.status_code, status, result.text)
        return result.json()

    def orm_invoice(self, line, move_type='out_invoice'):
        return self.env['account.move'].with_company(self.fresh).create({
            'move_type': move_type, 'partner_id': self.customer.id, 'invoice_date': '2026-10-18',
            'invoice_line_ids': [Command.create({**LINE, **line})],
        })

    def migrate(self, script='post-zatca-format-follows-vat.py'):
        spec = importlib.util.spec_from_file_location(Path(script).stem.replace('-', '_'), MIGRATIONS / script)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        migration.migrate(self.env.cr, PREVIOUS_VERSION)
        self.env.invalidate_all()

    def register(self):
        self.fresh.write({'vat': SAUDI_VAT, 'liwan_vat_registered': True})
        self._unlink_zatca(self.fresh)

    def taxed_draft(self):
        """A draft invoice of 1000 with the 15% VAT, made while the establishment is registered."""
        return self.call('POST', INVOICES, self.body(lines=[{**LINE, 'tax_ids': [self.sale_vat.id]}]), 201)

    def credit_note_after_deregistration(self):
        """The draft credit note, taxed like its invoice, of an invoice posted before the establishment left."""
        self.register()
        invoice = self.taxed_draft()
        self.call('POST', f'{INVOICES}/{invoice["id"]}/post', {})
        self.fresh.write({'liwan_vat_registered': False})
        note = self.call('POST', f'{INVOICES}/{invoice["id"]}/credit-note', {}, 201)
        return self.env['account.move'].browse(note['id'])

    def test_a_fresh_company_posts_an_invoice_and_a_credit_note(self):
        self.assertFalse(self.fresh._liwan_vat_registered())
        self.assertTrue(self.sale_journals(self.fresh))
        self.assertNotIn(self.zatca, self.sale_journals(self.fresh).edi_format_ids)
        invoice = self.call('POST', INVOICES, self.body(), 201)
        posted = self.call('POST', f'{INVOICES}/{invoice["id"]}/post', {})
        self.assertEqual((posted['state'], posted['amount_total']), ('posted', 1000))
        note = self.call('POST', f'{INVOICES}/{invoice["id"]}/credit-note', {}, 201)
        credited = self.call('POST', f'{INVOICES}/{note["id"]}/post', {})
        self.assertEqual((credited['state'], credited['move_type'], credited['amount_total']), ('posted', 'out_refund', 1000))
        moves = self.env['account.move'].browse([invoice['id'], note['id']])
        self.assertFalse(moves.edi_document_ids)
        self.assertFalse(moves.invoice_line_ids.tax_ids)

    def test_a_typed_tax_is_refused_on_a_line_without_a_product(self):
        line = {**LINE, 'tax_ids': [self.sale_vat.id]}
        for move_type in ('out_invoice', 'out_refund'):
            with self.subTest(move_type=move_type):
                result = self.api('POST', INVOICES, json=self.body(move_type=move_type, lines=[line]))
                self.assertEqual(result.status_code, 422, result.text)
                self.assertEqual(result.json()['field'], 'lines[0].tax_ids')
        draft = self.call('POST', INVOICES, self.body(), 201)
        result = self.api('PATCH', f'{INVOICES}/{draft["id"]}', json={'lines': [line]})
        self.assertEqual(result.status_code, 422, result.text)
        self.assertEqual(result.json()['field'], 'lines[0].tax_ids')

    def test_the_model_refuses_a_written_tax_and_clears_a_computed_one(self):
        taxes = [Command.set(self.sale_vat.ids)]
        for move_type in ('out_invoice', 'out_refund', 'out_receipt'):
            with self.subTest(move_type=move_type), self.assertRaises(ValidationError):
                self.orm_invoice({'tax_ids': taxes}, move_type)
        draft = self.orm_invoice({})
        with self.assertRaises(ValidationError):
            draft.invoice_line_ids.tax_ids = taxes
        # Stock gives a line without a product the taxes of its account (account/models/account_move_line.py:967-972).
        income = draft.invoice_line_ids.account_id
        income.tax_ids = taxes
        self.assertFalse(self.orm_invoice({'account_id': income.id}).invoice_line_ids.tax_ids)
        # A purchase line is outside the rule.
        purchase_vat = self.env['account.tax'].search([
            ('company_id', '=', self.fresh.id), ('type_tax_use', '=', 'purchase'), ('amount', '=', 15),
        ], limit=1)
        bill = self.orm_invoice({'tax_ids': [Command.set(purchase_vat.ids)]}, 'in_invoice')
        self.assertEqual(bill.invoice_line_ids.tax_ids, purchase_vat)

    def test_a_deregistered_company_credits_a_taxed_invoice_with_its_tax(self):
        self.register()
        taxed = {**LINE, 'tax_ids': [self.sale_vat.id]}
        invoice = self.taxed_draft()
        self.assertEqual(self.call('POST', f'{INVOICES}/{invoice["id"]}/post', {})['amount_total'], 1150)
        self.fresh.write({'liwan_vat_registered': False})
        note = self.call('POST', f'{INVOICES}/{invoice["id"]}/credit-note', {}, 201)
        self.assertEqual((note['amount_tax'], note['amount_total']), (150, 1150))
        # The reversed invoice's tax stays editable on the credit note; another tax and a new document do not.
        partial = self.call('PATCH', f'{INVOICES}/{note["id"]}', {'lines': [{**taxed, 'price_unit': 400}]})
        self.assertEqual(partial['amount_total'], 460)
        other = self.sale_vat.copy({'name': 'Other VAT'})
        refused = self.api('PATCH', f'{INVOICES}/{note["id"]}', json={'lines': [{**taxed, 'tax_ids': [other.id]}]})
        self.assertEqual((refused.status_code, refused.json()['field']), (422, 'lines[0].tax_ids'), refused.text)
        self.assertEqual(self.api('POST', INVOICES, json=self.body(lines=[taxed])).status_code, 422)
        posted = self.call('POST', f'{INVOICES}/{note["id"]}/post', {})
        self.assertEqual((posted['state'], posted['amount_tax'], posted['amount_total']), ('posted', 60, 460))
        record = self.env['account.move'].browse(note['id'])
        self.assertEqual(record.invoice_line_ids.tax_ids, self.sale_vat)
        self.assertFalse(record.edi_document_ids)

    def test_a_draft_taxed_before_the_deregistration_does_not_post_with_its_tax(self):
        self.register()
        draft = self.taxed_draft()
        self.fresh.write({'liwan_vat_registered': False})
        refused = self.api('POST', f'{INVOICES}/{draft["id"]}/post', json={})
        self.assertEqual((refused.status_code, refused.json()['code']), (422, 'invalid'), refused.text)
        record = self.env['account.move'].browse(draft['id'])
        with self.assertRaises(ValidationError):
            record.action_post()
        self.assertEqual((record.state, record.invoice_line_ids.tax_ids), ('draft', self.sale_vat))
        self.call('PATCH', f'{INVOICES}/{draft["id"]}', {'lines': [LINE]})
        posted = self.call('POST', f'{INVOICES}/{draft["id"]}/post', {})
        self.assertEqual((posted['state'], posted['amount_tax'], posted['amount_total']), ('posted', 0, 1000))

    def test_the_reversal_of_a_credit_note_and_the_copy_of_a_taxed_invoice_carry_no_tax(self):
        note = self.credit_note_after_deregistration()
        invoice = note.reversed_entry_id
        note.action_post()
        self.assertEqual(note.invoice_line_ids.tax_ids, self.sale_vat)
        # Stock reverses a credit note into an invoice that points back at it: a new invoice, which credits nothing.
        with self.assertRaises(ValidationError):
            note._reverse_moves()
        with self.assertRaises(ValidationError):
            invoice.copy()
        untaxed = self.orm_invoice({})
        with self.assertRaises(AccessError):
            untaxed.reversed_entry_id = note
        # Reversals carry their immutable origin from creation, not a later draft edit.
        untaxed = untaxed.copy({'reversed_entry_id': note.id})
        self.assertEqual(untaxed.reversed_entry_id, note)
        self.assertFalse(untaxed._liwan_credited_invoice())
        with self.assertRaises(ValidationError):
            untaxed.invoice_line_ids.tax_ids = [Command.set(self.sale_vat.ids)]

    def test_a_computed_tax_of_a_credit_note_line_stays_when_the_reversed_invoice_carries_it(self):
        note = self.credit_note_after_deregistration()
        other = self.sale_vat.copy({'name': 'Other VAT'})
        income = note.invoice_line_ids.account_id
        # Stock gives a line without a product the taxes of its account (account/models/account_move_line.py:967-972).
        income.tax_ids = [Command.set((self.sale_vat + other).ids)]
        note.write({'invoice_line_ids': [Command.create({'name': 'Travel', 'quantity': 1, 'price_unit': 100, 'account_id': income.id})]})
        travel = note.invoice_line_ids.filtered(lambda line: line.name == 'Travel')
        self.assertEqual(travel.tax_ids, self.sale_vat)
        self.assertEqual(note.amount_total, 1265)

    def test_the_zatca_format_follows_the_registration_of_the_establishment(self):
        branch = self.env['res.company'].create({
            'name': 'Unregistered Branch', 'parent_id': self.fresh.id, 'country_id': self.fresh.country_id.id,
            'currency_id': self.fresh.currency_id.id,
        })
        journals = self.sale_journals(self.fresh) + self.sale_journals(branch)
        self.assertEqual(len(journals.company_id), 2)
        self.assertNotIn(self.zatca, journals.edi_format_ids)
        self.fresh.write({'vat': SAUDI_VAT, 'liwan_vat_registered': True})
        for journal in journals:
            self.assertIn(self.zatca, journal.edi_format_ids, journal.company_id.name)
        self.fresh.write({'liwan_vat_registered': False})
        self.assertNotIn(self.zatca, journals.edi_format_ids)

    def test_a_format_left_on_a_journal_does_not_check_an_unregistered_move(self):
        self.sale_journals(self.fresh).edi_format_ids = [Command.link(self.zatca.id)]
        invoice = self.call('POST', INVOICES, self.body(), 201)
        self.assertEqual(self.call('POST', f'{INVOICES}/{invoice["id"]}/post', {})['state'], 'posted')
        self.assertFalse(self.env['account.move'].browse(invoice['id']).edi_document_ids)

    def test_the_migration_takes_the_format_off_unregistered_journals_only(self):
        unregistered = self.sale_journals(self.fresh)
        unregistered.edi_format_ids = [Command.link(self.zatca.id)]
        registered = self.sale_journals(self.company)
        registered.edi_format_ids = [Command.link(self.zatca.id)]
        self.migrate()
        self.migrate()  # idempotent
        self.assertNotIn(self.zatca, unregistered.edi_format_ids)
        for journal in registered:
            self.assertIn(self.zatca, journal.edi_format_ids)

    def test_the_migration_stops_on_a_zakat_adjustment_that_is_not_above_zero(self):
        adjustment = self.env['liwan.finance.zakat.adjustment'].create({
            'company_id': self.fresh.id, 'date_to': '2026-12-31', 'kind': 'add', 'label': 'Reserve', 'amount': 5,
        })
        self.env.flush_all()
        self.migrate('pre-zakat-adjustment-amount.py')
        # A row of the version before the CHECK: the constraint is taken off for this transaction only.
        self.env.cr.execute('ALTER TABLE liwan_finance_zakat_adjustment DROP CONSTRAINT liwan_finance_zakat_adjustment_amount_positive')
        for amount in (0, -5):
            self.env.cr.execute('UPDATE liwan_finance_zakat_adjustment SET amount = %s WHERE id = %s', (amount, adjustment.id))
            with self.subTest(amount=amount), self.assertRaisesRegex(UserError, rf'\[{adjustment.id}\]'):
                self.migrate('pre-zakat-adjustment-amount.py')


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceDeregisteredZatca(LiwanZatcaCase):
    """An establishment that left the VAT registration after ZATCA accepted one of its invoices."""

    def test_the_credit_note_of_a_zatca_invoice_goes_through_zatca(self):
        self.onboarded_journal()
        invoice = self.sale_invoice()
        self.assertEqual(self.submit(invoice).json()['state'], 'accepted')
        self.company.write({'liwan_vat_registered': False})
        zatca_format = self.env.ref('l10n_sa_edi.edi_sa_zatca')
        self.assertIn(zatca_format, self.sale_journal.edi_format_ids)
        created = self.api('POST', f'{INVOICES}/{invoice["id"]}/credit-note', json={'date': self.today()})
        self.assertEqual(created.status_code, 201, created.text)
        note = created.json()
        self.assertEqual((note['amount_tax'], note['amount_total']), (150, 1150))
        record = self.env['account.move'].browse(note['id'])
        record.l10n_sa_reason = 'BR-KSA-17-reason-1'
        with self.zatca.patched():
            self.assertEqual(self.post_invoice(note['id'])['state'], 'posted')
        self.assertEqual(record.edi_document_ids.mapped(lambda document: (document.edi_format_id, document.state)), [(zatca_format, 'to_send')])
        submitted = self.submit(note)
        self.assertEqual((submitted.status_code, submitted.json()['state']), (200, 'accepted'), submitted.text)
        # A new document of the same establishment is no longer ZATCA's and carries no tax.
        plain = self.invoice_body(
            partner_id=self.b2b_buyer.id, invoice_date=self.today(), lines=[{'name': 'Consulting', 'quantity': 1, 'price_unit': 1000}],
        )
        posted = self.posted_invoice(plain)
        self.assertEqual((posted['state'], posted['amount_tax']), ('posted', 0))
        self.assertFalse(self.env['account.move'].browse(posted['id']).edi_document_ids)
