# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A contact leaves its customer: the documents booked on that customer stay with it (``res.partner._liwan_contacts_left``)."""
import re
from datetime import date
from unittest.mock import patch

from lxml import etree
from psycopg2.errors import SerializationFailure

from odoo import SUPERUSER_ID, Command, api, sql_db
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from .common import MANAGER_LOGIN, MANAGER_PASSWORD
from .write_common import INVOICES, PARTNERS, PASSWORD
from .zatca_common import BUYER_VAT, LiwanZatcaCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

SETTINGS = '/api/v1/finance/settings'
CUSTOMERS = '/api/v1/customers'
MOVER = 'contact_mover'
OTHER_VAT = '399999999700003'
REMINDER_DAY = date(2026, 11, 20)
# What a document that stays with its customer changes: who it is addressed to, and the stamps of that write.
ADDRESS_COLUMNS = {'partner_id', 'partner_shipping_id', 'invoice_partner_display_name', 'write_uid', 'write_date'}
DRAFT_STAMP = {'liwan_control_revision'}
STOCK_FIXED = (
    'Stock Odoo now takes the ZATCA buyer from the customer the invoice was booked on. Check that the PDF and the payment '
    'reminders do too, then delete the workaround: ResPartner._liwan_contacts_left in liwan_finance/models/res_partner.py, '
    'this file, the README paragraph "A contact that leaves its customer" and row 4 of docs/odoo-update-assessment.md, section 9.'
)


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceContactMoves(LiwanZatcaCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        address = {
            'country_id': cls.b2b_buyer.country_id.id, 'state_id': cls.b2b_buyer.state_id.id,
            'city': 'Riyadh', 'zip': '12222', 'street': 'Olaya St',
        }
        cls.customer = cls.b2b_buyer
        # Without building numbers: with them, stock copies the empty address of a new contact up to its company.
        cls.customer.write({
            'name': 'AlphaCo', 'email': 'accounts@alpha.example',
            'l10n_sa_edi_building_number': False, 'l10n_sa_edi_plot_identification': False,
        })
        cls.new_customer = cls.env['res.partner'].create({
            **address, 'name': 'BetaCo', 'company_type': 'company', 'liwan_party': True, 'vat': OTHER_VAT,
            'email': 'accounts@beta.example', 'city': 'Jeddah', 'street': 'Beta St',
            'l10n_sa_edi_additional_identification_scheme': 'CRN', 'l10n_sa_edi_additional_identification_number': '4030010000',
        })
        cls.contact, cls.colleague = cls.env['res.partner'].create([{
            'name': name, 'company_type': 'person', 'liwan_party': True, 'parent_id': cls.customer.id, 'type': 'contact',
            'email': f'{name.lower()}@people.example',
        } for name in ('Charlie', 'Dana')])
        cls.plain_journal = cls.env['account.journal'].create({
            'name': 'Plain sales', 'code': 'PLS', 'type': 'sale', 'company_id': cls.company.id,
        })
        cls.plain_journal.edi_format_ids = [Command.unlink(cls.env.ref('l10n_sa_edi.edi_sa_zatca').id)]
        cls.booked_terms, cls.later_terms = cls.env['account.payment.term'].create([
            {'name': 'Booked', 'line_ids': [
                Command.create({'value': 'percent', 'value_amount': 30, 'nb_days': 0}),
                Command.create({'value': 'percent', 'value_amount': 70, 'nb_days': 30}),
            ]},
            {'name': 'Later', 'line_ids': [Command.create({'value': 'percent', 'value_amount': 100, 'nb_days': 77})]},
        ])
        # Moves contacts between customers and holds no finance right.
        cls.user_with(MOVER, ['customers.read', 'customers.manage'])

    # --- helpers ---------------------------------------------------------------------------------------

    def document(self, move_type='out_invoice', partner=None, company=None, post=True, **values):
        company = company or self.company
        sale = move_type.startswith('out')
        if sale and company == self.company:
            values.setdefault('journal_id', self.plain_journal.id)
        tax = self._tax(company, 'sale' if sale else 'purchase')
        move = self.env['account.move'].with_company(company).create({
            'move_type': move_type, 'partner_id': (partner or self.contact).id, 'invoice_date': '2026-10-18',
            'invoice_payment_term_id': self.booked_terms.id,
            'invoice_line_ids': [Command.create({
                'name': 'Consulting', 'quantity': 3, 'price_unit': 333.33, 'discount': 5, 'tax_ids': [Command.set(tax.ids)],
            })],
            **values,
        })
        if post:
            move.action_post()
        return move

    def pay(self, move, **values):
        self.env['account.payment.register'].with_context(active_model='account.move', active_ids=move.ids).create({
            'payment_date': '2026-11-01', 'journal_id': self.bank.id, **values,
        }).action_create_payments()

    def change_customer_defaults(self, position=True):
        """Every default stock would derive a document from again is now another one; a draft whose customer has another
        fiscal ``position`` than its own is refused at saving and posting, moved contact or not."""
        for company in (self.company, self.other_company):
            self.customer.with_company(company).write({
                'property_payment_term_id': self.later_terms.id, 'property_supplier_payment_term_id': self.later_terms.id,
            })
        if position:
            self.customer.with_company(self.company).property_account_position_id = self.env['account.fiscal.position'].create({
                'name': 'Later position', 'company_id': self.company.id,
            })
        self.customer.with_company(self.company).write({
            'user_id': self.manager.id,
            'property_inbound_payment_method_line_id': self.bank.inbound_payment_method_line_ids[:1].id,
        })
        self.env['res.partner.bank'].create({'acc_number': 'SA4420000001234567891234', 'partner_id': self.customer.id})
        self.company.invoice_terms = '<p>later terms</p>'

    def move_contact(self, parent, partner=None):
        """The contact moves as a person without finance rights saves it; ``parent`` None makes it independent."""
        self.authenticate(MOVER, PASSWORD)
        result = self.api('PATCH', f'{CUSTOMERS}/{(partner or self.contact).id}', json={'parent_id': parent and parent.id})
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        self.env.invalidate_all()
        return result

    def assertMoved(self, parent):  # noqa: N802
        result = self.move_contact(parent)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(self.contact.parent_id, parent or self.env['res.partner'])

    def rows(self):
        """Every stored column of every ledger row in the database."""
        self.env.flush_all()
        found = {}
        for table in ('account_move', 'account_move_line', 'account_partial_reconcile', 'account_payment', 'account_edi_document'):
            self.env.cr.execute(f'SELECT id, to_jsonb(row) FROM {table} row')
            found.update({(table, row_id): data for row_id, data in self.env.cr.fetchall()})
        return found

    def changed_columns(self, before):
        """``{(table, id): columns}`` that differ from ``before``."""
        after = self.rows()
        self.assertEqual(before.keys(), after.keys())
        return {
            key: {name for name, value in data.items() if after[key][name] != value}
            for key, data in before.items() if after[key] != data
        }

    def assertStays(self, move):  # noqa: N802
        self.assertEqual((move.partner_id, move.commercial_partner_id), (self.customer, self.customer))
        self.assertEqual(move.partner_shipping_id, self.customer if move.is_sale_document(include_receipts=True) else move.partner_shipping_id)
        self.assertEqual(move.invoice_partner_display_name, 'AlphaCo')
        self.assertLessEqual(move.line_ids.partner_id, self.customer)

    def buyer(self, move):
        """The buyer names and VAT numbers of the ZATCA document of ``move``, built now."""
        self.env.invalidate_all()
        xml = self.env.ref('l10n_sa_edi.edi_sa_zatca')._l10n_sa_generate_zatca_template(move)
        party = etree.fromstring(xml if isinstance(xml, bytes) else xml.encode()).xpath('//*[local-name()="AccountingCustomerParty"]')[0]
        return tuple(
            {node.text for node in party.xpath(f'.//*[local-name()="{tag}"]')} for tag in ('RegistrationName', 'CompanyID')
        )

    def printed(self, move):
        self.env.invalidate_all()
        html = self.env['ir.actions.report'].with_company(self.company)._render_qweb_html('account.account_invoices', move.ids)[0]
        return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', html.decode()))

    def enable_reminders(self):
        self.env['ir.config_parameter'].set_param('mail.default.from', 'no-reply@liwanos.example')
        settings = self.env['liwan.finance.settings'].search([('company_id', '=', self.company.id)])
        settings.write({'payment_reminders_enabled': True})
        settings.payment_reminder_step_ids.unlink()
        settings.write({'payment_reminder_step_ids': [Command.create({'offset_days': 0})]})

    def remind(self, move):
        """The addresses of the reminders of ``move`` after a daily run, with their states."""
        reminders = self.env['liwan.finance.payment.reminder']
        with patch.object(type(reminders), '_liwan_today', lambda _self, _company: REMINDER_DAY), \
                patch.object(type(self.env['ir.cron']), '_commit_progress', return_value=float('inf')):
            reminders._liwan_run_payment_reminders()
        return self.reminders_of(move)

    def reminders_of(self, move):
        return [(mail.email_to, mail.state) for mail in self.env['mail.mail'].search([
            ('model', '=', 'account.move'), ('res_id', '=', move.id), ('liwan_kind', '=', 'finance.payment_reminder'),
        ])]

    # --- the ledger ------------------------------------------------------------------------------------

    def test_posted_documents_change_only_their_address(self):
        unpaid = self.document()
        paid = self.document()
        self.pay(paid, amount=paid.amount_total)
        part_paid = self.document()
        self.pay(part_paid, amount=100)
        credited = self.document()
        credit_note = credited._reverse_moves(
            [{'l10n_sa_reason': 'BR-KSA-17-reason-1', 'invoice_date': '2026-10-20', 'date': '2026-10-20'}], cancel=True)
        bill = self.document('in_invoice', ref='BILL-1')
        paid_bill = self.document('in_invoice', ref='BILL-2')
        self.pay(paid_bill, amount=paid_bill.amount_total)
        others = self.document('in_refund', ref='BILL-3') | self.document('out_receipt') | self.document(company=self.other_company)
        moves = unpaid | paid | part_paid | credited | credit_note | bill | paid_bill | others
        self.assertEqual(
            [move.payment_state for move in (unpaid, paid, part_paid, credited)], ['not_paid', 'paid', 'partial', 'reversed'])
        self.change_customer_defaults()
        before = self.rows()
        self.assertMoved(self.new_customer)
        changed = self.changed_columns(before)
        self.assertEqual(set(changed), {('account_move', move.id) for move in moves})
        self.assertLessEqual(set().union(*changed.values()), ADDRESS_COLUMNS)
        for move in moves:
            self.assertStays(move)

    def test_notes_made_later_from_an_old_invoice_belong_to_the_former_customer(self):
        invoice = self.document()
        self.assertMoved(self.new_customer)
        for kind, move_type in (('credit-note', 'out_refund'), ('debit-note', 'out_invoice')):
            with self.subTest(kind=kind):
                body = {'reason': 'Correction', 'date': '2026-10-20', **({'copy_lines': True} if kind == 'debit-note' else {})}
                made = self.api('POST', f'{INVOICES}/{invoice.id}/{kind}', json=body)
                self.assertEqual(made.status_code, 201, made.text)
                posted = self.post_invoice(made.json()['id'])
                self.assertEqual((posted['state'], posted['partner']['id']), ('posted', self.customer.id))
                self.env.invalidate_all()
                note = self.env['account.move'].browse(posted['id'])
                self.assertEqual((note.move_type, note.reversed_entry_id | note.debit_origin_id), (move_type, invoice))
                self.assertStays(note)
                self.assertEqual(note.line_ids.partner_id, self.customer)

    def test_a_contact_that_becomes_independent_leaves_its_documents(self):
        invoice, draft = self.document(), self.document(post=False)
        self.change_customer_defaults()
        before = self.rows()
        self.assertMoved(None)
        self.assertEqual(self.contact.commercial_partner_id, self.contact)
        changed = self.changed_columns(before)
        self.assertEqual(set(changed), {('account_move', invoice.id), ('account_move', draft.id)})
        self.assertLessEqual(changed['account_move', invoice.id], ADDRESS_COLUMNS)
        self.assertLessEqual(changed['account_move', draft.id], ADDRESS_COLUMNS | DRAFT_STAMP)
        self.assertStays(invoice)
        self.assertStays(draft)

    def test_a_follower_the_writer_cannot_see_leaves_its_documents(self):
        follower = self.env['res.partner'].create({
            'name': 'Farid', 'company_type': 'person', 'liwan_party': True, 'parent_id': self.contact.id, 'type': 'other',
            'company_id': self.other_company.id,
        })
        self.assertEqual(follower.commercial_partner_id, self.customer)
        mover = self.env['res.users'].search([('login', '=', MOVER)])
        self.assertFalse(self.env['res.partner'].with_user(mover).search([('id', '=', follower.id)]))
        invoice = self.document(partner=follower, company=self.other_company)
        self.assertMoved(self.new_customer)
        self.assertEqual(follower.commercial_partner_id, self.new_customer)
        self.assertStays(invoice)

    def test_a_shipping_address_other_than_the_contact_is_kept(self):
        site = self.env['res.partner'].create({
            'name': 'Site', 'type': 'delivery', 'liwan_party': True, 'parent_id': self.customer.id, 'city': 'Abha',
            'country_id': self.customer.country_id.id,
        })
        invoice = self.document(partner_shipping_id=site.id)
        self.assertMoved(self.new_customer)
        self.assertEqual((invoice.partner_id, invoice.partner_shipping_id), (self.customer, site))

    def join_before_the_refusal(self, customer, company):
        """``customer`` becomes a contact of ``company`` with its documents, as data written before the refusal may hold it."""
        with patch.object(type(customer), '_liwan_owns_documents', lambda _self: False):
            customer.write({'is_company': False, 'parent_id': company.id})

    def join_group(self, moves):
        """The customer becomes a contact of a new company: stock re-books the items of ``moves``, documents of its contact,
        on that company, and not their header."""
        group = self.env['res.partner'].create({
            'name': 'ZetaCo', 'company_type': 'company', 'liwan_party': True, 'country_id': self.customer.country_id.id,
        })
        (self.customer | self.new_customer).vat = False  # stock joins only parties of one VAT number
        self.join_before_the_refusal(self.customer, group)
        self.assertEqual(self.contact.commercial_partner_id, group)
        self.assertEqual((moves.commercial_partner_id, moves.line_ids.partner_id), (self.customer, group))
        return group

    def assertBookedOn(self, moves, customer):  # noqa: N802
        for move in moves:
            self.assertEqual((move.partner_id, move.partner_shipping_id), (customer, customer))
            self.assertEqual((move.commercial_partner_id, move.line_ids.partner_id), (customer, customer))
            self.assertEqual(move.commercial_partner_id, move.partner_id.commercial_partner_id)

    def test_a_former_customer_that_became_a_contact_itself_leaves_the_documents_to_its_company(self):
        invoice, draft = self.document(), self.document(post=False)
        group = self.join_group(invoice | draft)
        before = self.rows()
        self.assertMoved(self.new_customer)
        changed = self.changed_columns(before)
        self.assertEqual(set(changed), {('account_move', invoice.id), ('account_move', draft.id)})
        self.assertLessEqual(set().union(*changed.values()), ADDRESS_COLUMNS | DRAFT_STAMP | {'commercial_partner_id'})
        self.assertBookedOn(invoice | draft, group)
        self.assertEqual(self.buyer(invoice)[0], {'ZetaCo'})

    def test_a_customer_that_joined_a_company_and_left_it_leaves_the_documents_there(self):
        invoice, draft = self.document(), self.document(post=False)
        group = self.join_group(invoice | draft)
        self.customer.write({'is_company': True, 'parent_id': False})
        self.assertEqual(self.contact.commercial_partner_id, self.customer)
        self.assertBookedOn(invoice | draft, group)
        before = self.rows()
        self.assertMoved(self.new_customer)
        self.assertLessEqual(set().union(*self.changed_columns(before).values()), {'write_uid', 'write_date'})
        self.assertBookedOn(invoice | draft, group)

    def test_a_delivery_address_that_left_becomes_the_customer(self):
        own = self.document(partner=self.customer, partner_shipping_id=self.contact.id)
        of_colleague = self.document(partner=self.colleague, partner_shipping_id=self.contact.id)
        draft = self.document(partner=self.customer, partner_shipping_id=self.contact.id, post=False)
        other = self.env['res.partner'].create({
            'name': 'GammaCo', 'company_type': 'company', 'liwan_party': True, 'country_id': self.customer.country_id.id,
        })
        foreign = self.document(partner=other, partner_shipping_id=self.contact.id)
        self.change_customer_defaults()
        before = self.rows()
        self.assertMoved(self.new_customer)
        changed = self.changed_columns(before)
        stamps = {'write_uid', 'write_date'}
        for move in (own, of_colleague, draft):
            self.assertEqual(changed['account_move', move.id] - stamps - DRAFT_STAMP, {'partner_shipping_id'})
            self.assertEqual(move.partner_shipping_id, self.customer)
        self.assertEqual((own.partner_id, of_colleague.partner_id, draft.partner_id), (self.customer, self.colleague, self.customer))
        self.assertLessEqual(changed.get(('account_move', foreign.id), set()), stamps)
        self.assertEqual(foreign.partner_shipping_id, self.contact)

    def test_other_documents_are_untouched(self):
        for partner in (self.colleague, self.customer, self.new_customer):
            self.document(partner=partner)
        entry = self.env['account.move'].create({
            'move_type': 'entry', 'journal_id': self._journal(self.company, 'general').id, 'partner_id': self.contact.id,
        })
        before = self.rows()
        self.assertMoved(self.new_customer)
        changed = self.changed_columns(before)
        # Stock itself shows the entry of the contact under the new name of the contact ("BetaCo, Charlie").
        self.assertLessEqual(changed.pop(('account_move', entry.id), set()), ADDRESS_COLUMNS - {'partner_id'})
        self.assertLessEqual(set().union(*changed.values()), {'write_uid', 'write_date'})

    # --- a customer that would become a contact -----------------------------------------------------------

    def party(self, name, **values):
        """A party without a VAT number: stock joins only parties of one VAT number."""
        return self.env['res.partner'].create({'name': name, 'company_type': 'person', 'liwan_party': True, **values})

    def payment(self, partner, post=True):
        payment = self.env['account.payment'].create({
            'payment_type': 'inbound', 'partner_type': 'customer', 'partner_id': partner.id, 'amount': 40.0,
            'journal_id': self.bank.id,
        })
        if post:
            payment.action_post()
        return payment

    def entry(self, partner, cancel=False):
        """A posted opening balance of 1,000 that ``partner`` owes, or a cancelled one."""
        receivable = partner.with_company(self.company).property_account_receivable_id
        entry = self.env['account.move'].create({
            'move_type': 'entry', 'journal_id': self._journal(self.company, 'general').id, 'line_ids': [
                Command.create({'account_id': receivable.id, 'partner_id': partner.id, 'debit': 1000.0}),
                Command.create({'account_id': self.bank.default_account_id.id, 'credit': 1000.0}),
            ],
        })
        entry.action_post()
        if cancel:
            entry.button_draft()
            entry.button_cancel()
        return entry

    def statement_line(self, partner):
        return self.env['account.bank.statement.line'].create({
            'journal_id': self.bank.id, 'date': '2026-11-01', 'payment_ref': 'Transfer', 'amount': 40.0, 'partner_id': partner.id,
        })

    def test_a_customer_with_documents_never_becomes_a_contact(self):
        mover = self.env['res.users'].search([('login', '=', MOVER)])
        self.assertNotIn(self.other_company, mover.company_ids)
        self.assertFalse(mover.has_group('account.group_account_readonly'))
        company = self.new_customer  # it has a VAT number, over which stock would refuse with a message of its own
        kinds = {
            'draft invoice': lambda partner: self.document(partner=partner, post=False),
            'posted invoice': lambda partner: self.document(partner=partner),
            'draft credit note': lambda partner: self.document('out_refund', partner=partner, post=False),
            'vendor bill': lambda partner: self.document('in_invoice', partner=partner, ref='JOIN-1'),
            'vendor credit note': lambda partner: self.document('in_refund', partner=partner, ref='JOIN-2'),
            'receipt': lambda partner: self.document('out_receipt', partner=partner),
            'draft payment': lambda partner: self.payment(partner, post=False),
            'posted payment': self.payment,
            'invoice of its contact': lambda partner: self.document(partner=self.party('Below', parent_id=partner.id)),
            'payment of its archived contact': lambda partner: self.payment(self.party('Gone', parent_id=partner.id, active=False)),
            'journal entry': self.entry,
            'journal entry of its contact': lambda partner: self.entry(self.party('Below', parent_id=partner.id)),
            'bank statement line': self.statement_line,
            'invoice of another company': lambda partner: self.document(partner=partner, company=self.other_company),
        }
        for kind, make in kinds.items():
            with self.subTest(kind=kind):
                person = self.party('Erin')
                make(person)
                before = self.rows()
                refused = self.move_contact(company, person)
                self.assertRefused(refused, 422, 'customer_has_documents')
                self.assertEqual(set(refused.json()), {'code', 'message'})
                self.assertEqual((person.commercial_partner_id, self.changed_columns(before)), (person, {}))

    def test_a_customer_without_documents_becomes_a_contact(self):
        company = self.party('GammaCo', company_type='company')
        kinds = {
            'none': lambda partner: None,
            'cancelled invoice': lambda partner: self.document(partner=partner).button_cancel(),
            'cancelled draft': lambda partner: self.document(partner=partner, post=False).button_cancel(),
            'cancelled payment': lambda partner: self.payment(partner).action_cancel(),
            'cancelled journal entry': lambda partner: self.entry(partner, cancel=True),
            'a delivery of another customer': lambda partner: self.document(
                partner=self.customer, partner_shipping_id=partner.id, post=False,
            ),
        }
        for kind, make in kinds.items():
            with self.subTest(kind=kind):
                person = self.party('Erin')
                make(person)
                joined = self.move_contact(company, person)
                self.assertEqual((joined.status_code, person.commercial_partner_id), (200, company), joined.text)

    def test_a_company_with_documents_under_a_parent_stays_a_company(self):
        parent = self.party('GammaCo', company_type='company')
        division, empty = (self.party(name, company_type='company', parent_id=parent.id) for name in ('Division', 'Empty division'))
        self.document('in_invoice', partner=division, ref='JOIN-3')
        for route in (PARTNERS, CUSTOMERS):
            with self.subTest(route=route):
                self.authenticate(MANAGER_LOGIN if route == PARTNERS else MOVER, MANAGER_PASSWORD if route == PARTNERS else PASSWORD)
                refused = self.api('PATCH', f'{route}/{division.id}', json={'is_company': False})
                self.assertRefused(refused, 422, 'customer_has_documents')
                self.env.invalidate_all()
                self.assertEqual((division.is_company, division.commercial_partner_id), (True, division))
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        accepted = self.api('PATCH', f'{PARTNERS}/{empty.id}', json={'is_company': False})
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.env.invalidate_all()
        self.assertEqual(empty.commercial_partner_id, parent)

    def test_the_company_that_holds_the_documents_of_a_former_contact_owns_them(self):
        """Joined before the refusal and detached: the header or the payer still names the customer, the items the company."""
        parent = self.party('GammaCo', company_type='company')
        for kind, make in (('invoice', self.document), ('payment', self.payment)):
            with self.subTest(kind=kind):
                holder, person = self.party('ZetaCo', company_type='company'), self.party('Erin')
                payer = self.party('Below', parent_id=person.id) if kind == 'invoice' else person
                made = make(partner=payer)
                self.join_before_the_refusal(person, holder)
                if kind == 'payment':
                    person.parent_id = False
                    self.assertEqual((made.partner_id, made.move_id.line_ids.partner_id), (person, holder))
                else:
                    self.assertEqual((made.commercial_partner_id, made.line_ids.partner_id), (person, holder))
                with self.assertRaises(LiwanAccessRule) as refused:
                    holder.write({'is_company': False, 'parent_id': parent.id})
                self.assertEqual(refused.exception.code, 'customer_has_documents')

    # --- drafts ----------------------------------------------------------------------------------------

    def test_a_draft_stays_and_can_be_saved_and_posted(self):
        draft = self.document(post=False)
        url = f'{INVOICES}/{draft.id}'
        total, position = draft.amount_total, draft.fiscal_position_id
        self.change_customer_defaults(position=False)
        self.assertMoved(self.new_customer)
        self.assertStays(draft)
        shown = self.api('GET', url).json()
        self.assertEqual(shown['partner']['id'], self.customer.id)
        saved = self.api('PATCH', url, json={'partner_id': shown['partner']['id'], 'ref': 'PO-7', 'invoice_date': '2026-10-18'})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.env.invalidate_all()
        self.assertStays(draft)
        self.assertEqual((draft.ref, draft.amount_total, draft.invoice_payment_term_id), ('PO-7', total, self.booked_terms))
        self.assertEqual(draft.fiscal_position_id, position)
        draft.action_post()
        self.assertEqual(draft.line_ids.partner_id, self.customer)

    def test_saving_a_draft_does_not_write_an_unchanged_customer(self):
        draft = self.document(post=False)
        with patch.object(type(self.env['res.partner']), '_liwan_contacts_left', lambda _self, _former: None):
            self.assertMoved(self.new_customer)
        saved = self.api('PATCH', f'{INVOICES}/{draft.id}', json={'partner_id': self.contact.id, 'ref': 'PO-8'})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.env.invalidate_all()
        self.assertEqual((draft.ref, draft.commercial_partner_id), ('PO-8', self.customer))
        # Another customer picked by a person is written.
        saved = self.api('PATCH', f'{INVOICES}/{draft.id}', json={'partner_id': self.new_customer.id})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.env.invalidate_all()
        self.assertEqual((draft.partner_id, draft.commercial_partner_id), (self.new_customer, self.new_customer))

    def configure_approvals(self):
        def settings(**changes):
            revision = self.api('GET', SETTINGS).json()['revision']
            result = self.api('PATCH', SETTINGS, json={'revision': revision, **changes})
            self.assertEqual(result.status_code, 200, result.text)
            return result.json()['revision']

        revision = settings(modules={'approvals': True})
        made = self.api('POST', '/api/v1/finance/approval-processes/customer_invoice/default', json={'revision': revision})
        self.assertEqual(made.status_code, 201, made.text)
        self.user_with('contact_move_reviewer', ['finance.invoices.read', 'finance.approvals.review'])
        settings(policy={'customer_invoice': {'approval': 'always', 'segregation': 'off'}})

    def test_a_draft_under_approval_refuses_the_move_by_name(self):
        self.configure_approvals()
        numbered = self.document(post=False)
        numbered.write({'name': 'PLS/2026/00077', 'ref': 'PRIVATE-REFERENCE'})
        unnumbered = self.document(post=False, ref='PRIVATE-REFERENCE')
        free = self.document(post=False)
        for draft in (numbered, unnumbered):
            flow = f'{INVOICES}/{draft.id}/approval'
            revision = self.api('GET', flow).json()['document_revision']
            sent = self.api('POST', f'{flow}/submit', json={'document_revision': revision})
            self.assertEqual(sent.status_code, 201, sent.text)
        self.env.invalidate_all()
        free.name = False
        self.assertFalse(unnumbered.name)
        result = self.move_contact(self.new_customer)
        self.assertRefused(result, 422, 'approval_frozen')
        self.assertEqual(set(result.json()), {'code', 'message'})
        message = result.json()['message']
        self.assertIn('Draft Invoice PLS/2026/00077', message)
        self.assertIn(f'Draft Invoice #{unnumbered.id}', message)
        self.assertNotIn(f'#{free.id}', message)
        self.assertNotIn('PRIVATE-REFERENCE', message)
        self.assertEqual(self.contact.parent_id, self.customer)
        self.assertEqual((numbered | unnumbered | free).partner_id, self.contact)

    # --- ZATCA and the printed invoice -------------------------------------------------------------------

    def test_zatca_and_the_pdf_name_the_former_customer(self):
        self.onboarded_journal()
        sent, waiting = (self.env['account.move'].browse(self.sale_invoice(self.contact)['id']) for _index in range(2))
        self.assertEqual(self.submit({'id': sent.id}).status_code, 200)
        self.env.invalidate_all()
        self.assertEqual((sent | waiting).edi_document_ids.mapped('state'), ['sent', 'to_send'])
        for parent in (self.new_customer, None):
            with self.subTest(parent=parent and parent.name):
                before = self.rows()
                self.assertMoved(parent)
                self.assertLessEqual(set().union(*self.changed_columns(before).values(), set()), ADDRESS_COLUMNS)
                self.assertEqual(self.buyer(waiting), ({'AlphaCo'}, {BUYER_VAT}))
                self.assertFalse((sent | waiting).filtered(lambda move: move._l10n_sa_is_simplified()))
                for move in (sent, waiting):
                    page = self.printed(move)
                    self.assertIn('AlphaCo', page)
                    self.assertIn(BUYER_VAT, page)
                    for foreign in ('Charlie', 'BetaCo', OTHER_VAT, 'Beta St'):
                        self.assertNotIn(foreign, page)
        self.zatca.calls.clear()
        self.assertEqual(self.submit({'id': waiting.id}).status_code, 200)
        self.assertEqual(self.zatca.endpoints(), ['invoices/clearance/single'])
        self.env.invalidate_all()
        self.assertEqual(waiting.edi_document_ids.state, 'sent')

    def test_a_running_zatca_operation_refuses_the_move(self):
        company_class = type(self.company)
        self.document()
        with patch.object(company_class, '_liwan_try_lock_zatca', return_value=False) as lock:
            self.assertMoved(self.new_customer)
            lock.assert_not_called()  # no ZATCA document is written
        self.assertMoved(self.customer)
        self.onboarded_journal()
        waiting = self.env['account.move'].browse(self.sale_invoice(self.contact)['id'])
        with patch.object(company_class, '_liwan_try_lock_zatca', autospec=True, return_value=False) as lock:
            self.assertRefused(self.move_contact(self.new_customer), 409, 'zatca_environment_busy')
            self.assertEqual([call.args[0] for call in lock.call_args_list], [self.company])
        self.assertEqual((self.contact.parent_id, waiting.partner_id), (self.customer, self.contact))
        self.assertMoved(self.new_customer)
        self.assertStays(waiting)

    def test_canary_stock_still_names_the_present_company(self):
        """Without the hook, stock builds the ZATCA document of A's invoice in the name of B. Fails once stock is fixed."""
        self.onboarded_journal()
        waiting = self.env['account.move'].browse(self.sale_invoice(self.contact)['id'])
        with patch.object(type(self.env['res.partner']), '_liwan_contacts_left', lambda _self, _former: None):
            self.assertMoved(self.new_customer)
        self.assertEqual((waiting.partner_id, waiting.commercial_partner_id), (self.contact, self.customer))
        self.assertEqual(self.buyer(waiting), ({'BetaCo'}, {OTHER_VAT}), STOCK_FIXED)

    # --- payment reminders -----------------------------------------------------------------------------

    def test_the_reminder_goes_to_the_former_customer(self):
        self.enable_reminders()
        invoice = self.document(invoice_payment_term_id=False, invoice_date_due=REMINDER_DAY)
        self.assertMoved(self.new_customer)
        self.assertEqual(self.remind(invoice), [('accounts@alpha.example', 'outgoing')])

    def test_no_reminder_leaves_when_the_former_customer_has_no_email(self):
        self.enable_reminders()
        invoice = self.document(invoice_payment_term_id=False, invoice_date_due=REMINDER_DAY)
        self.customer.email = False
        self.assertMoved(self.new_customer)
        self.assertEqual(self.remind(invoice), [])
        shown = self.api('GET', f'{INVOICES}/{invoice.id}').json()
        self.assertEqual((shown['partner']['id'], shown['reminder_email_missing']), (self.customer.id, True))
        self.customer.email = 'new@alpha.example'
        self.assertEqual(self.remind(invoice), [('new@alpha.example', 'outgoing')])

    def test_a_queued_reminder_to_the_contact_goes_to_the_former_customer_instead(self):
        self.enable_reminders()
        invoice = self.document(invoice_payment_term_id=False, invoice_date_due=REMINDER_DAY)
        self.assertEqual(self.remind(invoice), [('charlie@people.example', 'outgoing')])
        self.assertMoved(self.new_customer)
        self.assertEqual(self.reminders_of(invoice), [('charlie@people.example', 'cancel')])
        self.assertEqual(set(self.remind(invoice)), {('charlie@people.example', 'cancel'), ('accounts@alpha.example', 'outgoing')})
        self.assertEqual(len(self.remind(invoice)), 2)

    def test_a_reminder_that_left_is_not_sent_again(self):
        self.enable_reminders()
        invoice = self.document(invoice_payment_term_id=False, invoice_date_due=REMINDER_DAY)
        self.remind(invoice)
        self.env['mail.mail'].search([('model', '=', 'account.move'), ('res_id', '=', invoice.id)]).state = 'sent'
        self.assertMoved(self.new_customer)
        self.assertEqual(self.remind(invoice), [('charlie@people.example', 'sent')])

    # --- the mail of the document ------------------------------------------------------------------------

    def invoice_mails(self, move):
        return [(mail.email_to, mail.state) for mail in self.env['mail.mail'].search([
            ('model', '=', 'account.move'), ('res_id', '=', move.id), ('liwan_kind', '=', 'payments.invoice'),
        ], order='id')]

    def test_a_waiting_invoice_mail_to_the_contact_goes_to_the_former_customer_instead(self):
        self.env['ir.config_parameter'].set_param('mail.default.from', 'no-reply@liwanos.example')
        self.patch(type(self.env['ir.actions.report']), '_render_qweb_pdf', lambda *_args, **_kwargs: (b'%PDF-1.4', 'pdf'))
        waiting, left = self.document(), self.document()
        outcomes = (waiting | left)._liwan_mail_to_customer()
        self.assertEqual({outcome.code for outcome in outcomes.values()}, {'queued'})
        self.env['mail.mail'].search([('model', '=', 'account.move'), ('res_id', '=', left.id)]).state = 'sent'
        self.assertMoved(self.new_customer)
        self.assertEqual((self.invoice_mails(waiting), waiting.is_move_sent), ([('charlie@people.example', 'cancel')], False))
        self.assertEqual((self.invoice_mails(left), left.is_move_sent), ([('charlie@people.example', 'sent')], True))
        self.assertEqual(waiting._liwan_mail_to_customer()[waiting.id].code, 'queued')
        self.assertEqual(
            self.invoice_mails(waiting), [('charlie@people.example', 'cancel'), ('accounts@alpha.example', 'outgoing')],
        )


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceContactMoveZatcaRace(TransactionCase):
    """The fence of a contact move against a ZATCA send, between real database transactions. It uses the committed stock
    company, of which it changes only the write stamp."""

    def company_in(self, cursor):
        return api.Environment(cursor, SUPERUSER_ID, {})['res.company'].browse(self.env.ref('base.main_company').id)

    def test_a_sender_older_than_the_move_fails_before_it_sends(self):
        connection = sql_db.db_connect(self.env.cr.dbname)
        with connection.cursor() as sender:
            sender.execute('SELECT id FROM res_company')  # the snapshot of the sender
            with connection.cursor() as mover:
                company = self.company_in(mover)
                company.env['res.partner']._liwan_hold_zatca_sends(company)
                mover.commit()
            with self.assertRaises(SerializationFailure), mute_logger('odoo.sql_db'):
                self.company_in(sender)._liwan_try_lock_zatca()
            sender.rollback()
            self.assertTrue(self.company_in(sender)._liwan_try_lock_zatca())

    def test_a_move_during_a_send_is_refused(self):
        connection = sql_db.db_connect(self.env.cr.dbname)
        with connection.cursor() as sender, connection.cursor() as mover:
            self.assertTrue(self.company_in(sender)._liwan_try_lock_zatca())
            company = self.company_in(mover)
            with self.assertRaises(LiwanAccessRule) as refused:
                company.env['res.partner']._liwan_hold_zatca_sends(company)
            self.assertEqual((refused.exception.status, refused.exception.code), (409, 'zatca_environment_busy'))
