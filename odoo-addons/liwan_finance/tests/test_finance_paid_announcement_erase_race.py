# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A paid invoice's announcement against the privacy erase of its customer, in two real database transactions."""
from contextlib import contextmanager
from uuid import uuid4

from psycopg2.errors import SerializationFailure

from odoo import SUPERUSER_ID, Command, api
from odoo.exceptions import ConcurrencyError
from odoo.models import Model
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_customers.models.privacy_hooks import is_erased

ANNOUNCEMENT = 'liwan.finance.paid.announcement'
SERVICE = 'liwan.customers.privacy.service'


@tagged('post_install', '-at_install', 'liwan')
class TestFinancePaidAnnouncementEraseRace(TransactionCase):
    """``retrying`` replays both a serialization failure and a ``ConcurrencyError``; each test replays by hand.

    The payment side is the announcement of a posted zero-total invoice: like the allocation of an existing payment it
    inserts nothing else that refers to the customer."""

    def _env(self, cursor):
        return api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': self.env.ref('base.main_company').ids})

    @contextmanager
    def unannounced_invoice(self, *, claimed=False):
        """Commit a customer with a reference and its paid invoice without an announcement, its claim kept when
        ``claimed``; yield their ids and remove what was committed."""
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'committed fixtures require a scratch database')
        tag = uuid4().hex[:8]
        with self.registry.cursor() as cursor:
            env = self._env(cursor)
            accounts = env['account.account'].create([
                {'code': f'ERA{tag}{i}', 'name': f'Erase race {tag} {kind}', 'account_type': kind,
                 'reconcile': kind == 'asset_receivable', 'company_ids': [Command.set(env.company.ids)]}
                for i, kind in enumerate(('income', 'asset_receivable'))
            ])
            journal = env['account.journal'].create({
                'company_id': env.company.id, 'name': f'Erase race {tag}', 'code': 'E' + tag[:4], 'type': 'sale',
                'default_account_id': accounts[0].id,
            })
            # A company registered for VAT sends ZATCA e-invoices, which a journal that is not onboarded refuses.
            zatca = env.ref('l10n_sa_edi.edi_sa_zatca', raise_if_not_found=False)
            if zatca:
                journal.edi_format_ids = [Command.unlink(zatca.id)]
            customer = env['res.partner'].create({
                'name': f'Erase race {tag}', 'ref': f'REF-{tag}', 'liwan_party': True, 'company_id': env.company.id,
                'property_account_receivable_id': accounts[1].id,
            })
            move = env['account.move'].create({
                'move_type': 'out_invoice', 'partner_id': customer.id, 'journal_id': journal.id,
                'invoice_date': '2026-10-18', 'invoice_date_due': '2026-10-18',
                'invoice_line_ids': [Command.create(
                    {'name': 'Free of charge', 'account_id': accounts[0].id, 'price_unit': 0, 'tax_ids': []},
                )],
            })
            move.action_post()
            env[ANNOUNCEMENT].search([('move_id', '=', move.id)]).unlink()
            if not claimed:
                move.write({'liwan_paid_announced_at': False})
            ids = {'customer': customer.id, 'move': move.id, 'ref': customer.ref}
            cursor.commit()
        try:
            yield ids
        finally:
            with self.registry.cursor() as cursor:
                env = self._env(cursor)
                move, customer = env['account.move'].browse(ids['move']), env['res.partner'].browse(ids['customer'])
                move.button_draft()
                move.with_context(force_delete=True).unlink()
                for model in ('liwan.customers.privacy.request', 'liwan.customers.privacy.token'):
                    Model.unlink(env[model].search([('partner_id', '=', customer.id)]))
                customer.unlink()
                journal = env['account.journal'].browse(journal.id)
                checks = journal.check_sequence_id  # every journal creates one and does not remove it
                journal.unlink()
                checks.unlink()
                env['account.account'].browse(accounts.ids).unlink()
                cursor.commit()

    def announce(self, cursor, ids):
        self._env(cursor)['account.move'].browse(ids['move'])._liwan_announce_paid()

    def read_reference(self, cursor, ids):
        """Open the snapshot of a payment and read what it will announce."""
        move = self._env(cursor)['account.move'].browse(ids['move'])
        values = move._liwan_paid_announcement_values()
        self.assertEqual(values['customer_external_ref'], ids['ref'])
        return values

    def preview_token(self, cursor, ids):
        """Open the snapshot of an erase."""
        preview = self._env(cursor)[SERVICE]._liwan_erase_preview(ids['customer'])
        self.assertFalse(preview['incomplete'])
        return preview['token']

    def erase(self, cursor, ids, token=None):
        service = self._env(cursor)[SERVICE]
        name = service.env['res.partner'].browse(ids['customer']).name
        _logged, counts = service._liwan_erase(ids['customer'], token or self.preview_token(cursor, ids), name, 'Request')
        service.env.flush_all()
        return counts

    def assertNoReference(self, ids):  # noqa: N802
        """The customer is erased and no announcement kept its reference."""
        with self.registry.cursor() as cursor:
            env = self._env(cursor)
            self.assertTrue(is_erased(env['res.partner'].browse(ids['customer'])))
            self.assertFalse(env[ANNOUNCEMENT].search([('customer_external_ref', '=', ids['ref'])]))

    # --- the payment commits after the erase's snapshot, before its lock --------------------------------

    def test_an_erase_that_cannot_see_a_committed_announcement_is_replayed_and_deletes_it(self):
        with self.unannounced_invoice() as ids:
            with self.registry.cursor() as paying, self.registry.cursor() as erasing:
                token = self.preview_token(erasing, ids)
                self.announce(paying, ids)
                paying.commit()
                with self.assertRaises(ConcurrencyError):
                    self.erase(erasing, ids, token)
                erasing.rollback()
                self.assertEqual(self.erase(erasing, ids)['finance_paid_announcements'], 1)
                erasing.commit()
            self.assertNoReference(ids)

    # --- the erase commits after the payment read the reference -----------------------------------------

    def test_an_announcement_after_a_committed_erase_is_replayed_without_the_reference(self):
        with self.unannounced_invoice() as ids:
            with self.registry.cursor() as paying, self.registry.cursor() as erasing:
                self.read_reference(paying, ids)
                self.erase(erasing, ids)
                erasing.commit()
                with mute_logger('odoo.sql_db'), self.assertRaises(SerializationFailure):
                    self.announce(paying, ids)
                paying.rollback()
                self.announce(paying, ids)
                paying.commit()
            self.assertNoReference(ids)
            with self.registry.cursor() as cursor:
                stored = self._env(cursor)[ANNOUNCEMENT].search([('move_id', '=', ids['move'])])
                self.assertEqual((len(stored), stored.customer_external_ref), (1, False))

    def test_the_reference_to_the_customer_alone_stops_the_insert(self):
        """The erase also rewrites the invoice's display name, which stops the claim before the insert. The insert must not
        depend on it: alone, and also when the customer was edited between the payment's snapshot and the erase."""
        for edited in (False, True):
            with self.subTest(edited=edited), self.unannounced_invoice(claimed=True) as ids:
                with self.registry.cursor() as paying, self.registry.cursor() as erasing:
                    values = self.read_reference(paying, ids)
                    if edited:
                        with self.registry.cursor() as editing:
                            self._env(editing)['res.partner'].browse(ids['customer']).function = 'Edited meanwhile'
                            editing.commit()
                    self.erase(erasing, ids)
                    erasing.commit()
                    with mute_logger('odoo.sql_db'), self.assertRaises(SerializationFailure) as caught:
                        self._env(paying)[ANNOUNCEMENT].create(values)
                    self.assertIn('res_partner', str(caught.exception))
                    paying.rollback()
                self.assertNoReference(ids)

    # --- both at once -----------------------------------------------------------------------------------

    def test_an_erase_that_meets_a_running_payment_is_refused_and_the_payment_commits(self):
        with self.unannounced_invoice() as ids:
            with self.registry.cursor() as paying, self.registry.cursor() as erasing:
                self.announce(paying, ids)
                paying.flush()
                with self.assertRaises(LiwanAccessRule) as caught:
                    self.erase(erasing, ids)
                self.assertEqual((caught.exception.status, caught.exception.code), (409, 'conflict'))
                erasing.rollback()
                paying.commit()
                self.assertEqual(self.erase(erasing, ids)['finance_paid_announcements'], 1)
                erasing.commit()
            self.assertNoReference(ids)
