# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Vendor withholding at settlement (T2): the setting, the non-resident party, the bill selection and its preview."""
from odoo import Command
from odoo.tests import tagged

from .write_common import INVOICES, PARTNERS, LiwanFinanceWriteCase
from odoo.addons.liwan_finance.models.fiscal_position import resolve_template_record
from odoo.addons.liwan_finance.models.tenant_export import (
    PARTNER_FIELDS,
    SETTINGS_FIELDS,
)

SETTINGS = '/api/v1/finance/settings'
TAX_PREVIEW = f'{INVOICES}/tax-preview'
STATEMENTS = '/api/v1/finance/bank-statements'
STATEMENT_LINES = '/api/v1/finance/bank-statement-lines'


class VendorWithholdingCase(LiwanFinanceWriteCase):
    """A Saudi company with its stock withholding taxes, a non-resident and a resident foreign vendor."""

    @classmethod
    def _template(cls, key, activate=False):
        tax = resolve_template_record(cls.env, cls.company, key)
        if activate:
            # The stock chart ships the deducted taxes archived and unnumbered; a tax manager activates the ones in use
            # and gives each the sequence that numbers its payment withholding lines.
            tax.active = True
            tax.withholding_sequence_id = cls.env['ir.sequence'].create({
                'name': tax.name, 'prefix': 'WH/%s/' % tax.id, 'padding': 4, 'company_id': cls.company.id,
            })
        return tax

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.withholding_tax_base_account_id = cls.env['account.account'].create({
            'name': 'Withholding base', 'code': '999911', 'account_type': 'asset_current',
            'company_ids': [Command.link(cls.company.id)],
        })
        cls.rent_d = cls._template('sa_withholding_tax_5_rental_d', activate=True)
        cls.royalty_d = cls._template('sa_withholding_tax_15_royalties_d', activate=True)
        cls.managerial_d = cls._template('sa_withholding_tax_20_managerial_d')
        cls.rent_g = cls._template('sa_withholding_tax_5_rental')
        cls.rcp = cls._template('sa_rcp_tax_15')
        cls.import_goods = cls._template('sa_import_tax_paid_15_paid_to_customs')
        gb = cls.env.ref('base.uk')
        cls.overseas = cls.env['res.partner'].create({
            'name': 'Overseas Consulting LLC', 'country_id': gb.id, 'supplier_rank': 1, 'is_company': True,
            'liwan_party': True, 'liwan_non_resident': True,
        })
        cls.overseas_contact = cls.env['res.partner'].create({
            'name': 'Overseas accountant', 'parent_id': cls.overseas.id, 'liwan_party': True,
        })
        cls.resident_foreign = cls.env['res.partner'].create({
            'name': 'London Branch Office', 'country_id': gb.id, 'supplier_rank': 1, 'is_company': True,
            'liwan_party': True,
        })

    def set_mode(self, value):
        settings = self.api('GET', SETTINGS).json()
        response = self.api('PATCH', SETTINGS, json={'revision': settings['revision'], 'vendor_withholding': value})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def payment_mode(self, value):
        settings = self.api('GET', SETTINGS).json()
        response = self.api('PATCH', SETTINGS, json={'revision': settings['revision'], 'payment_posting_mode': value})
        self.assertEqual(response.status_code, 200, response.text)

    def service_line(self, *withholding, price=1000, name='Office rent'):
        return {'name': name, 'quantity': 1, 'price_unit': price, 'purchase_nature': 'service',
                'tax_ids': [self.rcp.id, *(tax.id for tax in withholding)]}

    def goods_line(self, price=500):
        return {'name': 'Imported printer', 'quantity': 1, 'price_unit': price, 'purchase_nature': 'goods',
                'tax_ids': [self.import_goods.id]}

    def bill(self, *lines, partner=None, day='2026-10-05', **overrides):
        return self.posted_invoice({
            'move_type': 'in_invoice', 'partner_id': (partner or self.overseas).id, 'invoice_date': day,
            'lines': list(lines), **overrides,
        })

    def payable(self, bill):
        return self.env['account.move'].browse(bill['id']).line_ids.filtered(
            lambda line: line.account_id.account_type == 'liability_payable',
        )

    def statement_line(self, amount=-1000, ref='Overseas rent', partner=None):
        result = self.api('POST', STATEMENTS, json={
            'journal_id': self.bank.id, 'date': '2026-10-10',
            'lines': [{'date': '2026-10-10', 'payment_ref': ref, 'amount': amount, 'partner_id': (partner or self.overseas).id}],
        })
        self.assertEqual(result.status_code, 201, result.text)
        return self.env['account.bank.statement'].browse(result.json()['id'])

    def reconcile(self, statement, items):
        return self.api('POST', f'{STATEMENT_LINES}/{statement.line_ids.id}/reconcile', json={'move_line_ids': items.ids})


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceVendorWithholding(VendorWithholdingCase):

    def test_the_setting_defaults_to_suggest_and_takes_every_mode(self):
        settings = self.api('GET', SETTINGS).json()
        self.assertEqual(settings['vendor_withholding'], 'suggest')
        for value in ('enforce', 'off', 'suggest'):
            with self.subTest(value=value):
                self.assertEqual(self.set_mode(value)['vendor_withholding'], value)
        event = self.env['liwan.finance.audit.event'].search(
            [('action', '=', 'finance_settings_changed'), ('company_id', '=', self.company.id)], order='id desc', limit=1,
        )
        self.assertEqual(event.outcome, 'vendor_withholding: off>suggest')

    def test_a_patch_without_change_keeps_the_revision_and_bad_values_are_refused(self):
        settings = self.api('GET', SETTINGS).json()
        same = self.api('PATCH', SETTINGS, json={'revision': settings['revision'], 'vendor_withholding': 'suggest'})
        self.assertEqual(same.json()['revision'], settings['revision'])
        for value in ('always', None, '', 1):
            with self.subTest(value=value):
                result = self.api('PATCH', SETTINGS, json={'revision': settings['revision'], 'vendor_withholding': value})
                self.assertRefused(result, 422, 'invalid', 'vendor_withholding')
        stale = self.api('PATCH', SETTINGS, json={'revision': settings['revision'] + 5, 'vendor_withholding': 'enforce'})
        self.assertRefused(stale, 409, 'conflict')

    def test_a_user_without_setup_manage_cannot_change_the_setting(self):
        user = self.user_with('wht_setup_reader', ['finance.setup.read'])
        self.authenticate(user.login, 'finance_write_pass_123')
        settings = self.api('GET', SETTINGS).json()
        result = self.api('PATCH', SETTINGS, json={'revision': settings['revision'], 'vendor_withholding': 'enforce'})
        self.assertEqual(result.status_code, 403, result.text)

    def test_a_new_branch_copies_its_parent_mode_once(self):
        self.set_mode('enforce')
        branch = self.env['res.company'].create({'name': 'Withholding branch', 'parent_id': self.company.id})
        settings = self.env['liwan.finance.settings']
        self.assertEqual(settings._liwan_choice('vendor_withholding', branch), 'enforce')
        self.set_mode('off')
        self.assertEqual(settings._liwan_choice('vendor_withholding', branch), 'enforce')

    def test_the_tenant_export_and_assistant_read_the_setting(self):
        self.assertIn('vendor_withholding', SETTINGS_FIELDS)
        self.assertIn('liwan_non_resident', PARTNER_FIELDS)

    def test_a_partner_is_declared_non_resident_through_the_partner_routes(self):
        created = self.api('POST', PARTNERS, json={'name': 'Cairo Design Studio', 'vendor': True, 'non_resident': True})
        self.assertEqual(created.status_code, 201, created.text)
        self.assertIs(created.json()['non_resident'], True)
        partner = self.env['res.partner'].browse(created.json()['id'])
        self.assertTrue(partner.liwan_non_resident)
        patched = self.api('PATCH', f"{PARTNERS}/{partner.id}", json={'non_resident': False})
        self.assertIs(patched.json()['non_resident'], False)
        event = self.env['liwan.finance.audit.event'].search([('action', '=', 'partner_changed'), ('res_id', '=', partner.id)])
        self.assertIn('non_resident', event.fields_written)
        self.assertRefused(self.api('PATCH', f"{PARTNERS}/{partner.id}", json={'non_resident': 'yes'}), 422, 'invalid', 'non_resident')
        self.assertIs(self.api('GET', f"{PARTNERS}/{self.overseas.id}").json()['non_resident'], True)
        self.assertNotIn('non_resident', self.api('GET', PARTNERS).json()['items'][0])

    def test_a_contact_reads_and_cannot_change_its_party_declaration(self):
        self.assertIs(self.api('GET', f"{PARTNERS}/{self.overseas_contact.id}").json()['non_resident'], True)
        result = self.api('PATCH', f"{PARTNERS}/{self.overseas_contact.id}", json={'non_resident': False})
        self.assertRefused(result, 422, 'invalid', 'non_resident')
        self.assertTrue(self.overseas.liwan_non_resident)

    def test_declaring_needs_partners_manage(self):
        user = self.user_with('wht_partner_reader', ['finance.partners.read'])
        self.authenticate(user.login, 'finance_write_pass_123')
        self.assertEqual(self.api('PATCH', f"{PARTNERS}/{self.overseas.id}", json={'non_resident': False}).status_code, 403)
        self.assertTrue(self.overseas.liwan_non_resident)

    def test_the_invoice_preview_prompts_for_the_uncovered_service_lines(self):
        self.set_mode('enforce')
        body = {
            'move_type': 'in_invoice', 'partner_id': self.overseas.id, 'invoice_date': '2026-10-05',
            'lines': [self.service_line(self.rent_d), self.service_line(name='Advisory'), self.goods_line()],
        }
        result = self.api('POST', TAX_PREVIEW, json=body)
        self.assertEqual(result.status_code, 200, result.text)
        prompt = result.json()['withholding']
        self.assertEqual((prompt['mode'], prompt['applicable'], prompt['missing_line_indexes']), ('enforce', True, [1]))
        options = {option['tax']['id']: option for option in prompt['options']}
        self.assertEqual(
            (options[self.rent_d.id]['kind'], options[self.rent_d.id]['category'], options[self.rent_d.id]['rate']),
            ('D', 'rental', 5.0),
        )
        self.assertEqual((options[self.rent_g.id]['kind'], options[self.rent_g.id]['active']), ('G', True))
        self.assertIs(options[self.managerial_d.id]['active'], False)
        self.assertEqual(len(options), 16)

    def test_the_preview_stays_silent_when_off_or_for_a_resident_vendor(self):
        body = {
            'move_type': 'in_invoice', 'partner_id': self.resident_foreign.id, 'invoice_date': '2026-10-05',
            'lines': [self.service_line()],
        }
        prompt = self.api('POST', TAX_PREVIEW, json=body).json()['withholding']
        self.assertEqual(prompt, {'mode': 'suggest', 'applicable': False, 'options': [], 'missing_line_indexes': []})
        self.set_mode('off')
        prompt = self.api('POST', TAX_PREVIEW, json={**body, 'partner_id': self.overseas.id}).json()['withholding']
        self.assertEqual(prompt, {'mode': 'off', 'applicable': False, 'options': [], 'missing_line_indexes': []})

    def test_a_wrong_selection_is_refused_on_preview_draft_and_post_in_every_mode(self):
        self.set_mode('off')
        cases = (
            ('withholding_mixed', [self.service_line(self.rent_d, self.rent_g)]),
            ('withholding_duplicate', [self.service_line(self.rent_d, self.royalty_d)]),
            ('withholding_not_service', [{**self.goods_line(), 'tax_ids': [self.import_goods.id, self.rent_d.id]}]),
        )
        for reason, lines in cases:
            body = {'move_type': 'in_invoice', 'partner_id': self.overseas.id, 'invoice_date': '2026-10-05', 'lines': lines}
            with self.subTest(reason=reason):
                preview = self.api('POST', TAX_PREVIEW, json=body)
                self.assertRefused(preview, 422, 'invalid', 'lines[0].tax_ids')
                self.assertEqual(preview.json()['details']['reason'], reason)
                created = self.api('POST', INVOICES, json=body)
                self.assertRefused(created, 422, 'invalid')
                self.assertEqual(created.json()['details']['reason'], reason)

    def test_a_lookalike_tax_is_not_a_withholding_option(self):
        lookalike = self.rent_d.copy({'name': '5% WH R D copy', 'amount': -6})
        body = {
            'move_type': 'in_invoice', 'partner_id': self.overseas.id, 'invoice_date': '2026-10-05',
            'lines': [self.service_line(lookalike)],
        }
        result = self.api('POST', TAX_PREVIEW, json=body)
        self.assertRefused(result, 422, 'invalid')
        self.assertEqual(result.json()['details']['reason'], 'withholding_tax_invalid')

    def test_each_line_tax_names_its_withholding_kind_whatever_the_mode(self):
        self.set_mode('off')
        lines = [self.service_line(self.rent_d), self.service_line(self.rent_g, name='Hall'), self.goods_line()]
        expected = [
            {self.rcp.id: None, self.rent_d.id: 'D'}, {self.rcp.id: None, self.rent_g.id: 'G'}, {self.import_goods.id: None},
        ]
        body = {'move_type': 'in_invoice', 'partner_id': self.overseas.id, 'invoice_date': '2026-10-05', 'lines': lines}
        preview = self.api('POST', TAX_PREVIEW, json=body)
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()['withholding']['options'], [])
        kinds = [{tax['id']: tax['withholding'] for tax in line['taxes']} for line in preview.json()['lines']]
        self.assertEqual(kinds, expected)
        bill = self.bill(*lines)
        self.assertEqual([{tax['id']: tax['withholding'] for tax in line['taxes']} for line in bill['lines']], expected)
        self.assertEqual({key for line in bill['lines'] for tax in line['taxes'] for key in tax}, {'id', 'name', 'withholding'})

    def test_a_bill_without_withholding_is_still_created_and_posted_under_enforce(self):
        self.set_mode('enforce')
        bill = self.bill(self.service_line())
        self.assertEqual((bill['state'], bill['amount_residual']), ('posted', 1000.0))
