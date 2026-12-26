# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""One establishment is one taxpayer: no two of its sales documents carry the same number, so no two of its sales journals clash."""
import importlib.util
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
    next_free_code,
)

JOURNALS = '/api/v1/finance/journals'
BRANCH_LOGIN = 'north_finance_manager'
INDEX = 'account_journal_liwan_sale_code_uniq'
MIGRATION = Path(__file__).parents[1] / 'migrations' / '19.0.1.32.0' / 'pre-sale-journal-codes.py'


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

    def test_a_code_taken_between_the_check_and_the_save_is_answered_the_same(self):
        """The index refuses it: the first check sees the code free, as it does while the other request is not committed."""
        Journal = type(self.env['account.journal'])
        check = Journal._liwan_require_free_sale_code

        def raced(journal, company, code, taken=()):
            if taken:
                check(journal, company, code, taken)

        journal_id = self._created('KSK')
        with patch.object(Journal, '_liwan_require_free_sale_code', raced), mute_logger('odoo.sql_db'):
            self.assertEqual(self.assertTaken(self._create('INV2'), 'Southern'), 'INV3')
            self.assertEqual(self.assertTaken(self._rename(journal_id, 'INV2'), 'Southern'), 'INV3')
        self.assertEqual(self.api('GET', f'{JOURNALS}/{journal_id}').json()['code'], 'KSK')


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
        self.env.flush_all()
        for company, code in zip(self.establishment, codes):
            self.env.cr.execute('UPDATE account_journal SET code = %s WHERE id = %s', [code, self._journal(company, 'sale').id])
        self.env.invalidate_all()

    def _migrate(self):
        spec = importlib.util.spec_from_file_location('pre_sale_journal_codes', MIGRATION)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        self.env.flush_all()
        migration.migrate(self.env.cr, '19.0.1.31.0')
        return self._codes()

    def _line(self, company):
        journal = self._journal(company, 'sale')
        return f'{company.name} (company {company.id}): {journal.name} (journal {journal.id}), code {journal.code}'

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
        with self.assertRaises(UserError) as refused:
            self._migrate()
        self.assertTrue(str(refused.exception).endswith(':\n' + self._line(self.north)), refused.exception)

    def test_a_journal_whose_only_number_went_back_to_draft_or_was_cancelled_stops_it_too(self):
        invoice = self._document(self.north)
        self._force('INV', 'RINV', 'SOU')
        for back, state in ((invoice.button_draft, 'draft'), (invoice.button_cancel, 'cancel')):
            back()
            self.assertEqual(invoice.state, state)
            with self.assertRaisesRegex(UserError, 'code RINV$'):
                self._migrate()

    def test_of_two_sister_branches_the_one_with_numbers_keeps_its_code(self):
        self._document(self.south)
        self._force('INV', 'SLS', 'SLS')
        self.assertEqual(self._migrate(), ['INV', 'SLS1', 'SLS'])
        self._document(self.north)
        self._force('INV', 'SLS', 'SLS')
        with self.assertRaises(UserError) as refused:
            self._migrate()
        self.assertTrue(str(refused.exception).endswith(':\n' + self._line(self.south)), refused.exception)
