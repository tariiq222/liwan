# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Sealed models: records about a customer the law requires to keep, whose existence an erase and an export never tell.

No application is among the dependencies of this addon, so no sealed model exists here and two stock models stand for one:
a channel membership (a many2one link) and a server action (a many2many link). Each holds a text of its own and is covered
by no hook. ``PrivacyRequestCase`` takes both off the list of models without customer data, so without the declaration a
record of either refuses an erase as any uncovered record does, and counts their addons as owners of sealed models.
"""
import io
import json

import openpyxl

from odoo import Command
from odoo.tests import tagged

from odoo.addons.liwan_api.models.tenant_export_archive import OWNER_MODULE_PREFIXES
from odoo.addons.liwan_customers.models import privacy_hooks, privacy_service
from odoo.addons.liwan_customers.tests.common import CustomersCase
from odoo.addons.liwan_customers.tests.test_customers_privacy import ADMIN, url

KEPT_MODEL = 'discuss.channel.member'
KEPT_MANY_MODEL = 'ir.actions.server'
KEPT_TEXT = 'KEPTMARK-7731'
REASON = 'Customer request'
SEALED_KEY = privacy_hooks.RECORDS_KEPT_BY_LAW


class PrivacyRequestCase(CustomersCase):
    """``CustomersCase`` plus two customers alike in everything but one record of ``KEPT_MODEL`` about the first."""

    def setUp(self):
        super().setUp()
        self.take_off_the_no_data_list(KEPT_MODEL, KEPT_MANY_MODEL)
        self.patch(privacy_service, 'OWNER_MODULE_PREFIXES', (*OWNER_MODULE_PREFIXES, 'base', 'mail'))
        # The caller of an erase cannot see the kept records.
        self.hiding = self.env['ir.rule'].create([{
            'name': 'privacy test: hide all', 'model_id': self.env['ir.model']._get_id(name),
            'domain_force': '[(0, "=", 1)]',
        } for name in (KEPT_MODEL, KEPT_MANY_MODEL)])
        self.service = self.env['liwan.customers.privacy.service'].with_user(self.root_admin)

    def take_off_the_no_data_list(self, *names):
        self.patch(privacy_service, 'NO_CUSTOMER_DATA', tuple(
            name for name in privacy_service.NO_CUSTOMER_DATA if name not in names
        ))

    def make_pair(self, **extra):
        """Two customers alike in everything but their name and phone, created through the routes as customers staff."""
        self.sign_in('cu_a_staff')
        return [
            self.env['res.partner'].browse(self.created({'name': name, 'phone': phone, **extra})['id'])
            for name, phone in (('First Customer', '0501111111'), ('Second Customer', '0502222222'))
        ]

    def keep(self, partner):
        """A record of ``KEPT_MODEL`` about ``partner``."""
        channel = self.env['discuss.channel'].create({'name': 'privacy test'})
        return self.env[KEPT_MODEL].create({
            'channel_id': channel.id, 'partner_id': partner.id, 'custom_channel_name': KEPT_TEXT,
        })

    def make_customers(self):
        """``(with a kept record, without one)``."""
        holder, other = self.make_pair()
        self.kept = self.keep(holder)
        return holder, other

    def seal(self, *names):
        """Declare exactly ``names`` as sealed, whatever the installed applications declare."""
        self.patch(
            type(self.env['liwan.customers.privacy.hooks']), '_liwan_subject_sealed',
            lambda model: list(names),
        )

    def stub_retained(self, key, count=1):
        """Add one retained item of ``count`` records to the core hook, covering the customer's own record."""
        hooks = type(self.env['liwan.customers.privacy.hooks'])
        preview, coverage = hooks._liwan_subject_erase_preview, hooks._liwan_subject_coverage
        self.patch(hooks, '_liwan_subject_erase_preview', lambda model, partners: [
            *preview(model, partners), {'key': key, 'owner': 'stub', 'action': privacy_hooks.ACTION_RETAIN, 'count': count},
        ])
        self.patch(hooks, '_liwan_subject_coverage', lambda model: {
            **coverage(model), key: ('res.partner', lambda partners: [('id', 'in', partners.ids)]),
        })

    def preview(self, customer):
        response = self.api('POST', url(customer.id, 'erase-preview'))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def erase(self, customer, token):
        return self.api('POST', url(customer.id, 'erase'), {'token': token, 'confirmation': customer.name, 'reason': REASON})

    def export(self, customer):
        response = self.api('POST', url(customer.id, 'export'), {'reason': REASON})
        self.assertEqual(response.status_code, 200, response.text)
        return response

    def workbook(self, customer):
        return openpyxl.load_workbook(io.BytesIO(self.export(customer).content))

    def log(self, customer):
        return self.env['liwan.customers.privacy.request'].search([('partner_id', '=', customer.id)])


@tagged('post_install', '-at_install', 'liwan')
class TestCustomersPrivacySealed(PrivacyRequestCase):

    def level_creation_times(self, customers):
        """Give the customers and their contacts one creation time: each was created by a request of its own, and the
        export shows the time to the millisecond."""
        families = self.env['res.partner'].with_context(active_test=False).search([('id', 'child_of', customers.ids)])
        self.env.flush_all()
        self.env.cr.execute("UPDATE res_partner SET create_date = '2026-11-02 10:00:00' WHERE id IN %s", [tuple(families.ids)])
        self.env.invalidate_all()

    def aliases(self, customer):
        """``{value: alias}`` of what tells ``customer`` and its contacts from another customer: ids, names and phones."""
        family = self.env['res.partner'].with_context(active_test=False).search([('id', 'child_of', customer.id)], order='id')
        return {
            party[name]: f'{name} of party {index}'
            for index, party in enumerate(family) for name in ('id', 'name', 'phone') if party[name]
        }

    def observed(self, customer):
        """Everything a preview and an export tell the caller about ``customer``, its own identity under aliases."""
        aliases = self.aliases(customer)
        preview = self.preview(customer)
        del preview['token']
        preview['customer']['id'] = aliases[preview['customer']['id']]
        response = self.export(customer)
        book = openpyxl.load_workbook(io.BytesIO(response.content))
        return {
            'preview': preview,
            'file': response.headers['Content-Disposition'].replace(f'customer-{customer.id}-', 'customer-ID-'),
            'sheets': [
                (sheet.title, [[aliases.get(cell, cell) for cell in row] for row in sheet.values]) for sheet in book.worksheets
            ],
        }

    def logged(self, customer):
        """Every log row about ``customer``, without its own id and the partner id."""
        return [
            (row.kind, row.reason, row.counts, row.retained, row.received_on, row.reply_due, row.company_id, row.user_id)
            for row in self.log(customer)
        ]

    def assert_indistinguishable(self, holder, other, kept, link, text):
        """Before, during and after its erase, the administrator observes about ``holder`` what is observed about ``other``,
        and ``kept`` (its partner in ``link``, its own ``text``) stays as it was."""
        customers = (holder, other)
        # The erase archives the partner, which a many2many read leaves out by default.
        kept = kept.with_context(active_test=False)
        linked = kept[link]
        self.level_creation_times(holder | other)
        self.sign_in(ADMIN)
        before = [self.observed(customer) for customer in customers]
        self.assertEqual(before[0], before[1])
        self.assertEqual((before[0]['preview']['incomplete'], before[0]['preview']['not_covered'][-1]), ([], SEALED_KEY))

        responses = [self.erase(customer, self.preview(customer)['token']) for customer in customers]
        self.assertEqual([response.status_code for response in responses], [200, 200], responses[0].text)
        bodies = [response.json() for response in responses]
        self.assertEqual([body.pop('customer_id') for body in bodies], [holder.id, other.id])
        self.assertTrue(all(body.pop('request_id') for body in bodies))
        self.assertEqual(bodies[0], bodies[1])
        self.assertIs(bodies[0]['erased'], True)

        self.env.invalidate_all()
        self.assertEqual(holder.name, privacy_hooks.ERASED_NAME % holder.id)
        after = [self.observed(customer) for customer in customers]
        self.assertEqual(after[0], after[1])
        self.assertIs(after[0]['preview']['customer']['erased'], True)
        logs = [self.logged(customer) for customer in customers]
        self.assertEqual(logs[0], logs[1])
        self.assertEqual([row[0] for row in logs[0]], ['export', 'erase', 'export'])

        told = json.dumps([before, bodies, after, logs], default=str)
        self.assertNotIn(kept._name, told)
        self.assertNotIn(KEPT_TEXT, told)
        self.env.invalidate_all()
        self.assertEqual((kept[link], kept[text]), (linked, KEPT_TEXT))

    def test_customers_that_differ_by_a_sealed_record_are_told_apart_by_nothing(self):
        holder, other = self.make_customers()
        self.seal(KEPT_MODEL)
        self.assert_indistinguishable(holder, other, self.kept, 'partner_id', 'custom_channel_name')

    def test_a_sealed_record_about_a_contact_of_the_customer_is_not_told(self):
        holder, other = self.make_pair(is_company=True)
        contacts = [
            self.created({'name': f'Contact of {customer.name}', 'parent_id': customer.id, 'phone': phone})['id']
            for customer, phone in ((holder, '0503333333'), (other, '0504444444'))
        ]
        kept = self.keep(self.env['res.partner'].browse(contacts[0]))
        self.seal(KEPT_MODEL)
        self.assert_indistinguishable(holder, other, kept, 'partner_id', 'custom_channel_name')

    def test_a_sealed_record_linked_by_a_many2many_is_not_told(self):
        holder, other = self.make_pair()
        kept = self.env[KEPT_MANY_MODEL].create({
            'name': KEPT_TEXT, 'model_id': self.env['ir.model']._get_id('res.partner'), 'state': 'followers',
            'followers_type': 'specific', 'partner_ids': [Command.set(holder.ids)],
        })
        self.assertEqual(kept.partner_ids, holder)
        # Without the declaration the record refuses the erase.
        self.seal()
        self.sign_in(ADMIN)
        self.assertEqual([item['key'] for item in self.preview(holder)['incomplete']], [KEPT_MANY_MODEL])
        self.seal(KEPT_MANY_MODEL)
        self.assert_indistinguishable(holder, other, kept, 'partner_ids', 'name')

    def test_a_sealed_record_the_caller_can_see_is_not_told_either(self):
        holder, other = self.make_customers()
        self.hiding.unlink()
        self.assertTrue(self.env[KEPT_MODEL].with_user(self.root_admin).search_count([('id', '=', self.kept.id)]))
        self.seal(KEPT_MODEL)
        self.assert_indistinguishable(holder, other, self.kept, 'partner_id', 'custom_channel_name')

    def test_the_same_record_without_the_declaration_still_refuses_the_erase(self):
        holder, other = self.make_customers()
        self.seal()
        self.sign_in(ADMIN)
        response = self.erase(holder, self.preview(holder)['token'])
        self.assertEqual((response.status_code, response.json()['code']), (409, 'erase_incomplete'))
        self.assertEqual(response.json()['details']['incomplete'], [
            {'key': KEPT_MODEL, 'owner': 'mail', 'reason': 'application_has_no_hook'},
        ])
        self.env.invalidate_all()
        self.assertEqual((holder.name, holder.active), ('First Customer', True))
        self.assertFalse(self.log(holder))
        # Only the record makes the difference: the other customer is erased.
        self.assertIn(KEPT_MODEL, self.preview(other)['empty_models'])
        self.assertEqual(self.erase(other, self.preview(other)['token']).status_code, 200)

    def test_a_sealed_model_does_not_hide_another_uncovered_record(self):
        holder, _other = self.make_customers()
        self.seal(KEPT_MANY_MODEL)
        self.sign_in(ADMIN)
        response = self.erase(holder, self.preview(holder)['token'])
        self.assertEqual((response.status_code, response.json()['code']), (409, 'erase_incomplete'))

    # ---- the declaration ----

    def assert_declaration_refused(self, customer, name, message):
        """Sealing ``name`` beside a valid model stops the preview and the export of any customer."""
        self.seal(KEPT_MODEL, name)
        for refused in (
            lambda: self.service._liwan_erase_preview(customer.id), lambda: self.service._liwan_export(customer.id, REASON),
        ):
            with self.assertRaisesRegex(ValueError, f'{name}.*{message}'):
                refused()

    def test_a_declaration_that_could_hide_data_raises_when_the_plan_is_built(self):
        customer = self.make_pair()[0]
        for name, message in (
            ('res.partner.bank', 'has a declared coverage'),
            ('res.partner', 'has a declared coverage'),
            ('privacy.test.missing', 'does not exist'),
            ('mail.thread', 'concrete model with a stored link'),
            ('base.partner.merge.automatic.wizard', 'concrete model with a stored link'),
            ('res.country', 'concrete model with a stored link'),
        ):
            with self.subTest(name=name):
                self.assert_declaration_refused(customer, name, message)

    def test_a_stock_model_cannot_be_sealed(self):
        customer = self.make_pair()[0]
        self.patch(privacy_service, 'OWNER_MODULE_PREFIXES', OWNER_MODULE_PREFIXES)
        for name in (KEPT_MODEL, KEPT_MANY_MODEL, 'res.partner.bank'):
            with self.subTest(name=name):
                self.seal(name)
                with self.assertRaisesRegex(ValueError, f'{name}.*a stock model cannot be sealed'):
                    self.service._liwan_erase_preview(customer.id)

    def test_a_model_without_customer_data_cannot_be_sealed(self):
        customer = self.make_pair()[0]
        for name in ('res.users', 'mail.scheduled.message'):
            with self.subTest(name=name):
                self.assert_declaration_refused(customer, name, 'no-data list cannot be sealed')

    def test_a_model_that_stores_a_related_value_of_its_partner_cannot_be_sealed(self):
        # The company stores the name, email and phone of its partner as related fields.
        self.take_off_the_no_data_list('res.company')
        self.assert_declaration_refused(self.make_pair()[0], 'res.company', 'stores its own copy')

    def test_a_model_that_delegates_to_the_partner_cannot_be_sealed(self):
        # A user keeps its name, email and phone on the partner it delegates to.
        self.take_off_the_no_data_list('res.users')
        self.assert_declaration_refused(self.make_pair()[0], 'res.users', 'does not delegate to the partner')

    # ---- the fixed line ----

    def test_the_exports_have_one_fixed_row_and_never_the_sealed_data(self):
        holder, other = self.make_customers()
        self.seal(KEPT_MODEL)
        self.sign_in(ADMIN)
        for customer in (holder, other):
            self.assertEqual(list(self.workbook(customer)['Not included'].values), [
                ('key', 'owner', 'reason'), (SEALED_KEY, 'liwan_customers', SEALED_KEY),
            ])

    def test_the_fixed_row_comes_after_what_the_caller_could_not_reach(self):
        _holder, other = self.make_customers()
        self.seal(KEPT_MODEL)
        self.env['res.partner.bank'].create({'acc_number': 'SA0380000000608010167519', 'partner_id': other.id})
        self.env['ir.rule'].create({
            'name': 'privacy test: hide banks', 'model_id': self.env['ir.model']._get_id('res.partner.bank'),
            'domain_force': '[(0, "=", 1)]',
        })
        self.sign_in(ADMIN)
        self.assertEqual([row[0] for row in list(self.workbook(other)['Not included'].values)[1:]], ['bank_accounts', SEALED_KEY])
        self.assertEqual(self.log(other).counts['incomplete'], ['bank_accounts', SEALED_KEY])

    def test_without_a_sealed_model_nothing_names_the_fixed_key(self):
        _holder, other = self.make_customers()
        self.seal()
        self.sign_in(ADMIN)
        preview = self.preview(other)
        self.assertEqual(preview['not_covered'], self.env['liwan.customers.privacy.hooks']._liwan_subject_not_covered())
        self.assertNotIn(SEALED_KEY, preview['not_covered'])
        self.assertNotIn('Not included', self.workbook(other).sheetnames)
        self.assertNotIn('incomplete', self.log(other).counts)
        self.assertEqual(self.erase(other, self.preview(other)['token']).status_code, 200)
        erased = self.log(other).filtered(lambda row: row.kind == 'erase')
        self.assertNotIn(SEALED_KEY, erased.retained or [])

    def test_a_sealed_model_leaves_the_capability_and_the_visibility_as_they_were(self):
        self.settings.sharing = 'branch'
        holder, other = self.make_customers()
        self.seal(KEPT_MODEL)
        for login, expected in (('cu_a_staff', (403, 'forbidden')), ('mb_b_admin', (404, 'not_found'))):
            self.sign_in(login)
            bodies = []
            for customer in (holder, other):
                for tail, payload in (
                    ('erase-preview', None),
                    ('erase', {'token': 'x', 'confirmation': customer.name, 'reason': REASON}),
                    ('export', {'reason': REASON}),
                ):
                    with self.subTest(login=login, customer=customer.id, tail=tail):
                        response = self.api('POST', url(customer.id, tail), payload)
                        self.assertEqual((response.status_code, response.json()['code']), expected)
                        bodies.append(response.json())
            self.assertEqual(bodies[:3], bodies[3:])
        self.assertFalse(self.log(holder) | self.log(other))
