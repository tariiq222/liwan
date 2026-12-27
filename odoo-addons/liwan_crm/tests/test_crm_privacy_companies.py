# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The customer privacy routes when the caller's rights on CRM differ from company to company."""
import io
import logging

import openpyxl

from odoo import Command, fields
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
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
REFERENCE_FIELDS = ('external_id', 'title', 'detail', 'url')
REFERENCES = 'crm_lead_references'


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
        """One opportunity of the customer with one call and one reference, in ``company``; ``(lead, call)``."""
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
        self.make_reference(lead)
        return lead, call

    def make_reference(self, lead):
        return self.env['liwan.crm.lead.reference'].create({
            'lead_id': lead.id, 'kind': 'trial', 'external_id': f'subject-{lead.id}', 'title': f'{NAME} workspace',
            'state': 'active', 'detail': f'Opened for {EMAIL}', 'url': 'https://subject.example.test/w',
            'expires_at': fields.Datetime.to_datetime('2030-01-02 09:00:00'),
            'reported_at': fields.Datetime.to_datetime('2026-01-02 09:00:00'),
        })

    # ------------------------------------------------------------ observations

    def matching(self, customer):
        """``(leads, calls)`` that exist for the customer, whoever may see them."""
        leads = self.env['crm.lead'].with_context(active_test=False).search([('partner_id', '=', customer.id)])
        calls = self.env['crm.phonecall'].with_context(active_test=False).search(
            ['|', ('partner_id', '=', customer.id), ('opportunity_id.partner_id', '=', customer.id)],
        )
        return leads, calls

    def references(self, customer):
        """The lead references that exist for the customer, whoever may see them."""
        return self.env['liwan.crm.lead.reference'].search([('lead_id.partner_id', '=', customer.id)])

    def snapshot(self, customer):
        self.env.invalidate_all()
        leads, calls = self.matching(customer)
        return (
            self.env['res.partner'].browse(customer.id).name,
            [(lead.id, lead.name, *(lead[name] for name in LEAD_FIELDS)) for lead in leads],
            [(call.id, *(call[name] for name in CALL_FIELDS)) for call in calls],
            [(row.id, *(row[name] for name in REFERENCE_FIELDS)) for row in self.references(customer)],
        )

    def leftovers(self, customer):
        """The records that still hold personal values, as ``(model, id, company)``."""
        self.env.invalidate_all()
        leads, calls = self.matching(customer)
        left = [
            ('crm.lead', lead.id, lead.company_id.name) for lead in leads
            if any(lead[name] for name in LEAD_FIELDS) or lead.name != privacy_hooks.ERASED_NAME % lead.id
        ]
        left += [
            ('crm.phonecall', call.id, call.company_id.name) for call in calls if any(call[name] for name in CALL_FIELDS)
        ]
        # A reference is deleted whole, so any that is left is a leftover.
        return left + [
            ('liwan.crm.lead.reference', row.id, row.company_id.name) for row in self.references(customer)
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

    def test_the_export_has_every_lead_reference_of_the_customer(self):
        lead, _call = self.seed(self.branch)
        archived_lead, _archived_call = self.seed(self.branch, archived=True)
        other = self.make_reference(self.make_lead(None, company=self.branch, contact_name='Someone Else'))
        self.as_user(self.role_in_branch_only('pc_crm_ref_exporter'))
        response = self.privacy_post(self.customer, 'export', {'reason': 'Access request'})
        self.assertEqual(response.status_code, 200, response.text)
        workbook = openpyxl.load_workbook(io.BytesIO(response.content))
        header, *rows = workbook['CRM lead references'].values
        self.assertEqual(header, (
            'id', 'lead_id', 'kind', 'external_id', 'title', 'state', 'detail', 'url', 'expires_at', 'reported_at',
        ))
        exported = {row[1]: dict(zip(header, row, strict=True)) for row in rows}
        self.assertEqual((len(rows), set(exported)), (2, {lead.id, archived_lead.id}))
        self.assertNotIn(other.id, [row[0] for row in rows])
        row = exported[lead.id]
        self.assertEqual(
            [row[name] for name in ('id', 'kind', 'external_id', 'title', 'state', 'detail', 'url')],
            [
                lead.liwan_reference_ids.id, 'trial', f'subject-{lead.id}', f'{NAME} workspace', 'active',
                f'Opened for {EMAIL}', 'https://subject.example.test/w',
            ],
        )
        self.assertEqual((str(row['expires_at']), str(row['reported_at'])), ('2030-01-02 09:00:00', '2026-01-02 09:00:00'))

    def test_the_preview_counts_the_lead_references_and_the_erase_deletes_them(self):
        for company in (self.company, self.branch):
            self.seed(company)
            self.seed(company, archived=True)
        other = self.make_reference(self.make_lead(None, company=self.branch, contact_name='Someone Else'))
        user = self.caller('pc_crm_ref_full', self.company, {
            self.company: [ADMIN, MANAGER], self.branch: [ADMIN, MANAGER],
        })
        preview, response = self.preview_then_erase(user, self.customer)
        self.assertEqual(response.status_code, 200, response.text)
        previewed = {item['key']: item for item in preview['items']}[REFERENCES]
        self.assertEqual(
            (previewed['owner'], previewed['action'], previewed['count'], previewed['complete']),
            ('liwan_crm', 'erase', 4, True),
        )
        self.assertEqual({item['key']: item['count'] for item in response.json()['items']}[REFERENCES], 4)
        self.env.invalidate_all()
        self.assertFalse(self.references(self.customer))
        self.assertTrue(other.exists())

    def test_the_lead_references_of_a_caller_without_crm_read_are_incomplete_and_stay(self):
        self.seed(self.branch)
        user = self.caller('pc_crm_ref_no_role', self.company, {self.company: [ADMIN], self.branch: [ADMIN]})
        before = self.snapshot(self.customer)
        preview, response = self.preview_then_erase(user, self.customer)
        previewed = {item['key']: item for item in preview['items']}[REFERENCES]
        self.assertEqual((previewed['count'], previewed['complete']), (0, False))
        self.assertIn(
            {'key': REFERENCES, 'owner': 'liwan_crm', 'reason': 'caller_cannot_reach_all_records'}, preview['incomplete'],
        )
        self.assert_refused_incomplete(response, self.customer, before)

    def test_lead_references_the_caller_cannot_delete_are_refused_before_any_write(self):
        # The CRM manager changes the lead and the call, and holds no erase capability, so deletes no reference.
        self.seed(self.company)
        before = self.snapshot(self.customer)
        hooks = self.env['liwan.customers.privacy.hooks'].with_user(self.manager)
        with self.assertRaises(LiwanAccessRule) as caught:
            hooks._liwan_subject_erase(self.customer.with_user(self.manager))
        error = caught.exception
        self.assertEqual(
            (error.status, error.code, error.details['incomplete']),
            (409, 'erase_incomplete', [
                {'key': REFERENCES, 'owner': 'liwan_crm', 'reason': 'caller_cannot_reach_all_records'},
            ]),
        )
        self.assert_nothing_written(self.customer, before)
