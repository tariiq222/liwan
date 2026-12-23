# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The customer privacy routes when the caller's rights on CRM differ from company to company."""
import io
import logging

import openpyxl

from odoo import Command
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_crm.tests.common import LiwanCrmCase
from odoo.addons.liwan_customers.models import privacy_hooks

_logger = logging.getLogger(__name__)

NAME = 'Privacy Subject'
EMAIL = 'subject@example.test'
ADMIN = 'liwan_core.role_system_admin'
MANAGER = 'liwan_crm.role_crm_manager'
AGENT = 'liwan_crm.role_crm_agent'
LEAD_FIELDS = (
    'partner_name', 'contact_name', 'email_from', 'phone', 'email_cc', 'street', 'street2', 'city', 'zip', 'state_id',
    'country_id', 'function', 'website',
)
CALL_FIELDS = ('partner_phone', 'email_from')


@tagged('post_install', '-at_install', 'liwan')
class TestCrmPrivacyCompanies(LiwanCrmCase):
    """``cls.company`` is the tenant root and ``cls.branch`` its branch: one request may work over both."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        set_probe_feature(cls, 'crm.enabled')
        values = {'name': 'Privacy CRM branch', 'parent_id': cls.company.id}
        if 'l10n_sa_api_mode' in cls.env['res.company']._fields:
            values['l10n_sa_api_mode'] = 'sandbox'
        cls.branch = cls.env['res.company'].create(values)
        cls.env['liwan.tenant.branch'].create({
            'branch_uid': 'privacy-crm-companies', 'company_id': cls.branch.id, 'operation_id': 'privacy-test',
        })
        cls.customer = cls.env['liwan.customers.service']._liwan_create({
            'name': NAME, 'phone': '+966501230000', 'email': EMAIL,
        })
        cls.number = 0

    # ------------------------------------------------------------ fixtures

    def caller(self, login, home, roles):
        """A member of the companies of ``roles`` with those roles, working in ``home``."""
        companies = [company.id for company in roles]
        user = new_test_user(
            self.env, login=login, password=f'{login}_pass_123', name=login, groups='liwan_core.group_employee',
            company_id=home.id, company_ids=[Command.set(companies)],
        )
        for company, xmlids in roles.items():
            for xmlid in xmlids:
                self.env['liwan.access.assignment'].create({
                    'user_id': user.id, 'role_id': self.env.ref(xmlid).id, 'company_id': company.id,
                })
        return user

    def seed(self, company, customer=None, user=None, archived=False):
        """One opportunity of the customer with one call, in ``company``; ``(lead, call)``."""
        customer = customer or self.customer
        type(self).number += 1
        phone = f'+96650555{self.number:04d}'
        lead = self.make_lead(
            user, company=company, partner_id=customer.id, contact_name=NAME, partner_name='Subject Co',
            email_from=EMAIL, phone=phone, active=not archived, email_cc='cc@example.test', street='Subject Street 1',
            street2='Floor 2', city='Subject City', zip='12345', state_id=self.env.ref('base.state_us_5').id,
            country_id=self.env.ref('base.us').id, function='Subject Manager', website='https://subject.example.test',
        )
        call = self.env['crm.phonecall'].create({
            'name': 'Call', 'company_id': company.id, 'partner_id': customer.id, 'opportunity_id': lead.id,
            'partner_phone': phone, 'email_from': EMAIL, 'active': not archived,
        })
        return lead, call

    # ------------------------------------------------------------ observations

    def matching(self, customer):
        """``(leads, calls)`` that exist for the customer, whoever may see them."""
        leads = self.env['crm.lead'].with_context(active_test=False).search([('partner_id', '=', customer.id)])
        calls = self.env['crm.phonecall'].with_context(active_test=False).search(
            ['|', ('partner_id', '=', customer.id), ('opportunity_id.partner_id', '=', customer.id)],
        )
        return leads, calls

    def snapshot(self, customer):
        self.env.invalidate_all()
        leads, calls = self.matching(customer)
        return (
            self.env['res.partner'].browse(customer.id).name,
            [(lead.id, lead.name, *(lead[name] for name in LEAD_FIELDS)) for lead in leads],
            [(call.id, *(call[name] for name in CALL_FIELDS)) for call in calls],
        )

    def leftovers(self, customer):
        """The records that still hold personal values, as ``(model, id, company)``."""
        self.env.invalidate_all()
        leads, calls = self.matching(customer)
        left = [
            ('crm.lead', lead.id, lead.company_id.name) for lead in leads
            if any(lead[name] for name in LEAD_FIELDS) or lead.name != privacy_hooks.ERASED_NAME % lead.id
        ]
        return left + [
            ('crm.phonecall', call.id, call.company_id.name) for call in calls if any(call[name] for name in CALL_FIELDS)
        ]

    def logged(self, customer):
        return self.env['liwan.customers.privacy.request'].search([('partner_id', '=', customer.id), ('kind', '=', 'erase')])

    # ------------------------------------------------------------ requests

    def privacy_post(self, customer, tail, body=None):
        return self.api('POST', f'/api/v1/customers/{customer.id}/privacy/{tail}', body)

    def preview_then_erase(self, user, customer):
        """Both routes as ``user``; ``(preview body, erase response)``, with what happened written to the log."""
        self.as_user(user)
        preview = self.privacy_post(customer, 'erase-preview')
        self.assertEqual(preview.status_code, 200, preview.text)
        preview = preview.json()
        response = self.privacy_post(
            customer, 'erase', {'token': preview['token'], 'confirmation': NAME, 'reason': 'Customer request'},
        )
        body = response.json()
        leads, calls = self.matching(customer)
        _logger.info(
            'PRIVACY-EVIDENCE %s: exist leads=%s calls=%s; preview %s incomplete=%s reach=%s; erase %s %s; left=%s',
            self._testMethodName, len(leads), len(calls),
            {item['key']: (item['count'], item['complete']) for item in preview['items'] if item['owner'] == 'liwan_crm'},
            preview['incomplete'], preview['reach'], response.status_code,
            body.get('code') or body.get('items'), self.leftovers(customer),
        )
        return preview, response

    def assert_nothing_written(self, customer, before):
        self.assertEqual(self.snapshot(customer), before, 'a refused erase changed data')
        self.assertFalse(self.logged(customer), 'a refused erase was logged')

    def assert_refused_incomplete(self, response, customer, before):
        self.assert_nothing_written(customer, before)
        self.assertEqual(
            (response.status_code, response.json().get('code')), (409, 'erase_incomplete'),
            f'left={self.leftovers(customer)} body={response.text}',
        )

    def assert_erased_or_refused(self, user, customer):
        before = self.snapshot(customer)
        _preview, response = self.preview_then_erase(user, customer)
        if response.status_code == 200:
            self.assertEqual(self.leftovers(customer), [], f'200 left personal data: {response.text}')
        else:
            self.assert_refused_incomplete(response, customer, before)

    def assert_refused_for_a_branch_customer(self, user, customer):
        # liwan_core's ``rule_access_partner_company`` lets a system administrator write the partners of the current
        # company and shared ones only, so from the root the erase of a branch's customer is refused on res.partner.
        before = self.snapshot(customer)
        _preview, response = self.preview_then_erase(user, customer)
        self.assertEqual(
            (response.status_code, response.json().get('code')), (403, 'forbidden'),
            f'left={self.leftovers(customer)} body={response.text}',
        )
        self.assert_nothing_written(customer, before)

    def role_in_branch_only(self, login):
        return self.caller(login, self.company, {self.company: [ADMIN], self.branch: [ADMIN, MANAGER]})

    # ------------------------------------------------------------ cases

    def test_records_in_the_branch_and_the_crm_role_only_there(self):
        self.seed(self.branch)
        self.seed(self.branch, archived=True)
        _preview, response = self.preview_then_erase(self.role_in_branch_only('pc_crm_branch_role'), self.customer)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.leftovers(self.customer), [])

    def test_a_branch_customer_in_the_branch_and_the_crm_role_only_there(self):
        service = type(self.env['liwan.customers.service'])
        self.patch(service, '_liwan_new_company', lambda model: self.branch)
        customer = self.env['liwan.customers.service']._liwan_create({'name': NAME, 'phone': '+966501230001'})
        self.assertEqual(customer.company_id, self.branch)
        self.seed(self.branch, customer=customer)
        self.assert_refused_for_a_branch_customer(self.role_in_branch_only('pc_crm_branch_customer'), customer)

    def test_a_branch_customer_and_the_crm_role_in_both_companies(self):
        service = type(self.env['liwan.customers.service'])
        self.patch(service, '_liwan_new_company', lambda model: self.branch)
        customer = self.env['liwan.customers.service']._liwan_create({'name': NAME, 'phone': '+966501230004'})
        self.seed(self.branch, customer=customer)
        user = self.caller('pc_crm_branch_full', self.company, {
            self.company: [ADMIN, MANAGER], self.branch: [ADMIN, MANAGER],
        })
        self.assert_refused_for_a_branch_customer(user, customer)

    def test_records_in_the_root_the_crm_role_only_there_and_the_branch_current(self):
        self.seed(self.company)
        self.seed(self.company, archived=True)
        user = self.caller('pc_crm_root_role', self.branch, {self.company: [ADMIN, MANAGER], self.branch: [ADMIN]})
        self.assert_erased_or_refused(user, self.customer)

    def test_records_in_both_and_the_crm_role_only_in_the_current_company(self):
        self.seed(self.company)
        self.seed(self.branch)
        user = self.caller('pc_crm_current_only', self.company, {self.company: [ADMIN, MANAGER], self.branch: [ADMIN]})
        before = self.snapshot(self.customer)
        _preview, response = self.preview_then_erase(user, self.customer)
        self.assert_refused_incomplete(response, self.customer, before)

    def test_records_the_caller_cannot_read_are_refused(self):
        self.seed(self.branch)
        user = self.caller('pc_crm_no_role', self.company, {self.company: [ADMIN], self.branch: [ADMIN]})
        before = self.snapshot(self.customer)
        _preview, response = self.preview_then_erase(user, self.customer)
        self.assert_refused_incomplete(response, self.customer, before)

    def test_records_of_a_company_outside_the_session_are_refused(self):
        self.seed(self.branch)
        user = self.caller('pc_crm_no_member', self.company, {self.company: [ADMIN, MANAGER]})
        before = self.snapshot(self.customer)
        _preview, response = self.preview_then_erase(user, self.customer)
        self.assert_refused_incomplete(response, self.customer, before)

    def test_archived_records_of_every_company_are_erased_and_counted(self):
        for company in (self.company, self.branch):
            self.seed(company)
            self.seed(company, archived=True)
        other = self.make_lead(None, company=self.branch, contact_name='Someone Else', phone='+966502222222')
        user = self.caller('pc_crm_full', self.company, {
            self.company: [ADMIN, MANAGER], self.branch: [ADMIN, MANAGER],
        })
        leads, calls = self.matching(self.customer)
        self.assertEqual((len(leads), len(calls)), (4, 4))
        preview, response = self.preview_then_erase(user, self.customer)
        self.assertEqual(response.status_code, 200, response.text)
        previewed = {item['key']: item['count'] for item in preview['items']}
        erased = {item['key']: item['count'] for item in response.json()['items']}
        self.assertEqual((previewed['crm_leads'], previewed['crm_calls']), (4, 4))
        self.assertEqual((erased['crm_leads'], erased['crm_calls']), (4, 4))
        self.assertEqual(self.leftovers(self.customer), [])
        leads, calls = self.matching(self.customer)
        self.assertEqual((leads.mapped('active').count(False), calls.mapped('active').count(False)), (2, 2))
        self.assertEqual(other.contact_name, 'Someone Else')

    def test_a_reader_who_may_not_write_the_leads_is_refused(self):
        self.set_visibility('all')
        self.seed(self.company, user=self.agent2)
        self.seed(self.company, user=self.agent2, archived=True)
        user = self.caller('pc_crm_reader', self.company, {self.company: [ADMIN, AGENT], self.branch: [ADMIN]})
        before = self.snapshot(self.customer)
        preview, response = self.preview_then_erase(user, self.customer)
        self.assertTrue(preview['reach']['covers_all'], preview['reach'])
        self.assert_refused_incomplete(response, self.customer, before)

    def test_the_export_of_a_caller_with_the_crm_role_only_in_the_branch_has_the_branch_rows(self):
        lead, call = self.seed(self.branch)
        archived_lead, archived_call = self.seed(self.branch, archived=True)
        self.as_user(self.role_in_branch_only('pc_crm_exporter'))
        response = self.privacy_post(self.customer, 'export', {'reason': 'Access request'})
        self.assertEqual(response.status_code, 200, response.text)
        workbook = openpyxl.load_workbook(io.BytesIO(response.content))
        rows = {name: list(workbook[name].values)[1:] for name in workbook.sheetnames}
        _logger.info(
            'PRIVACY-EVIDENCE %s: export 200 sheets=%s leads=%s calls=%s not_included=%s', self._testMethodName,
            workbook.sheetnames, len(rows['CRM opportunities']), len(rows['CRM calls']), rows.get('Not included'),
        )
        self.assertEqual({row[0] for row in rows['CRM opportunities']}, {lead.id, archived_lead.id})
        header = next(workbook['CRM opportunities'].values)
        exported = dict(zip(header, rows['CRM opportunities'][0], strict=True))
        self.assertEqual(
            [exported.get(name) for name in (
                'email_cc', 'street', 'street2', 'city', 'zip', 'state', 'country', 'function', 'website',
            )],
            [
                'cc@example.test', 'Subject Street 1', 'Floor 2', 'Subject City', '12345',
                self.env.ref('base.state_us_5').name, self.env.ref('base.us').name, 'Subject Manager',
                'https://subject.example.test',
            ],
        )
        self.assertEqual({row[0] for row in rows['CRM calls']}, {call.id, archived_call.id})

    def test_the_preview_lists_chatter_and_stored_documents_as_not_covered(self):
        lead, _call = self.seed(self.company)
        message = lead.message_post(body=f'{NAME} asked for a call', subtype_xmlid='mail.mt_note')
        attachment = self.env['ir.attachment'].create({
            'name': 'subject.txt', 'raw': NAME.encode(), 'res_model': 'crm.lead', 'res_id': lead.id,
        })
        user = self.caller('pc_crm_files', self.company, {self.company: [ADMIN, MANAGER], self.branch: [ADMIN, MANAGER]})
        preview, response = self.preview_then_erase(user, self.customer)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue({'chatter_history', 'stored_documents'} <= set(preview['not_covered']), preview['not_covered'])
        self.env.invalidate_all()
        _logger.info(
            'PRIVACY-EVIDENCE %s: not_covered=%s; after erase the lead note exists=%s, the lead attachment exists=%s',
            self._testMethodName, preview['not_covered'], bool(message.exists()), bool(attachment.exists()),
        )
