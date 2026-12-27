# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Finance's contribution to the privacy hooks of liwan_customers: accounting documents are kept, a draft's copy goes."""
import io

import openpyxl

from odoo import Command
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_api.tests.tenant_export_support import datasets_by_key, rows_of
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_customers.models import privacy_hooks
from odoo.addons.liwan_finance.models.privacy_hooks import (
    ANNOUNCEMENT_KEY,
    DOCUMENT_KEY,
    DRAFT_KEY,
    LINE_KEY,
    PAYMENT_KEY,
    STATEMENT_KEY,
)
from odoo.addons.liwan_finance.tests.common import LiwanFinanceCase
from odoo.addons.liwan_finance.tests.paid_event_common import PaidEventMixin
from odoo.addons.liwan_finance.tests.write_common import (
    INVOICES,
    LiwanFinanceWriteCase,
)

NAME = 'Zahra Trading Establishment'
PHONE = '+966501230001'
EMAIL = 'zahra@example.test'
CONTACT = 'Zahra Accounts Desk'
SUBJECT_REF = 'ZAHRA-1010101010'
OTHER = 'Noura Contracting'
OTHER_REF = 'NOURA-2020202020'
FORMER = 'Hind Services'
FORMER_REF = 'HIND-3030303030'
UNDO = 'undo the transaction'


class PrivacyAdminMixin:

    @classmethod
    def _admin(cls, login, with_finance):
        user = new_test_user(
            cls.env, login=login, password=f'{login}_pass_123', name=login, groups='liwan_core.group_employee',
            company_id=cls.company.id, company_ids=[Command.set(cls.company.ids)],
        )
        grants = [{'role_id': cls.env.ref('liwan_core.role_system_admin').id, 'company_id': cls.company.id}]
        if with_finance:
            grants.append({'role_id': cls.env.ref('liwan_finance.role_finance_manager').id, 'company_id': cls.company.id})
        cls.env['liwan.access.service']._liwan_replace_assignments(user, grants)
        return user


@tagged('post_install', '-at_install', 'liwan')
class TestFinancePrivacy(PrivacyAdminMixin, LiwanFinanceCase):
    """The privacy service is called as a user who holds the system administrator and the finance manager roles."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = cls._admin('finance_privacy_admin', with_finance=True)
        cls.no_finance_admin = cls._admin('finance_privacy_plain', with_finance=False)
        cls.customer = cls.env['liwan.customers.service']._liwan_create({'name': NAME, 'phone': PHONE, 'email': EMAIL})
        cls.customer.company_id = cls.company  # a customer of this company: the administrator's session covers it
        cls.posted = cls._sale_invoice(cls.company, cls.customer)
        cls.draft = cls._draft_sale_invoice(cls.company, cls.customer)
        cls.draft.invoice_source_email = EMAIL
        bank = cls.env['account.journal'].search([('company_id', '=', cls.company.id), ('type', '=', 'bank')], limit=1)
        cls.payment = cls.env['account.payment'].with_company(cls.company).create({
            'payment_type': 'inbound', 'partner_type': 'customer', 'partner_id': cls.customer.id, 'amount': 50,
            'date': '2026-10-18', 'journal_id': bank.id,
        })
        cls.payment.action_post()
        cls.statement_line = cls.env['account.bank.statement.line'].with_company(cls.company).create({
            'journal_id': bank.id, 'date': '2026-10-19', 'amount': 25, 'payment_ref': 'Transfer', 'partner_id': cls.customer.id,
            'partner_name': NAME,
        })

    def chatter(self, *records):
        """How many messages the records carry, whatever their models."""
        return sum(self.env['mail.message'].search_count([('model', '=', record._name), ('res_id', '=', record.id)]) for record in records)

    def service(self, user=None):
        return self.env['liwan.customers.privacy.service'].with_user(user or self.admin)

    def items(self, user=None):
        return {item['key']: item for item in self.service(user)._liwan_erase_preview(self.customer.id)['items']}

    def test_the_preview_lists_the_documents_as_retained_and_the_draft_copy_as_erased(self):
        items = self.items()
        self.assertEqual({key: (items[key]['action'], items[key]['owner']) for key in (DOCUMENT_KEY, LINE_KEY, PAYMENT_KEY, STATEMENT_KEY, DRAFT_KEY)}, {
            DOCUMENT_KEY: ('retain', 'liwan_finance'), LINE_KEY: ('retain', 'liwan_finance'),
            PAYMENT_KEY: ('retain', 'liwan_finance'), STATEMENT_KEY: ('retain', 'liwan_finance'),
            DRAFT_KEY: ('erase', 'liwan_finance'),
        })
        self.assertEqual((items[DOCUMENT_KEY]['count'], items[PAYMENT_KEY]['count'], items[DRAFT_KEY]['count']), (4, 1, 1))
        # The posted invoice, the draft, and the entries of the payment and of the statement line.
        self.assertGreaterEqual(items[LINE_KEY]['count'], 3)
        self.assertEqual(items[STATEMENT_KEY]['count'], 1)
        self.assertTrue(all(items[key]['complete'] for key in (DOCUMENT_KEY, LINE_KEY, PAYMENT_KEY, STATEMENT_KEY, DRAFT_KEY)))
        self.assertIn('accounting_name_copies', self.service()._liwan_erase_preview(self.customer.id)['not_covered'])

    def test_the_export_has_the_invoice_and_payment_sheets(self):
        content, _filename, logged = self.service()._liwan_export(self.customer.id, 'Access request')
        workbook = openpyxl.load_workbook(io.BytesIO(content))
        self.assertIn('Invoices and credit notes', workbook.sheetnames)
        self.assertIn('Payments', workbook.sheetnames)
        invoices = list(workbook['Invoices and credit notes'].values)
        self.assertEqual(len(invoices) - 1, 2)
        self.assertIn(self.posted.name, {row[1] for row in invoices[1:]})
        self.assertEqual(len(list(workbook['Payments'].values)) - 1, 1)
        self.assertEqual(logged.counts[DOCUMENT_KEY], 2)

    def test_an_erase_keeps_a_posted_invoice_whole_and_clears_a_drafts_copy_of_the_address(self):
        service = self.service()
        invoice = self.posted
        before = {
            'name': invoice.name, 'total': invoice.amount_total, 'untaxed': invoice.amount_untaxed, 'state': invoice.state,
            'date': invoice.invoice_date, 'partner': invoice.partner_id.id, 'lines': len(invoice.line_ids),
        }
        messages = self.chatter(self.customer, invoice, self.draft)
        token = service._liwan_erase_preview(self.customer.id)['token']
        logged, counts = service._liwan_erase(self.customer.id, token, NAME, 'Request')
        self.assertEqual((counts[DOCUMENT_KEY], counts[PAYMENT_KEY], counts[STATEMENT_KEY]), (4, 1, 1))
        self.assertEqual(logged.counts[DOCUMENT_KEY], 4)
        self.env.invalidate_all()
        invoice = self.posted
        self.assertEqual(before, {
            'name': invoice.name, 'total': invoice.amount_total, 'untaxed': invoice.amount_untaxed, 'state': invoice.state,
            'date': invoice.invoice_date, 'partner': invoice.partner_id.id, 'lines': len(invoice.line_ids),
        })
        self.assertEqual(invoice.state, 'posted')
        self.assertEqual(self.payment.partner_id, self.customer)
        self.assertEqual(self.statement_line.partner_id, self.customer)
        self.assertFalse(self.draft.invoice_source_email)
        self.assertEqual(self.draft.state, 'draft')
        # The posted document now names the customer by the marker, which is what its partner record holds.
        self.assertEqual(invoice.partner_id.with_context(active_test=False).name, privacy_hooks.ERASED_NAME % self.customer.id)
        self.assertEqual(invoice.invoice_partner_display_name, privacy_hooks.ERASED_NAME % self.customer.id)
        # Nothing was written to a chatter.
        self.assertEqual(self.chatter(self.customer, invoice, self.draft), messages)
        self.assertFalse(self.env['mail.tracking.value'].search_count([('old_value_char', 'in', (NAME, EMAIL))]))

    def test_a_caller_without_finance_reach_is_refused_and_nothing_is_written(self):
        service = self.service(self.no_finance_admin)
        by_key = {item['key']: item for item in service._liwan_erase_preview(self.customer.id)['items']}
        self.assertFalse(by_key[DOCUMENT_KEY]['complete'])
        self.assertEqual(by_key[DOCUMENT_KEY]['count'], 0)
        token = service._liwan_erase_preview(self.customer.id)['token']
        with self.assertRaises(LiwanAccessRule) as caught:
            service._liwan_erase(self.customer.id, token, NAME, 'Request')
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'erase_incomplete'))
        self.assertIn(
            {'key': DOCUMENT_KEY, 'owner': 'liwan_finance', 'reason': 'caller_cannot_reach_all_records'},
            caught.exception.details['incomplete'],
        )
        self.env.invalidate_all()
        self.assertEqual(self.customer.name, NAME)
        self.assertEqual(self.draft.invoice_source_email, EMAIL)

    def test_a_caller_who_reads_but_cannot_edit_drafts_is_refused_before_anything_is_written(self):
        reader = self._admin('finance_privacy_reader', with_finance=False)
        role = self.env['liwan.access.role'].with_company(self.company).create({
            'key': 'finance_privacy_reader_role', 'name_ar': 'r', 'name_en': 'r', 'type': 'custom',
            'permission_ids': [Command.set(self.env['liwan.access.permission'].search([
                ('key', 'in', ['finance.invoices.read', 'finance.payments.read', 'finance.bank.read']),
            ]).ids)],
        })
        self.env['liwan.access.service']._liwan_replace_assignments(reader, [
            {'role_id': self.env.ref('liwan_core.role_system_admin').id, 'company_id': self.company.id},
            {'role_id': role.id, 'company_id': self.company.id},
        ])
        service = self.service(reader)
        token = service._liwan_erase_preview(self.customer.id)['token']
        with self.assertRaises(LiwanAccessRule) as caught:
            service._liwan_erase(self.customer.id, token, NAME, 'Request')
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'erase_incomplete'))
        self.env.invalidate_all()
        self.assertEqual(self.customer.name, NAME)


@tagged('post_install', '-at_install', 'liwan')
class TestFinancePrivacyPaidAnnouncements(PrivacyAdminMixin, PaidEventMixin, LiwanFinanceWriteCase):
    """An announcement copied the customer's reference: an erase deletes it and touches nothing else of the invoice."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = cls._admin('paid_privacy_admin', with_finance=True)
        cls.plain_admin = cls._admin('paid_privacy_plain', with_finance=False)
        cls.subject = cls.env['liwan.customers.service']._liwan_create({
            'name': NAME, 'phone': PHONE, 'email': EMAIL, 'is_company': True, 'external_ref': SUBJECT_REF,
        })
        cls.contact = cls.env['liwan.customers.service']._liwan_create({
            'name': CONTACT, 'phone': '+966501230002', 'parent_id': cls.subject.id,
        })
        (cls.subject | cls.contact).company_id = cls.company

    def paid_by(self, partner):
        move = self.make_move(partner=partner, lines=[self.line(self.crm, 5), self.line(self.credit, 2)])
        self.settle(move)
        return move

    def privacy(self, user=None):
        return self.env['liwan.customers.privacy.service'].with_user(user or self.admin)

    def preview_item(self, customer):
        items = {item['key']: item for item in self.privacy()._liwan_erase_preview(customer.id)['items']}
        return items[ANNOUNCEMENT_KEY]

    def erase(self, customer, user=None):
        service = self.privacy(user)
        token = service._liwan_erase_preview(customer.id)['token']
        _logged, counts = service._liwan_erase(customer.id, token, customer.name, 'Request')
        self.env.flush_all()
        self.env.invalidate_all()
        return counts

    def stored_lines(self, announcement_ids):
        """How many announcement lines are left in the table, whatever the ORM would hide."""
        self.env.cr.execute(
            'SELECT count(*) FROM liwan_finance_paid_announcement_line WHERE announcement_id = ANY(%s)', (announcement_ids,),
        )
        return self.env.cr.fetchone()[0]

    def accounting_facts(self, move):
        return (
            move.name, move.state, move.payment_state, move.amount_total, move.amount_residual, move.commercial_partner_id,
            move.liwan_paid_announced_at, move.write_date,
            [(line.id, line.name, line.quantity, line.balance, line.reconciled, line.write_date) for line in move.line_ids],
        )

    def test_the_preview_counts_the_announcements_and_the_erase_deletes_them_with_the_reference(self):
        moves = self.paid_by(self.subject) | self.paid_by(self.contact)
        stored = self.announcements(moves).ids
        self.assertEqual((len(stored), self.stored_lines(stored)), (2, 4))
        self.assertEqual(self.announcements(moves).mapped('customer_external_ref'), [SUBJECT_REF] * 2)
        self.assertEqual(self.preview_item(self.subject), {
            'key': ANNOUNCEMENT_KEY, 'owner': 'liwan_finance', 'action': 'erase', 'count': 2, 'complete': True,
        })
        facts = [self.accounting_facts(move) for move in moves]
        events = len(self.events())
        counts = self.erase(self.subject)
        self.assertEqual(counts[ANNOUNCEMENT_KEY], 2)
        self.assertFalse(self.subject.ref)
        self.assertFalse(self.announcements(moves))
        self.assertEqual(self.stored_lines(stored), 0)
        # The invoices and their entries are as they were, and keep the mark: nothing announces them again.
        self.assertEqual([self.accounting_facts(move) for move in moves], facts)
        moves._invoice_paid_hook()
        self.assertFalse(self.announcements(moves))
        self.assertEqual(len(self.events()), events)

    def test_a_rolled_back_erase_keeps_both_the_reference_and_the_announcement(self):
        move = self.paid_by(self.subject)
        with self.assertRaises(RuntimeError), self.env.cr.savepoint():
            self.erase(self.subject)
            self.assertFalse(self.announcements(move))
            raise RuntimeError(UNDO)
        self.env.invalidate_all()
        self.assertEqual(self.subject.ref, SUBJECT_REF)
        self.assertEqual(self.announcements(move).customer_external_ref, SUBJECT_REF)

    def test_the_pull_skips_the_erased_invoice_and_pages_over_the_gap(self):
        _key, value = self.pull_key()
        kept_before, erased, kept_after = self.paid_by(self.customer), self.paid_by(self.subject), self.paid_by(self.customer)
        kept = [kept_before.id, kept_after.id]
        before = self.pull_page(value, limit=1)
        self.assertEqual((before['items'][0]['data']['invoice_id'], before['total']), (kept_before.id, 3))
        cursor = {'updated_since': before['items'][0]['announced_at'], 'after_id': kept_before.id}
        contents = {item['data']['invoice_id']: item for item in self.walk(value, 2)[0]}
        self.assertEqual(sorted(contents), sorted([*kept, erased.id]))
        self.erase(self.subject)
        for limit in (1, 2, 100):
            with self.subTest(limit=limit):
                items, totals = self.walk(value, limit)
                self.assertEqual(items, [contents[move_id] for move_id in kept])
                self.assertEqual(totals[0], 2)
        # A walk that was under way when the customer was erased continues from its cursor.
        rest = self.pull_page(value, **cursor)
        self.assertEqual(([item['data']['invoice_id'] for item in rest['items']], rest['total']), ([kept_after.id], 1))

    def test_a_cursor_on_the_erased_invoice_continues_with_the_next_one(self):
        _key, value = self.pull_key()
        erased, kept = self.paid_by(self.subject), self.paid_by(self.customer)
        last = self.pull_page(value, limit=1)['items'][0]
        self.assertEqual(last['data']['invoice_id'], erased.id)
        self.erase(self.subject)
        rest = self.pull_page(value, updated_since=last['announced_at'], after_id=erased.id)
        self.assertEqual([item['data']['invoice_id'] for item in rest['items']], [kept.id])

    def test_the_erase_of_a_contact_leaves_the_announcements_of_its_company(self):
        move = self.paid_by(self.contact)
        self.assertEqual(self.preview_item(self.contact)['count'], 0)
        self.erase(self.contact)
        self.assertEqual(self.announcements(move).customer_external_ref, SUBJECT_REF)

    def test_an_announcement_without_a_reference_goes_too(self):
        self.subject.ref = False
        move = self.paid_by(self.subject)
        self.assertEqual(self.preview_item(self.subject)['count'], 1)
        self.erase(self.subject)
        self.assertFalse(self.announcements(move))

    # --- the invoice names another party later ---------------------------------------------------------

    def other_subject(self, **values):
        party = self.env['liwan.customers.service']._liwan_create({
            'name': OTHER, 'phone': '+966501230003', 'is_company': True, 'external_ref': OTHER_REF, **values,
        })
        party.company_id = self.company
        return party

    def moved_invoice(self, party):
        """An invoice announced about ``self.subject``, then reset to draft, given to ``party`` and posted again."""
        move = self.make_move(partner=self.subject, lines=[self.line(self.crm, 1, price_unit=0)])
        self.assertEqual(self.announcements(move).customer_external_ref, SUBJECT_REF)
        move.button_draft()
        patched = self.api('PATCH', f'{INVOICES}/{move.id}', json={'partner_id': party.id})
        self.assertEqual(patched.status_code, 200, patched.text)
        self.env.invalidate_all()
        move.action_post()
        self.assertEqual((move.commercial_partner_id, move.payment_state), (party, 'paid'))
        self.assertEqual(self.announcements(move).commercial_partner_id, self.subject)
        return move

    def test_an_invoice_moved_to_another_customer_goes_with_the_one_it_was_announced_about(self):
        _key, value = self.pull_key()
        move = self.moved_invoice(self.other_subject())
        self.assertEqual(self.preview_item(self.subject)['count'], 1)
        self.erase(self.subject)
        self.assertFalse(self.announcements(move))
        self.assertEqual(self.pull_page(value), {'items': [], 'total': 0})

    def test_the_erase_of_the_customer_an_invoice_was_moved_to_leaves_the_announcement(self):
        party = self.other_subject()
        move = self.moved_invoice(party)
        self.assertEqual(self.preview_item(party)['count'], 0)
        self.erase(party)
        self.assertEqual(self.announcements(move).customer_external_ref, SUBJECT_REF)

    def test_a_customer_that_became_a_contact_takes_its_announcement_with_it(self):
        _key, value = self.pull_key()
        party = self.other_subject()
        sibling = self.env['res.partner'].create({
            'name': 'Sibling Desk', 'parent_id': party.id, 'liwan_party': True, 'company_id': self.company.id,
        })
        former = self.env['liwan.customers.service']._liwan_create({
            'name': FORMER, 'phone': '+966501230005', 'external_ref': FORMER_REF,
        })
        former.company_id = self.company
        moved, own = self.paid_by(former), self.paid_by(party)
        # A customer joins a company only without documents of its own: cancelled ones do not count, and what was announced stays.
        moved.matched_payment_ids.action_cancel()
        moved.button_cancel()
        self.env['liwan.customers.service']._liwan_update(former, {'parent_id': party.id, 'external_ref': None})
        self.assertEqual((moved.commercial_partner_id, former.commercial_partner_id), (party, party))
        # Another contact of the company, and the company's own announcement: neither is about the former customer.
        self.assertEqual(self.preview_item(sibling)['count'], 0)
        self.erase(sibling)
        self.assertEqual(self.announcements(moved).customer_external_ref, FORMER_REF)
        self.assertEqual(self.preview_item(former)['count'], 1)
        self.erase(former)
        self.assertFalse(self.announcements(moved))
        self.assertEqual([item['data']['invoice_id'] for item in self.pull_page(value)['items']], [own.id])
        self.assertEqual(self.announcements(own).customer_external_ref, OTHER_REF)

    def test_the_deletion_of_the_party_deletes_the_copy(self):
        former = self.env['res.partner'].create({'name': FORMER, 'ref': FORMER_REF, 'liwan_party': True})
        move = self.make_move(partner=former, lines=[self.line(self.crm, 1, price_unit=0)])
        stored = self.announcements(move).ids
        move.button_draft()
        move.partner_id = self.customer
        former.unlink()
        self.env.invalidate_all()
        self.assertFalse(self.announcements(move))
        self.assertEqual(self.stored_lines(stored), 0)

    def test_a_caller_without_finance_reach_is_refused_and_the_announcement_stays(self):
        move = self.paid_by(self.subject)
        with self.assertRaises(LiwanAccessRule) as caught:
            self.erase(self.subject, user=self.plain_admin)
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'erase_incomplete'))
        self.assertIn(
            {'key': DOCUMENT_KEY, 'owner': 'liwan_finance', 'reason': 'caller_cannot_reach_all_records'},
            caught.exception.details['incomplete'],
        )
        self.assertEqual(self.subject.ref, SUBJECT_REF)
        self.assertEqual(len(self.announcements(move)), 1)

    def test_the_subject_export_lists_the_stored_reference(self):
        move = self.paid_by(self.subject)
        self.subject.ref = 'NEW-REF'
        content, _filename, logged = self.privacy()._liwan_export(self.subject.id, 'Access request')
        rows = list(openpyxl.load_workbook(io.BytesIO(content))['Paid invoice announcements'].values)
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[1][1], rows[1][3]), (move.id, SUBJECT_REF))
        self.assertEqual(logged.counts[ANNOUNCEMENT_KEY], 1)

    def test_the_tenant_export_loses_the_erased_rows_and_keeps_the_others(self):
        erased, kept = self.paid_by(self.subject), self.paid_by(self.customer)
        ours = {erased.id, kept.id}

        def exported():
            datasets = datasets_by_key(self.env)
            heads, lines = datasets['finance_paid_announcements'], datasets['finance_paid_announcement_lines']
            rows = [dict(zip(heads['header'], row)) for row in rows_of(heads)]
            rows = {row['id']: (row['move_id'], row['commercial_partner_id'], row['customer_external_ref']) for row in rows if row['move_id'] in ours}
            parents = [dict(zip(lines['header'], row))['announcement_id'] for row in rows_of(lines)]
            return sorted(rows.values()), sum(parent in rows for parent in parents), set(parents) - {
                dict(zip(heads['header'], row))['id'] for row in rows_of(heads)
            }

        self.assertEqual(exported(), ([(erased.id, self.subject.id, SUBJECT_REF), (kept.id, self.customer.id, self.customer.ref)], 4, set()))
        self.erase(self.subject)
        self.assertEqual(exported(), ([(kept.id, self.customer.id, self.customer.ref)], 2, set()))
