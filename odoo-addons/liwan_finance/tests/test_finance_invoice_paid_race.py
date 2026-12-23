# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The once-only claim of ``finance.invoice.paid`` between two real database transactions, not one TestCursor."""
import base64
import ipaddress
import os
from contextlib import contextmanager
from unittest.mock import patch
from uuid import uuid4

from psycopg2.errors import SerializationFailure

from odoo import SUPERUSER_ID, Command, api
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from odoo.addons.liwan_core.models import secret_box
from odoo.addons.liwan_finance.models.invoice_paid_event import EVENT_TYPE

PUBLIC_ADDRESS = '93.184.216.34'
COUNTER = 'SELECT last_sequence FROM liwan_integration_event_counter WHERE company_id = %s'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceInvoicePaidRace(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        key = base64.urlsafe_b64encode(os.urandom(32)).decode()
        key_patch = patch.dict(os.environ, {secret_box.KEYS_ENV: f'k1:{key}', secret_box.KEY_ID_ENV: 'k1'})
        key_patch.start()
        cls.addClassCleanup(key_patch.stop)

    def setUp(self):
        super().setUp()
        # The features are opened here and not in the tenant profile: a committed policy would outlive the test.
        self.patch(type(self.env['liwan.entitlement.service']), '_liwan_feature_included', lambda model, key: True)
        self.patch(
            type(self.env['liwan.integration.webhook']), '_liwan_resolve',
            lambda model, host, port: [ipaddress.ip_address(PUBLIC_ADDRESS)],
        )

    def _env(self, cursor):
        return api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': self.env.ref('base.main_company').ids})

    @contextmanager
    def unannounced_invoice(self):
        """Commit a paid, unannounced customer invoice (zero total, so it needs no payment) and a subscribed endpoint,
        yield the invoice id, and remove everything that was committed."""
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'committed fixtures require a scratch database')
        tag = uuid4().hex[:8]
        with self.registry.cursor() as cursor:
            env = self._env(cursor)
            cursor.execute(COUNTER, [env.company.id])
            counter = cursor.fetchone()
            last_trigger = env['ir.cron.trigger'].search([], order='id desc', limit=1).id
            accounts = env['account.account'].create([
                {'code': f'RACE{tag}{i}', 'name': f'Paid race {tag} {kind}', 'account_type': kind,
                 'reconcile': kind == 'asset_receivable', 'company_ids': [Command.set(env.company.ids)]}
                for i, kind in enumerate(('income', 'asset_receivable'))
            ])
            journal = env['account.journal'].create({
                'company_id': env.company.id, 'name': f'Paid race {tag}', 'code': 'R' + tag[:4], 'type': 'sale',
                'default_account_id': accounts[0].id,
            })
            # A company registered for VAT sends ZATCA e-invoices, which a journal that is not onboarded refuses.
            zatca = env.ref('l10n_sa_edi.edi_sa_zatca', raise_if_not_found=False)
            if zatca:
                journal.edi_format_ids = [Command.unlink(zatca.id)]
            partner = env['res.partner'].create({'name': f'Paid race {tag}', 'property_account_receivable_id': accounts[1].id})
            move = env['account.move'].create({
                'move_type': 'out_invoice', 'partner_id': partner.id, 'journal_id': journal.id,
                'invoice_date': '2026-10-18', 'invoice_date_due': '2026-10-18',
                'invoice_line_ids': [Command.create(
                    {'name': 'Free of charge', 'account_id': accounts[0].id, 'price_unit': 0, 'tax_ids': []},
                )],
            })
            move.action_post()
            # Posting announced it while nobody listened: take the claim back, then subscribe.
            move.write({'liwan_paid_announced_at': False})
            endpoint, _secret = env['liwan.integration.endpoint']._liwan_create_endpoint({
                'name': f'Paid race {tag}', 'url': 'https://hooks.example.com/in', 'event_types': [EVENT_TYPE],
            })
            cursor.commit()
        try:
            yield move.id
        finally:
            with self.registry.cursor() as cursor:
                env = self._env(cursor)
                self.stored_events(env).unlink()
                env['liwan.integration.endpoint'].browse(endpoint.id).unlink()
                env['ir.cron.trigger'].search([('id', '>', last_trigger)]).unlink()
                if counter:
                    cursor.execute(
                        'UPDATE liwan_integration_event_counter SET last_sequence = %s WHERE company_id = %s',
                        [counter[0], env.company.id],
                    )
                else:
                    cursor.execute('DELETE FROM liwan_integration_event_counter WHERE company_id = %s', [env.company.id])
                entry = env['account.move'].browse(move.id)
                entry.button_draft()
                entry.with_context(force_delete=True).unlink()
                env['res.partner'].browse(partner.id).unlink()
                sales = env['account.journal'].browse(journal.id)
                checks = sales.check_sequence_id  # every journal creates one and does not remove it
                sales.unlink()
                checks.unlink()
                env['account.account'].browse(accounts.ids).unlink()
                cursor.commit()

    def stored_events(self, env):
        return env['liwan.integration.event'].search([('company_id', '=', env.company.id), ('event_type', '=', EVENT_TYPE)])

    def assertOneEvent(self):  # noqa: N802
        with self.registry.cursor() as fresh:
            env = self._env(fresh)
            self.assertEqual(len(self.stored_events(env)), 1)

    def test_a_loser_with_an_older_snapshot_fails_to_serialize_and_its_retry_emits_nothing(self):
        with self.unannounced_invoice() as move_id:
            with self.registry.cursor() as first, self.registry.cursor() as second:
                winner = self._env(first)['account.move'].browse(move_id)
                loser = self._env(second)['account.move'].browse(move_id)
                self.assertFalse(loser.liwan_paid_announced_at)  # opens the loser's snapshot
                winner._liwan_announce_paid()
                first.commit()
                with mute_logger('odoo.sql_db'), self.assertRaises(SerializationFailure):
                    loser._liwan_announce_paid()
                second.rollback()
            self.assertOneEvent()
            with self.registry.cursor() as retry:
                self._env(retry)['account.move'].browse(move_id)._liwan_announce_paid()
                retry.commit()
            self.assertOneEvent()

    def test_the_other_transaction_emits_once_when_the_first_claim_is_rolled_back(self):
        with self.unannounced_invoice() as move_id:
            with self.registry.cursor() as first, self.registry.cursor() as second:
                abandoned = self._env(first)['account.move'].browse(move_id)
                other = self._env(second)['account.move'].browse(move_id)
                self.assertFalse(other.liwan_paid_announced_at)  # opens the other snapshot
                abandoned._liwan_announce_paid()
                first.rollback()
                other._liwan_announce_paid()
                second.commit()
            self.assertOneEvent()
