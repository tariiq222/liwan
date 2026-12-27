# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""One establishment is one taxpayer: no two of its sales documents carry the same number, so no two of its sales journals clash."""
import importlib.util
import re
from pathlib import Path
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged
from odoo.tools import mute_logger

from .common import MANAGER_LOGIN, MANAGER_PASSWORD
from .write_common import PASSWORD, LiwanFinanceWriteCase
from odoo.addons.account.models.account_journal import AccountJournal as StockJournal
from odoo.addons.liwan_finance.models.posting_gate import PostingRefused
from odoo.addons.liwan_finance.models.sale_codes import (
    CODE_SIZE,
    clashes,
    issued_code,
    next_free_code,
)

JOURNALS = '/api/v1/finance/journals'
BRANCH_LOGIN = 'north_finance_manager'
INDEX = 'account_journal_liwan_sale_code_uniq'
MIGRATION = Path(__file__).parents[1] / 'migrations' / '19.0.1.32.0' / 'pre-sale-journal-codes.py'
MIGRATIONS_GUIDE = Path(__file__).parents[3] / 'docs' / 'migrations.md'


class SaleJournalCodeCase(LiwanFinanceWriteCase):
    """The root company, which sells under ``INV``, with two sister branches."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.north, cls.south = cls._branch('Northern Branch'), cls._branch('Southern Branch')
        cls.establishment = cls.company | cls.north | cls.south
        north_manager = new_test_user(
            cls.env, login=BRANCH_LOGIN, password=PASSWORD, name='North finance manager', groups='liwan_core.group_employee',
            company_id=cls.north.id, company_ids=[Command.set(cls.north.ids)],
        )
        cls.env['liwan.access.service']._liwan_replace_assignments(north_manager, [{
            'role_id': cls.env.ref('liwan_finance.role_finance_manager').id, 'company_id': cls.north.id,
        }])

    @classmethod
    def _branch(cls, name, parent=None):
        branch = cls.env['res.company'].create({'name': name, 'parent_id': (parent or cls.company).id})
        # Stock queues the chart load of a branch until the next flush (account/models/company.py), and that load links the
        # ZATCA format again: run it now, whichever addons are installed.
        cls.env.cr.flush()
        cls._unlink_zatca(branch)
        return branch

    def _codes(self):
        self.env.invalidate_all()
        return [self._journal(company, 'sale').code for company in self.establishment]

    def _document(self, company, **values):
        """A posted sales document on the sales journal of ``company``."""
        move = self.env['account.move'].with_company(company).create({
            'move_type': 'out_invoice', 'partner_id': self.partner.id, 'invoice_date': '2026-10-18',
            'journal_id': self._journal(company, 'sale').id,
            'invoice_line_ids': [Command.create({'name': 'Service', 'quantity': 1, 'price_unit': 100, 'tax_ids': []})],
            **values,
        })
        move.action_post()
        return move

    def _force_code(self, journal, code):
        """Give ``journal`` a code behind the ORM, as a release that froze no code let anyone do after use."""
        self.env.flush_all()
        self.env.cr.execute('UPDATE account_journal SET code = %s WHERE id = %s', [code, journal.id])
        self.env.invalidate_all()

    def _new_journal(self, company, **values):
        """Another sales journal of ``company``, without the ZATCA format like the others of the fixture."""
        journal = self.env['account.journal'].create({'name': 'Next sales', 'type': 'sale', 'company_id': company.id, **values})
        self._unlink_zatca(company)
        return journal

    def _issued(self):
        """Every number the sales journals of the establishment have given, the archived ones included."""
        journals = self.env['account.journal'].with_context(active_test=False).search(
            [('type', '=', 'sale'), ('company_id', 'in', self.establishment.ids)],
        )
        return self.env['account.move'].search([('journal_id', 'in', journals.ids), ('name', 'not in', (False, '/'))]).mapped('name')

    def assertNeverIssued(self, *companies):  # noqa: N802
        """The next invoice and the next credit note of each of ``companies`` take numbers that no journal of the establishment has
        given."""
        for company in companies:
            for move_type in ('out_invoice', 'out_refund'):
                issued = self._issued()
                self.assertNotIn(self._document(company, move_type=move_type).name, issued)

    def assertTaken(self, result, *hidden):  # noqa: N802
        """``journal_code_taken`` with a free code, returned, and none of ``hidden`` in the answer."""
        self.assertRefused(result, 422, 'journal_code_taken', 'code')
        self.assertEqual(set(result.json()), {'code', 'message', 'field', 'details'})
        self.assertEqual(set(result.json()['details']), {'free_code'})
        for text in hidden:
            self.assertNotIn(text, result.text)
        return result.json()['details']['free_code']


@tagged('post_install', '-at_install', 'liwan')
class TestSaleJournalCodes(SaleJournalCodeCase):

    def test_the_documents_of_a_root_and_its_branches_never_share_a_number(self):
        self.assertEqual(self._codes(), ['INV', 'INV1', 'INV2'])
        names = []
        for company in self.establishment:
            invoice = self._document(company)
            credit = self._document(company, move_type='out_refund', reversed_entry_id=invoice.id)
            debit = self._document(company, debit_origin_id=invoice.id)
            names += [invoice.name, credit.name, debit.name]
        self.assertEqual(len(set(names)), 9, names)

    def test_only_the_sales_journal_of_a_branch_takes_a_code_of_its_own(self):
        for journal_type in ('purchase', 'general', 'bank', 'cash'):
            codes = {
                self.env['account.journal'].search(
                    [('company_id', '=', company.id), ('type', '=', journal_type)], order='sequence, id', limit=1,
                ).code for company in self.establishment
            }
            self.assertEqual(len(codes), 1, journal_type)

    def test_a_branch_of_a_branch_belongs_to_the_same_establishment(self):
        journal = self._journal(self._branch('Northern Kiosk', self.north), 'sale')
        self.assertEqual((journal.code, journal.liwan_establishment_id), ('INV3', self.company))

    def test_two_establishments_both_use_inv(self):
        journals = self._journal(self.company, 'sale') | self._journal(self.other_company, 'sale')
        self.assertEqual(journals.mapped('code'), ['INV', 'INV'])
        self.assertEqual(journals.liwan_establishment_id, self.company | self.other_company)

    def test_the_free_code_fits_the_field_and_avoids_the_notes_of_the_others(self):
        for code, sale_codes, company_codes, expected in (
            ('INV', {'INV'}, set(), 'INV1'),
            ('INV', {'INV', 'INV1'}, {'INV2'}, 'INV3'),
            ('INV1', {'INV1'}, set(), 'INV2'),
            ('SALES', {'SALES'}, set(), 'SALE1'),
            ('SALES', {'SALES', *(f'SALE{number}' for number in range(1, 10))}, set(), 'SAL10'),
            ('2026', {'2026'}, set(), '20261'),
            ('RINV', {'INV', 'INV1'}, set(), 'RINV2'),
            ('INV', {'INV', 'RINV1', 'DINV2'}, set(), 'INV3'),
        ):
            with self.subTest(code=code, sale_codes=sale_codes):
                self.assertEqual(next_free_code(code, sale_codes, company_codes), expected)
        self.assertFalse(clashes('RINV', {'DINV'}))

    def test_codes_that_differ_in_a_final_year_only_are_one_code(self):
        for code, other in (('S2025', 'S2026'), ('RS2025', 'S2026'), ('S2025', 'DS2026'), ('2025', '2026')):
            with self.subTest(code=code, other=other):
                self.assertTrue(clashes(code, {other}))
                self.assertTrue(clashes(other, {code}))
        for code, other in (
            ('S2025', 'S'), ('S2025', 'T2026'), ('S1825', 'S1826'), ('12025', '12026'),
            ('S25', 'S26'), ('S25', 'S2025'), ('S26', 'S2026'), ('S~', 'S2025'),
        ):
            with self.subTest(code=code, other=other):
                self.assertFalse(clashes(code, {other}))
        for first, second in (('S2025', 'S2026'), ('T2026', 'T2025')):
            self.assertEqual(self._new_journal(self.north, code=first).code, first)
            with self.assertRaises(PostingRefused) as refused, self.env.cr.savepoint():
                self._new_journal(self.south, code=second)
            self.assertEqual(refused.exception.code, 'journal_code_taken')

    def test_a_note_reserves_the_code_of_its_journal(self):
        journal = self._journal(self.north, 'sale')
        credit = self._document(self.north, move_type='out_refund')
        self.assertEqual(credit.name, 'RINV1/2026/00001')
        self._force_code(journal, 'NTH')
        self.assertEqual(journal._liwan_sale_codes(), {'NTH', 'INV1'})
        self._document(self.north, debit_origin_id=self._document(self.north).id)
        self.assertEqual(journal._liwan_sale_codes(), {'NTH', 'INV1'})

    def test_a_copy_and_a_journal_without_a_code_get_a_free_one(self):
        root_journal = self._journal(self.company, 'sale')
        self.assertEqual(root_journal.copy().code, 'INV3')
        root_journal.copy().active = False
        self.assertEqual(root_journal.copy().code, 'INV5')
        unnamed = self.env['account.journal'].create({'name': 'Unnamed', 'type': 'sale', 'company_id': self.north.id})
        self.assertEqual(unnamed.code, 'INV6')

    def test_the_orm_refuses_a_clash_too(self):
        def journal(code, journal_type='sale', company=self.north):
            return {'name': code, 'code': code, 'type': journal_type, 'company_id': company.id}

        Journal = self.env['account.journal']
        purchase = Journal.create(journal('RINV', 'purchase'))
        for action in (
            lambda: Journal.create(journal('INV')),
            lambda: Journal.create([journal('SAL'), journal('DSAL', company=self.south)]),
            lambda: purchase.write({'type': 'sale'}),
            lambda: self._journal(self.north, 'sale').write({'code': 'INV2'}),
        ):
            with self.assertRaises(PostingRefused) as refused, self.env.cr.savepoint():
                action()
            self.assertEqual(refused.exception.code, 'journal_code_taken')

    def test_canary_stock_still_offers_a_code_of_a_sister_branch(self):
        """Stock looks in one company only. Once it does not, docs/odoo-update-assessment.md section 9, entry 13."""
        offered = StockJournal._get_next_journal_default_code(self.env['account.journal'], 'sale', self.north)
        self.assertEqual(offered, self._journal(self.south, 'sale').code)

    def test_canary_stock_still_numbers_the_notes_this_way(self):
        """``sale_codes`` copies the size of the code and the prefixes of the notes from stock."""
        self.assertEqual(self.env['account.journal']._fields['code'].size, CODE_SIZE)
        invoice = self._document(self.north)
        credit = self._document(self.north, move_type='out_refund', reversed_entry_id=invoice.id)
        debit = self._document(self.north, debit_origin_id=invoice.id)
        self.assertEqual(
            [move.name for move in (invoice, credit, debit)], ['INV1/2026/00001', 'RINV1/2026/00001', 'DINV1/2026/00001'],
        )
        self.assertEqual(
            [move.sequence_prefix for move in (invoice, credit, debit)], ['INV1/2026/', 'RINV1/2026/', 'DINV1/2026/'],
        )

    def test_canary_stock_still_goes_on_with_the_last_number_after_a_rename(self):
        """Why a journal is known by the series it has issued too."""
        self._document(self.north)
        self._force_code(self._journal(self.north, 'sale'), 'NTH')
        self.assertEqual(self._document(self.north).name, 'INV1/2026/00002')

    def test_canary_stock_still_rewrites_a_year_at_the_end_of_a_code(self):
        """Why two codes that differ in a final year are one."""
        journal = self._new_journal(self.north, code='S2025')
        self.assertEqual(self._document(self.north, journal_id=journal.id).name, 'S2026/2026/00001')

    def test_canary_stock_keeps_two_digit_code_suffixes_literal(self):
        """A two-digit year cannot start the range whose ending year has four digits (stock sequence_mixin.py)."""
        for code, expected in (
            ('S25', 'S25/2026/00001'), ('S26', 'S26/2026/00001'), ('S2025', 'S2026/2026/00001'),
        ):
            with self.subTest(code=code):
                journal = self._new_journal(self.north, code=code)
                self.assertEqual(self._document(self.north, journal_id=journal.id).name, expected)

    def test_the_code_of_a_number_written_by_hand(self):
        journal = self._journal(self.north, 'sale')
        for name, prefix, code in (
            ('OLD/2026/17', 'OLD/2026/', 'OLD'), ('OLD17', 'OLD', 'OLD'), ('OLD-26-17', 'OLD-26-', 'OLD-26-'),
            ('RST/2026/17', 'RST/2026/', 'RST'), ('00017', '', ''), ('OPENING', '', ''),
            ('N/1/2026/17', 'N/1/2026/', 'N/1'), ('N/1/17', 'N/1/', 'N'),
        ):
            with self.subTest(name=name):
                move = self.env['account.move'].with_company(self.north).create({
                    'move_type': 'out_invoice', 'partner_id': self.partner.id, 'invoice_date': '2026-10-18',
                    'journal_id': journal.id, 'name': name,
                })
                self.assertEqual((move.name, move.sequence_prefix), (name, prefix))
                self.assertEqual(issued_code(move.sequence_prefix, move.move_type, bool(move.debit_origin_id)), code)

    def test_a_code_with_a_slash_is_read_whole(self):
        """Stock puts the year between slashes after the code, as two years when the fiscal year ends in another month."""
        journal, other = self._journal(self.north, 'sale'), self._journal(self.south, 'sale')
        self._force_code(journal, 'A/B')
        self.assertEqual(self._document(self.north).name, 'A/B/2026/00001')
        self.assertEqual(journal._liwan_sale_codes(), {'A/B'})
        self._force_code(other, 'N/1')
        self.company.write({'fiscalyear_last_month': '3', 'fiscalyear_last_day': 31})
        self.assertEqual(self._document(self.south, move_type='out_refund').name, 'RN/1/26-27/0001')
        self.assertEqual(other._liwan_sale_codes(), {'N/1'})


@tagged('post_install', '-at_install', 'liwan')
class TestSaleJournalCodeRoutes(SaleJournalCodeCase):

    def setUp(self):
        super().setUp()
        self.authenticate(BRANCH_LOGIN, PASSWORD)

    def _create(self, code, journal_type='sale'):
        return self.api('POST', JOURNALS, json={'name': f'Journal {code}', 'code': code, 'type': journal_type})

    def _created(self, code, journal_type='sale'):
        result = self._create(code, journal_type)
        self.assertEqual(result.status_code, 201, result.text)
        return result.json()['id']

    def _rename(self, journal_id, code):
        return self.api('PATCH', f'{JOURNALS}/{journal_id}', json={'code': code})

    def test_the_code_of_a_sister_branch_is_refused_without_naming_it(self):
        sister = self._journal(self.south, 'sale')
        sister.name = 'Southern sales'
        free_code = self.assertTaken(self._create(sister.code), 'Southern')
        journal_id = self._created(free_code)
        free_code = self.assertTaken(self._rename(journal_id, sister.code), 'Southern')
        renamed = self._rename(journal_id, free_code)
        self.assertEqual((renamed.status_code, renamed.json()['code']), (200, free_code), renamed.text)
        self.assertEqual(self._journal(self.south, 'sale').code, 'INV2')

    def test_a_code_that_meets_the_notes_of_another_journal_is_refused_in_both_orders(self):
        for code in ('RINV', 'DINV'):
            self.assertTaken(self._create(code))
        journal_id = self._created('RSAL')
        self.assertTaken(self._create('SAL'))
        other_id = self._created('DBUY')
        self.assertTaken(self._rename(other_id, 'SAL'))
        self.assertTaken(self._rename(journal_id, 'RINV2'))
        self.assertTaken(self._rename(journal_id, 'BUY'))

    def test_the_root_meets_the_notes_of_a_branch_and_the_free_code_works(self):
        """Nobody uses the code itself: only the numbers of its notes, or of the notes of the other journal, would meet."""
        for code in ('RSAL', 'DBUY', 'KSK'):
            self._created(code)
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        for code, expected in (('SAL', 'SAL1'), ('BUY', 'BUY1'), ('RKSK', 'RKSK1'), ('DKSK', 'DKSK1')):
            with self.subTest(code=code):
                free_code = self.assertTaken(self._create(code), 'Northern')
                self.assertEqual(free_code, expected)
                self._created(free_code)

    def test_the_code_of_an_archived_journal_stays_taken_and_the_journal_can_be_restored(self):
        journal_id = self._created('KSK')
        self.assertEqual(self.api('POST', f'{JOURNALS}/{journal_id}/archive').status_code, 200)
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        free_code = self.assertTaken(self._create('KSK'), 'Northern')
        self._created(free_code)
        self.authenticate(BRANCH_LOGIN, PASSWORD)
        restored = self.api('POST', f'{JOURNALS}/{journal_id}/unarchive')
        self.assertEqual((restored.status_code, restored.json()['code']), (200, 'KSK'), restored.text)

    def test_the_other_types_keep_the_rule_of_one_company(self):
        self._created('INV2', 'purchase')
        self.assertRefused(self._create('INV2', 'purchase'), 422, 'invalid', 'code')
        self.assertRefused(self._create('INV1', 'general'), 422, 'invalid', 'code')
        # A sales journal meets the codes of every type in its own company.
        self._created(self.assertTaken(self._create('BILL')))

    def test_the_code_is_final_after_the_first_numbered_document(self):
        journal = self._journal(self.north, 'sale')
        draft = self.env['account.move'].with_company(self.north).create({
            'move_type': 'out_invoice', 'partner_id': self.partner.id, 'journal_id': journal.id,
        })
        self.assertFalse(draft.name)
        self.assertEqual(self._rename(journal.id, 'NTH').status_code, 200)
        invoice = self._document(self.north)
        self.assertRefused(self._rename(journal.id, 'NTH2'), 422, 'journal_code_in_use', 'code')
        for back in (invoice.button_draft, invoice.button_cancel):
            back()
            self.assertEqual(invoice.name, 'NTH/2026/00001')
            self.assertRefused(self._rename(journal.id, 'NTH2'), 422, 'journal_code_in_use', 'code')
        # The code it has is no change, and the rest of the journal is still free.
        kept = self.api('PATCH', f'{JOURNALS}/{journal.id}', json={'code': 'NTH', 'name': 'Northern sales'})
        self.assertEqual((kept.status_code, kept.json()['name']), (200, 'Northern sales'), kept.text)

    def test_a_manager_of_journals_who_reads_no_document_is_refused_after_use(self):
        journal = self._journal(self.company, 'sale')
        self.assertEqual(self.invoice.journal_id, journal)
        user = self.user_with('journals_only', ['finance.journals.read', 'finance.journals.manage'])
        self.authenticate(user.login, PASSWORD)
        self.assertRefused(self._rename(journal.id, 'ROOT'), 422, 'journal_code_in_use', 'code')

    def test_the_code_of_another_type_changes_after_use(self):
        journal = self._journal(self.north, 'general')
        account = self.env['account.account'].search([('company_ids', 'in', self.company.ids), ('account_type', '=', 'expense')], limit=1)
        self.env['account.move'].with_company(self.north).create({
            'move_type': 'entry', 'journal_id': journal.id, 'date': '2026-10-18',
            'line_ids': [Command.create({'account_id': account.id, 'debit': 5}), Command.create({'account_id': account.id, 'credit': 5})],
        }).action_post()
        self.assertEqual(self._rename(journal.id, 'NGEN').status_code, 200)

    def test_the_series_a_renamed_journal_has_issued_stays_taken(self):
        self._document(self.north)
        self._force_code(self._journal(self.north, 'sale'), 'NTH')
        self._force_code(self._journal(self.company, 'sale'), 'ROOT')
        # The root has issued INV, the northern branch INV1.
        self.assertEqual(self.invoice.name.partition('/')[0], 'INV')
        self.assertEqual(self.assertTaken(self._create('INV'), 'Finance Company'), 'INV3')
        self.assertTaken(self._create('RINV'))
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        for code in ('INV1', 'DINV1', 'NTH'):
            self.assertTaken(self._create(code), 'Northern')

    def test_an_archived_journal_that_would_take_the_numbers_of_an_active_one_is_not_restored(self):
        journal = self._journal(self.north, 'sale')
        self._document(self.north)
        archived = self.api('POST', f'{JOURNALS}/{journal.id}/archive')
        self.assertEqual(archived.status_code, 200, archived.text)
        # Without a clash it comes back, numbers and all.
        self.assertEqual(self.api('POST', f'{JOURNALS}/{journal.id}/unarchive').status_code, 200)
        self.assertEqual(self.api('POST', f'{JOURNALS}/{journal.id}/archive').status_code, 200)
        self._force_code(journal, 'NTH')
        self._force_code(self._journal(self.south, 'sale'), 'INV1')
        events = self.env['liwan.finance.audit.event'].search_count([])
        refused = self.api('POST', f'{JOURNALS}/{journal.id}/unarchive')
        self.assertRefused(refused, 422, 'journal_code_taken')
        self.assertNotIn('free_code', refused.text)
        self.assertNotIn('Southern', refused.text)
        self.assertEqual(self.env['liwan.finance.audit.event'].search_count([]), events)
        self.assertFalse(self.api('GET', f'{JOURNALS}/{journal.id}').json()['active'])
        with self.assertRaises(PostingRefused), self.env.cr.savepoint():
            journal.action_unarchive()
        # The southern journal keeps the code it has, which is no change, though the archived one has issued it.
        sister = self._journal(self.south, 'sale')
        sister.write({'code': 'INV1', 'name': 'Southern sales'})
        self.assertEqual((sister.code, sister.name), ('INV1', 'Southern sales'))

    def _archived_under_one_code(self, **values):
        """The journals of the root and of the northern branch, archived after both issued under ``INV`` before the upgrade: the root
        its invoice 1, the branch two documents of ``values``."""
        root_journal, journal = self._journal(self.company, 'sale'), self._journal(self.north, 'sale')
        self._force_code(root_journal, 'HQ')
        self._force_code(journal, 'INV')
        names = [self._document(self.north, **values).name for _ in range(2)]
        self.assertEqual(self.invoice.name, 'INV/2026/00001')
        (root_journal | journal).action_archive()
        return root_journal, journal, names

    def _restore(self, journal, login, password):
        self.authenticate(login, password)
        return self.api('POST', f'{JOURNALS}/{journal.id}/unarchive')

    def assertNotRestored(self, result):  # noqa: N802
        self.assertRefused(result, 422, 'journal_code_taken')
        for text in ('free_code', 'Northern', 'Finance Company'):
            self.assertNotIn(text, result.text)

    def test_of_two_archived_journals_only_the_one_with_the_last_number_is_restored(self):
        root_journal, journal, names = self._archived_under_one_code()
        self.assertEqual(names, ['INV/2026/00001', 'INV/2026/00002'])
        self.assertNotRestored(self._restore(root_journal, MANAGER_LOGIN, MANAGER_PASSWORD))
        restored = self._restore(journal, BRANCH_LOGIN, PASSWORD)
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertNeverIssued(self.north)

    def test_an_archived_journal_that_would_start_a_series_of_another_archived_one_is_not_restored(self):
        root_journal, journal, names = self._archived_under_one_code(move_type='out_refund')
        self.assertEqual(names, ['RINV/2026/00001', 'RINV/2026/00002'])
        self.assertNotRestored(self._restore(root_journal, MANAGER_LOGIN, MANAGER_PASSWORD))
        self.assertNotRestored(self._restore(journal, BRANCH_LOGIN, PASSWORD))

    def test_a_code_taken_between_the_check_and_the_save_is_answered_the_same(self):
        """The index refuses it: this transaction does not see the journal of the other request, before the save or after."""
        Journal = type(self.env['account.journal'])
        sale_codes = Journal._liwan_sale_codes
        sister = self._journal(self.south, 'sale')
        journal_id = self._created('KSK')
        for taken, code, free_code in (('INV2', 'INV2', 'INV3'), ('SOUTH', 'SOUTHX', 'SOUT1')):
            self._force_code(sister, taken)
            before = (self.env['account.journal'].search_count([]), self.env['liwan.finance.audit.event'].search_count([]))
            with (
                self.subTest(code=code),
                patch.object(Journal, '_liwan_sale_codes', lambda journals: sale_codes(journals - sister)),
                mute_logger('odoo.sql_db'),
            ):
                self.assertEqual(self.assertTaken(self._create(code), 'Southern'), free_code)
                self.assertEqual(self.assertTaken(self._rename(journal_id, code), 'Southern'), free_code)
            self.assertEqual(self.api('GET', f'{JOURNALS}/{journal_id}').json()['code'], 'KSK')
            after = (self.env['account.journal'].search_count([]), self.env['liwan.finance.audit.event'].search_count([]))
            self.assertEqual(after, before)


@tagged('post_install', '-at_install', 'liwan')
class TestSaleJournalCodeMigration(SaleJournalCodeCase):
    """19.0.1.32.0 runs before the index exists, on journals that had the code of their root's."""

    def setUp(self):
        super().setUp()
        self.env.flush_all()
        self.env.cr.execute('SELECT indexdef FROM pg_indexes WHERE indexname = %s', [INDEX])
        self.index = self.env.cr.fetchone()[0]
        self.env.cr.execute(f'DROP INDEX {INDEX}')

    def _force(self, *codes):
        """Give the sales journals of the establishment ``codes`` behind the ORM, as the old version left them."""
        for company, code in zip(self.establishment, codes):
            self._force_code(self._journal(company, 'sale'), code)

    def _migrate(self):
        spec = importlib.util.spec_from_file_location('pre_sale_journal_codes', MIGRATION)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        self.env.flush_all()
        migration.migrate(self.env.cr, '19.0.1.31.0')
        return self._codes()

    def _line(self, company, issued):
        journal = self._journal(company, 'sale')
        archived = '' if company.active else ', archived'
        return (
            f'{company.name} (company {company.id}{archived}): {journal.name} (journal {journal.id}), code {journal.code}, '
            f'numbers issued under {issued}'
        )

    def _reported(self):
        """The journals that the query of docs/migrations.md reports before the upgrade, with what it says of their company."""
        section = MIGRATIONS_GUIDE.read_text(encoding='utf-8').partition('- `liwan_finance` 19.0.1.32.0')[2]
        self.env.flush_all()
        self.env.cr.execute(re.search(r'```sql\n(.*?)```', section, re.DOTALL)[1])
        return {(row['id'], row['company_active']) for row in self.env.cr.dictfetchall()}

    def assertStopped(self, company, issued):  # noqa: N802
        """The upgrade stops at the sales journal of ``company`` alone."""
        with self.assertRaises(UserError) as refused:
            self._migrate()
        self.assertTrue(str(refused.exception).endswith(':\n' + self._line(company, issued)), refused.exception)

    def test_a_branch_journal_without_numbers_takes_a_free_code_and_the_index_is_made(self):
        self._force('INV', 'INV', 'INV')
        self._journal(self.south, 'sale').active = False
        self.env.flush_all()
        self._migrate()
        codes = self.env['account.journal'].with_context(active_test=False).search(
            [('type', '=', 'sale'), ('company_id', 'in', self.establishment.ids)], order='id',
        )
        expected = ['INV', 'INV1', 'INV2']
        self.assertEqual(codes.mapped('code'), expected)
        self.env.cr.execute(self.index)
        self._migrate()
        self.assertEqual(codes.mapped('code'), expected)
        self.assertEqual(self._journal(self.other_company, 'sale').code, 'INV')

    def test_a_code_that_meets_the_notes_of_the_root_changes(self):
        self._force('INV', 'RINV', 'DINV')
        self.assertEqual(self._migrate(), ['INV', 'RINV1', 'DINV1'])

    def test_a_journal_with_numbers_stops_the_upgrade_by_name(self):
        self._document(self.north)
        self._force('INV', 'INV', 'INV')
        self.assertStopped(self.north, 'INV1')
        self.assertEqual(self._reported(), {(self._journal(self.north, 'sale').id, True)})

    def test_a_journal_whose_only_number_went_back_to_draft_or_was_cancelled_stops_it_too(self):
        invoice = self._document(self.north)
        self._force('INV', 'RINV', 'SOU')
        for back, state in ((invoice.button_draft, 'draft'), (invoice.button_cancel, 'cancel')):
            back()
            self.assertEqual(invoice.state, state)
            self.assertStopped(self.north, 'INV1')

    def test_of_two_sister_branches_the_one_with_numbers_keeps_its_code(self):
        self._document(self.south)
        self._force('INV', 'SLS', 'SLS')
        self.assertEqual(self._migrate(), ['INV', 'SLS1', 'SLS'])
        self._document(self.north)
        self._force('INV', 'SLS', 'SLS')
        self.assertStopped(self.south, 'INV2')
        # The query shows both, since settling either is enough.
        self.assertEqual(self._reported(), {(self._journal(company, 'sale').id, True) for company in (self.north, self.south)})

    def _use_the_code_of_the_root(self, company):
        """``company`` has issued numbers under the code of the root, on the journal the old version gave it."""
        self._force('INV', 'INV', 'INV')
        move = self._document(company)
        self.assertEqual(move.name, 'INV/2026/00001')
        return self._journal(company, 'sale')

    def test_a_journal_renamed_after_use_stops_the_upgrade_for_the_numbers_it_goes_on_with(self):
        journal = self._use_the_code_of_the_root(self.north)
        self._force('INV', 'NTH', 'SOU')
        self.assertStopped(self.north, 'INV')
        self.assertEqual(self._reported(), {(journal.id, True)})

    def test_a_credit_note_alone_stops_the_upgrade_under_the_code_of_its_journal(self):
        self._force('INV', 'INV', 'INV')
        self._document(self.north, move_type='out_refund')
        self._force('INV', 'NTH', 'SOU')
        self.assertStopped(self.north, 'INV')
        self.assertEqual(len(self._reported()), 1)

    def test_series_that_differ_in_a_final_year_stop_the_upgrade(self):
        self._force('INV', 'S2025', 'T')
        self.assertEqual(self._document(self.north).name, 'S2026/2026/00001')
        self.assertEqual((self._reported(), self._migrate()), (set(), ['INV', 'S2025', 'T']))
        self._document(self.south)
        self._force('INV', 'NTH', 'S2027')
        self.assertStopped(self.south, 'T')
        self.assertEqual(len(self._reported()), 2)

    def test_two_and_four_digit_code_suffixes_are_distinct_in_migration_and_preflight(self):
        self._force('INV', 'S25', 'S2025')
        self.assertEqual(self._document(self.north).name, 'S25/2026/00001')
        self.assertEqual(self._document(self.south).name, 'S2026/2026/00001')
        self.assertEqual(self._reported(), set())
        self.assertEqual(self._migrate(), ['INV', 'S25', 'S2025'])

    def test_a_literal_tilde_is_not_a_year_in_the_preflight_query(self):
        self._force('INV', 'S2025', 'S~')
        self.assertEqual(self._document(self.north).name, 'S2026/2026/00001')
        self.assertEqual(self._document(self.south).name, 'S~/2026/00001')
        self.assertEqual(self._reported(), set())
        self.assertEqual(self._migrate(), ['INV', 'S2025', 'S~'])

    def _root_journal_chain(self, *codes, branch_code):
        """Pre-upgrade root journals in creation order, and a branch with a real posted invoice."""
        root = self._saudi_company('Multiple root journals')
        journals = self._journal(root, 'sale')
        for index in range(1, len(codes)):
            journals |= self._new_journal(root, code=f'TMP{index}')
        for journal, code in zip(journals, codes):
            self._force_code(journal, code)
        branch = self._branch('Multiple journals branch', root)
        self._force_code(self._journal(branch, 'sale'), branch_code)
        self.assertEqual(self._document(branch).name, f'{branch_code}/2026/00001')
        return journals, branch

    def test_preflight_ignores_a_root_journal_that_migration_will_recode(self):
        journals, branch = self._root_journal_chain('X', 'RX', branch_code='DRX')
        reported = self._reported()
        self._migrate()
        self.env.invalidate_all()
        self.assertEqual(journals.mapped('code'), ['X', 'RX1'])
        self.assertEqual(self._journal(branch, 'sale').code, 'DRX')
        self.assertEqual(reported, set())

    def test_preflight_keeps_a_root_journal_after_skipping_its_recodable_predecessor(self):
        journals, branch = self._root_journal_chain('X', 'RX', 'RRX', branch_code='DRRX')
        self.assertEqual(journals.mapped('code'), ['X', 'RX', 'RRX'])
        self.assertStopped(branch, 'DRRX')
        self.assertEqual(self._reported(), {(self._journal(branch, 'sale').id, True)})

    def test_preflight_prioritizes_numbered_root_journals_over_older_unnumbered_ones(self):
        journals, branch = self._root_journal_chain('X', 'RX', branch_code='DX')
        self.assertEqual(self._document(journals.company_id, journal_id=journals[1].id).name, 'RX/2026/00001')
        reported = self._reported()
        self._migrate()
        self.env.invalidate_all()
        self.assertEqual(journals.mapped('code'), ['X1', 'RX'])
        self.assertEqual(self._journal(branch, 'sale').code, 'DX')
        self.assertEqual(reported, set())

    def test_an_archived_branch_is_reported_as_one(self):
        journal = self._use_the_code_of_the_root(self.north)
        self.env.flush_all()
        self.env.cr.execute('UPDATE res_company SET active = FALSE WHERE id = %s', [self.north.id])
        self.env.invalidate_all()
        self.assertStopped(self.north, 'INV')
        self.assertEqual(self._reported(), {(journal.id, False)})

    def test_archiving_the_journal_and_creating_another_settles_the_upgrade(self):
        journal = self._use_the_code_of_the_root(self.north)
        journal.action_archive()
        self.assertEqual(self._reported(), set())
        self._migrate()
        self.env.cr.execute(self.index)
        self.assertEqual((self._journal(self.company, 'sale').code, journal.code), ('INV', 'INV2'))
        self._migrate()
        self.assertEqual(journal.code, 'INV2')
        new_journal = self._new_journal(self.north)
        self.assertEqual((new_journal.code, self._document(self.north).name), ('INV3', 'INV3/2026/00001'))
        self.authenticate(BRANCH_LOGIN, PASSWORD)
        self.assertRefused(self.api('POST', f'{JOURNALS}/{journal.id}/unarchive'), 422, 'journal_code_taken')

    def _set_active(self, journal, active):
        """Archive or restore ``journal`` behind the ORM, as the old version let anyone do."""
        self.env.flush_all()
        self.env.cr.execute('UPDATE account_journal SET active = %s WHERE id = %s', [active, journal.id])
        self.env.invalidate_all()

    def assertStoppedBeside(self, company, archived, issued):  # noqa: N802
        """With the sales journal of ``archived`` archived, the upgrade and the query stop at the one of ``company`` alone."""
        archived_journal = self._journal(archived, 'sale')
        self._set_active(archived_journal, False)
        self.assertStopped(company, issued)
        self.assertEqual(self._reported(), {(self._journal(company, 'sale').id, True)})
        self._set_active(archived_journal, True)

    def assertSettledByArchiving(self, *companies):  # noqa: N802
        """Archiving the sales journals of ``companies`` and creating others settles the upgrade, and no number repeats after it."""
        for company, code in zip(companies, ('NEXT', 'OTHER')):
            self._set_active(self._journal(company, 'sale'), False)
            self._new_journal(company, code=code)
        self.assertEqual(self._reported(), set())
        self._migrate()
        self.env.cr.execute(self.index)
        self.assertNeverIssued(*self.establishment)

    def test_beside_the_root_the_journal_with_the_last_number_stays_active(self):
        self._force('INV', 'INV', 'SOU')
        for _ in range(2):
            self._document(self.north)
        self.assertEqual(self.invoice.name, 'INV/2026/00001')
        self.assertStoppedBeside(self.company, self.north, 'INV')
        self.assertSettledByArchiving(self.company)

    def test_beside_a_sister_branch_the_journal_with_the_last_number_stays_active(self):
        self._force('INV', 'SLS', 'SLS')
        for company in (self.north, self.south, self.south):
            self._document(company)
        self.assertStoppedBeside(self.north, self.south, 'SLS')
        self.assertSettledByArchiving(self.north)

    def test_when_invoices_and_notes_have_different_leaders_both_journals_are_archived(self):
        self._force('INV', 'SLS', 'SLS')
        for company, invoices, credits in ((self.north, 2, 1), (self.south, 1, 2)):
            for move_type in ['out_invoice'] * invoices + ['out_refund'] * credits:
                self._document(company, move_type=move_type)
        self.assertStoppedBeside(self.north, self.south, 'SLS')
        self.assertStoppedBeside(self.south, self.north, 'SLS')
        self.assertSettledByArchiving(self.north, self.south)

    def test_the_last_number_counts_in_the_series_of_a_past_year_too(self):
        """A back-dated document goes on with it."""
        self._force('INV', 'SLS', 'SLS')
        for company, past, present in ((self.north, 1, 2), (self.south, 2, 1)):
            for day in ['2025-10-18'] * past + ['2026-10-18'] * present:
                self._document(company, invoice_date=day)
        self.assertStoppedBeside(self.north, self.south, 'SLS')
        self._set_active(self._journal(self.south, 'sale'), False)
        self.assertEqual(self._document(self.north, invoice_date='2025-10-18').name, 'SLS/2025/00002')

    def test_a_year_that_only_the_archived_journal_has_numbered_stops_the_upgrade(self):
        self._force('INV', 'SLS', 'SLS')
        self._document(self.north, invoice_date='2025-10-18')
        issued = self._document(self.south).name
        self.assertStoppedBeside(self.north, self.south, 'SLS')
        self.assertStoppedBeside(self.south, self.north, 'SLS')
        self._set_active(self._journal(self.south, 'sale'), False)
        self.assertEqual(self._document(self.north).name, issued)

    def test_notes_that_only_the_archived_journal_has_numbered_stop_the_upgrade(self):
        self._force('INV', 'SLS', 'SLS')
        for company in (self.north, self.north, self.south):
            self._document(company)
        issued = self._document(self.south, move_type='out_refund').name
        self.assertStoppedBeside(self.north, self.south, 'SLS')
        self._set_active(self._journal(self.south, 'sale'), False)
        self.assertEqual(self._document(self.north, move_type='out_refund').name, issued)

    def test_debit_notes_that_only_the_archived_journal_has_numbered_stop_the_upgrade(self):
        self._force('INV', 'SLS', 'SLS')
        invoices = [self._document(company) for company in (self.north, self.north, self.south)]
        issued = self._document(self.south, debit_origin_id=invoices[2].id).name
        self.assertEqual(issued, 'DSLS/2026/00001')
        self.assertStoppedBeside(self.north, self.south, 'SLS')
        self._set_active(self._journal(self.south, 'sale'), False)
        self.assertEqual(self._document(self.north, debit_origin_id=invoices[0].id).name, issued)

    def test_a_renamed_journal_opens_the_new_year_in_the_series_of_the_archived_one(self):
        """Stock goes on with the last series of a journal into the new year, whatever its code is by then."""
        self._force('INV', 'SLS', 'SLS')
        self._document(self.north, invoice_date='2025-10-18')
        issued = [self._document(self.south).name for _ in range(2)]
        self._force('INV', 'NTH', 'SLS')
        self.assertStoppedBeside(self.north, self.south, 'SLS')
        self._set_active(self._journal(self.south, 'sale'), False)
        self.assertEqual(self._document(self.north).name, issued[0])

    def test_codes_that_differ_after_a_slash_do_not_stop_the_upgrade(self):
        self._force('INV', 'N/1', 'N/2')
        self.assertEqual([self._document(company).name for company in (self.north, self.south)], ['N/1/2026/00001', 'N/2/2026/00001'])
        self.assertEqual(self._reported(), set())
        self.assertEqual(self._migrate(), ['INV', 'N/1', 'N/2'])

    def test_a_renamed_journal_is_known_by_the_whole_code_with_a_slash_it_issued_under(self):
        self._force('INV', 'A/B', 'SOU')
        self.assertEqual(self._document(self.north).name, 'A/B/2026/00001')
        self._force('INV', 'NTH', 'A/B')
        self.assertEqual(self._migrate(), ['INV', 'NTH', 'A/B1'])
        self._force('INV', 'NTH', 'A/B')
        self._document(self.south)
        self.assertStopped(self.south, 'A/B')
        self.assertEqual(self._reported(), {(self._journal(company, 'sale').id, True) for company in (self.north, self.south)})

    def test_the_journal_of_a_root_without_numbers_leaves_the_code_an_archived_one_has_issued(self):
        """Its first invoice would repeat an issued number otherwise."""
        root = self._saudi_company('Finance Company C')
        journal = self._journal(root, 'sale')
        branch_journal = self._journal(self._branch('Eastern Branch', root), 'sale')
        self._force_code(branch_journal, 'INV')
        self._document(branch_journal.company_id)
        self.assertEqual(self._reported(), {(branch_journal.id, True)})
        # Another code for the root's journal before the upgrade is enough.
        self._force_code(journal, 'HQ')
        self.assertEqual(self._reported(), set())
        self._force_code(journal, 'INV')
        branch_journal.action_archive()
        self._migrate()
        self.env.invalidate_all()
        self.assertEqual((journal.code, branch_journal.code), ('INV1', 'INV'))
