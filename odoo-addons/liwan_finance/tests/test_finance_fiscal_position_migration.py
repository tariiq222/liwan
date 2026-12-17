# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The 19.0.1.19.0 migration fills the nullable T1 keys of retained invoice replay bodies."""
import importlib.util
import json
from pathlib import Path

from odoo.tests import tagged

from .write_common import INVOICES, LiwanFinanceWriteCase

MIGRATION = Path(__file__).parents[1] / 'migrations' / '19.0.1.19.0' / 'post-invoice-replay-fields.py'
PREVIOUS_VERSION = '19.0.1.16.0'
ENTRIES = '/api/v1/finance/entries'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceFiscalPositionMigration(LiwanFinanceWriteCase):

    def send(self, path, body, key):
        return self.url_open(
            path, json=body, method='POST',
            headers={'Content-Type': 'application/json', 'Idempotency-Key': key},
        )

    def migrate(self, version=PREVIOUS_VERSION):
        spec = importlib.util.spec_from_file_location('post_invoice_replay_fields', MIGRATION)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        migration.migrate(self.env.cr, version)
        self.env.invalidate_all()

    def stored(self, key):
        return self.env['liwan.finance.idempotency'].search([('key', '=', key)])

    def replay_row(self, key, path, body):
        return self.env['liwan.finance.idempotency'].create({
            'company_id': self.company.id, 'key': key, 'method': 'POST', 'path': path,
            'user_id': self.env.user.id, 'request_hash': '0' * 64, 'status': 201, 'body': body,
        })

    def strip_new_keys(self, claim):
        body = json.loads(claim.body)
        body.pop('fiscal_position')
        for line in body['lines']:
            line.pop('purchase_nature')
        claim.write({'body': json.dumps(body)})
        return body

    def test_fills_missing_keys_on_invoice_and_credit_note_replays_and_preserves_the_rest(self):
        key = 'replay-migration-invoice'
        payload = self.invoice_body()
        first = self.send(INVOICES, payload, key)
        self.assertEqual(first.status_code, 201, first.text)
        claim = self.stored(key)
        self.assertEqual(len(claim), 1)
        stored_body = json.loads(claim.body)
        self.assertIn('fiscal_position', stored_body)
        self.assertIn('purchase_nature', stored_body['lines'][0])
        stripped = self.strip_new_keys(claim)
        snapshot = (
            claim.id, claim.company_id.id, claim.key, claim.method, claim.path, claim.user_id.id,
            claim.request_hash, claim.status, claim.create_date,
        )
        before = self.env['account.move'].search_count([('company_id', '=', self.company.id)])

        self.migrate()
        claim.invalidate_recordset()
        migrated = json.loads(claim.body)
        self.assertIsNone(migrated['fiscal_position'])
        self.assertEqual(
            {name: value for name, value in migrated.items() if name not in ('fiscal_position', 'lines')},
            {name: value for name, value in stripped.items() if name != 'lines'},
        )
        self.assertEqual([line['purchase_nature'] for line in migrated['lines']], [None] * len(stripped['lines']))
        self.assertEqual(
            [{name: value for name, value in line.items() if name != 'purchase_nature'} for line in migrated['lines']],
            stripped['lines'],
        )
        self.assertEqual(
            (claim.id, claim.company_id.id, claim.key, claim.method, claim.path, claim.user_id.id,
             claim.request_hash, claim.status, claim.create_date),
            snapshot,
        )

        # Repeating the upgrade changes nothing: the keys are already present.
        self.migrate()
        claim.invalidate_recordset()
        self.assertEqual(json.loads(claim.body), migrated)

        # A replay with the same key answers the upgraded body and creates no second invoice.
        replay = self.send(INVOICES, payload, key)
        self.assertEqual(replay.status_code, 201, replay.text)
        self.assertEqual(replay.json(), migrated)
        self.assertEqual(self.env['account.move'].search_count([('company_id', '=', self.company.id)]), before)
        self.assertEqual(len(self.stored(key)), 1)

        # Credit-note replays carry the same invoice detail and receive the same nullable keys.
        source = self.posted_invoice(self.invoice_body())
        note_key = 'replay-migration-credit-note'
        note_path = f'{INVOICES}/{source["id"]}/credit-note'
        note_first = self.send(note_path, {}, note_key)
        self.assertEqual(note_first.status_code, 201, note_first.text)
        note_claim = self.stored(note_key)
        note_stripped = self.strip_new_keys(note_claim)
        note_snapshot = (note_claim.id, note_claim.request_hash, note_claim.status)
        self.migrate()
        note_claim.invalidate_recordset()
        note_migrated = json.loads(note_claim.body)
        self.assertIsNone(note_migrated['fiscal_position'])
        self.assertEqual(
            {name: value for name, value in note_migrated.items() if name not in ('fiscal_position', 'lines')},
            {name: value for name, value in note_stripped.items() if name != 'lines'},
        )
        self.assertEqual(
            [{name: value for name, value in line.items() if name != 'purchase_nature'} for line in note_migrated['lines']],
            note_stripped['lines'],
        )
        self.assertEqual((note_claim.id, note_claim.request_hash, note_claim.status), note_snapshot)
        note_replay = self.send(note_path, {}, note_key)
        self.assertEqual((note_replay.status_code, note_replay.json()), (201, note_migrated))
        self.assertEqual(self.env['account.move'].search_count([('company_id', '=', self.company.id)]), before + 2)

    def test_malformed_matching_bodies_fail_the_upgrade_and_other_rows_are_ignored(self):
        # A different route keeps its own body shape and is never decoded or touched.
        other = self.replay_row('migration-other-route', ENTRIES, 'not-json')
        valid = self.replay_row('migration-valid', INVOICES, json.dumps({
            'id': 1, 'lines': [{'id': 2, 'name': 'Line'}, {'id': 3, 'name': 'Other'}],
        }))
        self.migrate()
        other.invalidate_recordset()
        valid.invalidate_recordset()
        self.assertEqual(other.body, 'not-json')
        self.assertEqual(json.loads(valid.body), {
            'id': 1, 'fiscal_position': None,
            'lines': [{'id': 2, 'name': 'Line', 'purchase_nature': None},
                      {'id': 3, 'name': 'Other', 'purchase_nature': None}],
        })

        # A fresh install (no pre-upgrade version) is a no-op, even with malformed rows present.
        broken = self.replay_row('migration-broken', INVOICES, '{bad json')
        self.migrate(version=None)
        broken.invalidate_recordset()
        self.assertEqual(broken.body, '{bad json')

        # Each malformed matching body fails with its row key and leaves the body untouched.
        with self.assertRaises(ValueError) as caught:
            with self.env.cr.savepoint():
                self.migrate()
        self.assertIn('migration-broken', str(caught.exception))
        broken.invalidate_recordset()
        self.assertEqual(broken.body, '{bad json')
        broken.unlink()

        for key, path, body in (
            ('migration-not-detail', INVOICES, json.dumps({'id': 1})),
            ('migration-bad-line', f'{INVOICES}/1/credit-note', json.dumps({'lines': ['x']})),
        ):
            with self.subTest(key=key):
                malformed = self.replay_row(key, path, body)
                with self.assertRaises(TypeError) as caught:
                    with self.env.cr.savepoint():
                        self.migrate()
                self.assertIn(key, str(caught.exception))
                malformed.invalidate_recordset()
                self.assertEqual(json.loads(malformed.body), json.loads(body))
                malformed.unlink()

        # Debit-note rows are invoice replay rows too.
        debit = self.replay_row('migration-debit-note', f'{INVOICES}/1/debit-note', json.dumps({'lines': [{'id': 2}]}))
        self.migrate()
        debit.invalidate_recordset()
        self.assertEqual(json.loads(debit.body), {
            'fiscal_position': None, 'lines': [{'id': 2, 'purchase_nature': None}],
        })
