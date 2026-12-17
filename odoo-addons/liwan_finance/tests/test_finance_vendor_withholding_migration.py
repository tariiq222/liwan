# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The 19.0.1.23.0 migration carries retained payment replies to the withholding shape and provisions numbering."""
import importlib.util
import json
from pathlib import Path

from odoo.tests import tagged

from .test_finance_vendor_withholding import VendorWithholdingCase
from .write_common import INVOICES, PAYMENTS

MIGRATION = Path(__file__).parents[1] / 'migrations' / '19.0.1.23.0' / 'end-vendor-withholding.py'
PREVIOUS_VERSION = '19.0.1.22.0'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceVendorWithholdingMigration(VendorWithholdingCase):

    def migrate(self, version=PREVIOUS_VERSION):
        spec = importlib.util.spec_from_file_location('end_vendor_withholding', MIGRATION)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        migration.migrate(self.env.cr, version)
        self.env.invalidate_all()

    def row(self, key, path, body, status=201):
        return self.env['liwan.finance.idempotency'].create({
            'company_id': self.company.id, 'key': key, 'method': 'POST', 'path': path,
            'user_id': self.env.user.id, 'request_hash': '0' * 64, 'status': status, 'body': json.dumps(body),
        })

    def old_payment(self, payment):
        """A payment reply as stored before the upgrade: the new keys removed."""
        body = self.api('GET', f'{PAYMENTS}/{payment.id}').json()
        body.pop('withholding_lines')
        body.pop('net_amount')
        return body

    def test_old_payment_replies_gain_the_new_keys_and_the_rest_is_kept(self):
        plain = self.env['account.payment'].browse(self.api('POST', f'{PAYMENTS}/standalone', json={
            'payment_type': 'outbound', 'partner_id': self.resident_foreign.id, 'amount': 75,
            'payment_date': '2026-10-10', 'journal_id': self.bank.id,
        }).json()['id'])
        old = self.old_payment(plain)
        single = self.row('wht-mig-single', f'{PAYMENTS}/standalone', old)
        transfer = self.row('wht-mig-transfer', f'{PAYMENTS}/transfer', {'outbound': old, 'inbound': {**old, 'id': plain.id}})
        refused = self.row('wht-mig-refused', PAYMENTS, {'code': 'invalid'}, status=422)
        cheque = self.row('wht-mig-cheque', '/api/v1/finance/cheques', {**old, 'is_cheque': True, 'cheque_status': 'issued'})
        self.migrate()
        self.assertEqual(json.loads(single.body), {**old, 'withholding_lines': [], 'net_amount': 75})
        self.assertEqual(json.loads(cheque.body), {**old, 'is_cheque': True, 'cheque_status': 'issued',
                                                   'withholding_lines': [], 'net_amount': 75})
        legs = json.loads(transfer.body)
        self.assertEqual((legs['outbound']['net_amount'], legs['inbound']['withholding_lines']), (75, []))
        self.assertEqual(json.loads(refused.body), {'code': 'invalid'})
        migrated = single.body
        self.migrate()
        self.assertEqual(single.body, migrated)

    def test_a_reply_for_a_payment_that_now_withholds_fails_the_upgrade(self):
        bill = self.bill(self.service_line(self.rent_d))
        payment = self.env['account.payment'].browse(
            self.api('POST', PAYMENTS, json=self.pay_body([bill], payment_date='2026-10-10')).json()['id'],
        )
        self.row('wht-mig-ambiguous', PAYMENTS, self.old_payment(payment))
        with self.assertRaisesRegex(ValueError, 'withholding lines'):
            self.migrate()

    def test_an_undecodable_matching_body_fails_the_upgrade(self):
        self.env['liwan.finance.idempotency'].create({
            'company_id': self.company.id, 'key': 'wht-mig-broken', 'method': 'POST', 'path': PAYMENTS,
            'user_id': self.env.user.id, 'request_hash': '0' * 64, 'status': 201, 'body': '{not json',
        })
        with self.assertRaisesRegex(ValueError, 'cannot be decoded'):
            self.migrate()

    def test_the_upgrade_numbers_unnumbered_deducted_taxes_and_skips_a_fresh_install(self):
        self.managerial_d.withholding_sequence_id = False
        self.migrate(version=False)
        self.assertFalse(self.managerial_d.withholding_sequence_id)
        self.migrate()
        self.assertTrue(self.managerial_d.withholding_sequence_id)
        self.assertNotEqual(self.managerial_d.withholding_sequence_id, self.rent_d.withholding_sequence_id)

    def test_old_invoice_replies_gain_the_withholding_kind_of_each_tax_and_other_paths_are_left(self):
        bill = self.bill(self.service_line(self.rent_d))
        old = json.loads(json.dumps(bill))
        for line in old['lines']:
            for tax in line['taxes']:
                tax.pop('withholding')
        created = self.row('wht-mig-invoice', INVOICES, old)
        credit = self.row('wht-mig-credit', f"{INVOICES}/{bill['id']}/credit-note", old)
        debit = self.row('wht-mig-debit', f"{INVOICES}/{bill['id']}/debit-note", old)
        other = self.row('wht-mig-retry', f"{INVOICES}/{bill['id']}/zatca/retry", old)
        self.migrate()
        for row in (created, credit, debit):
            self.assertEqual(json.loads(row.body), {**old, 'lines': bill['lines']})
        self.assertEqual(json.loads(other.body), old)
        migrated = created.body
        self.migrate()
        self.assertEqual(created.body, migrated)

    def test_an_invoice_reply_naming_a_tax_that_is_gone_fails_the_upgrade(self):
        self.row('wht-mig-gone', INVOICES, {'id': 1, 'lines': [{'taxes': [{'id': 0, 'name': 'Gone'}]}]})
        with self.assertRaisesRegex(ValueError, 'no longer exists'):
            self.migrate()
