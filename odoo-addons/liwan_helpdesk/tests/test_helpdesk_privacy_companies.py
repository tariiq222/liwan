# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The customer privacy routes when the caller's rights on the Support Desk differ from company to company."""
import io
import logging

import openpyxl

from odoo import Command
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_helpdesk.tests.common import (
    LiwanHelpdeskCase,
    company_values,
    seed_team,
)

_logger = logging.getLogger(__name__)

NAME = 'Privacy Subject'
EMAIL = 'subject@example.test'
ADMIN = 'liwan_core.role_system_admin'
EMPLOYEE = 'liwan_core.role_employee'
SUPERVISOR = 'liwan_helpdesk.role_helpdesk_supervisor'
TICKETS = 'helpdesk_tickets'
PERSONAL = ('partner_name', 'partner_email')


@tagged('post_install', '-at_install', 'liwan')
class TestHelpdeskPrivacyCompanies(LiwanHelpdeskCase):
    """``cls.company`` is the tenant root and ``cls.branch`` its branch: one request may work over both."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.branch = cls.env['res.company'].create(
            company_values(cls.env, 'Privacy support branch', parent_id=cls.company.id),
        )
        cls.env['liwan.tenant.branch'].create({
            'branch_uid': 'privacy-helpdesk-companies', 'company_id': cls.branch.id, 'operation_id': 'privacy-test',
        })
        cls.teams = {cls.company: cls.team, cls.branch: seed_team(cls.env, cls.branch, 'Branch support team')}
        cls.customer = cls.env['liwan.customers.service']._liwan_create({
            'name': NAME, 'phone': '+966501230002', 'email': EMAIL,
        })

    # ------------------------------------------------------------ fixtures

    def caller(self, login, home, roles):
        """A member of the companies of ``roles`` with those roles, working in ``home``."""
        user = new_test_user(
            self.env, login=login, password=f'{login}_pass_123', name=login, groups='liwan_core.group_employee',
            company_id=home.id, company_ids=[Command.set([company.id for company in roles])],
        )
        for company, xmlids in roles.items():
            for xmlid in xmlids:
                self.env['liwan.access.assignment'].create({
                    'user_id': user.id, 'role_id': self.env.ref(xmlid).id, 'company_id': company.id,
                })
        return user

    def seed(self, company, customer=None, requester=None, archived=False):
        """One ticket of the customer in ``company``."""
        customer = customer or self.customer
        return self.env['helpdesk.ticket'].create({
            'name': 'Broken', 'description': '<p>Broken</p>', 'company_id': company.id,
            'team_id': self.teams[company].id, 'partner_id': customer.id, 'partner_name': NAME,
            'partner_email': EMAIL, 'active': not archived,
            'liwan_requester_user_id': requester.id if requester else False,
        })

    # ------------------------------------------------------------ observations

    def matching(self, customer):
        """The tickets that exist for the customer, whoever may see them."""
        return self.env['helpdesk.ticket'].with_context(active_test=False).search([('partner_id', '=', customer.id)])

    def snapshot(self, customer):
        self.env.invalidate_all()
        return (
            self.env['res.partner'].browse(customer.id).name,
            [(ticket.id, *(ticket[name] for name in PERSONAL)) for ticket in self.matching(customer)],
        )

    def leftovers(self, customer):
        """The tickets that still hold personal values, as ``(model, id, company)``."""
        self.env.invalidate_all()
        return [
            ('helpdesk.ticket', ticket.id, ticket.company_id.name) for ticket in self.matching(customer)
            if any(ticket[name] for name in PERSONAL)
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
        _logger.info(
            'PRIVACY-EVIDENCE %s: exist tickets=%s; preview %s incomplete=%s reach=%s; erase %s %s; left=%s',
            self._testMethodName, len(self.matching(customer)),
            {item['key']: (item['count'], item['complete']) for item in preview['items'] if item['owner'] == 'liwan_helpdesk'},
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
        return self.caller(login, self.company, {self.company: [ADMIN], self.branch: [ADMIN, SUPERVISOR]})

    # ------------------------------------------------------------ cases

    def test_tickets_in_the_branch_and_the_support_role_only_there(self):
        self.seed(self.branch)
        self.seed(self.branch, archived=True)
        _preview, response = self.preview_then_erase(self.role_in_branch_only('pc_hd_branch_role'), self.customer)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.leftovers(self.customer), [])

    def test_a_branch_customer_in_the_branch_and_the_support_role_only_there(self):
        service = type(self.env['liwan.customers.service'])
        self.patch(service, '_liwan_new_company', lambda model: self.branch)
        customer = self.env['liwan.customers.service']._liwan_create({'name': NAME, 'phone': '+966501230003'})
        self.assertEqual(customer.company_id, self.branch)
        self.seed(self.branch, customer=customer)
        self.assert_refused_for_a_branch_customer(self.role_in_branch_only('pc_hd_branch_customer'), customer)

    def test_a_branch_customer_and_the_support_role_in_both_companies(self):
        service = type(self.env['liwan.customers.service'])
        self.patch(service, '_liwan_new_company', lambda model: self.branch)
        customer = self.env['liwan.customers.service']._liwan_create({'name': NAME, 'phone': '+966501230005'})
        self.seed(self.branch, customer=customer)
        user = self.caller('pc_hd_branch_full', self.company, {
            self.company: [ADMIN, SUPERVISOR], self.branch: [ADMIN, SUPERVISOR],
        })
        self.assert_refused_for_a_branch_customer(user, customer)

    def test_tickets_in_the_root_the_support_role_only_there_and_the_branch_current(self):
        self.seed(self.company)
        self.seed(self.company, archived=True)
        user = self.caller('pc_hd_root_role', self.branch, {self.company: [ADMIN, SUPERVISOR], self.branch: [ADMIN]})
        self.assert_erased_or_refused(user, self.customer)

    def test_tickets_in_both_and_the_support_role_only_in_the_current_company(self):
        self.seed(self.company)
        self.seed(self.branch)
        user = self.caller('pc_hd_current_only', self.company, {self.company: [ADMIN, SUPERVISOR], self.branch: [ADMIN]})
        before = self.snapshot(self.customer)
        _preview, response = self.preview_then_erase(user, self.customer)
        self.assert_refused_incomplete(response, self.customer, before)

    def test_tickets_the_caller_cannot_read_are_refused(self):
        self.seed(self.branch)
        user = self.caller('pc_hd_no_role', self.company, {self.company: [ADMIN], self.branch: [ADMIN]})
        before = self.snapshot(self.customer)
        _preview, response = self.preview_then_erase(user, self.customer)
        self.assert_refused_incomplete(response, self.customer, before)

    def test_tickets_of_a_company_outside_the_session_are_refused(self):
        self.seed(self.branch)
        user = self.caller('pc_hd_no_member', self.company, {self.company: [ADMIN, SUPERVISOR]})
        before = self.snapshot(self.customer)
        _preview, response = self.preview_then_erase(user, self.customer)
        self.assert_refused_incomplete(response, self.customer, before)

    def test_archived_tickets_of_every_company_are_erased_and_counted(self):
        for company in (self.company, self.branch):
            self.seed(company)
            self.seed(company, archived=True)
        user = self.caller('pc_hd_full', self.company, {
            self.company: [ADMIN, SUPERVISOR], self.branch: [ADMIN, SUPERVISOR],
        })
        self.assertEqual(len(self.matching(self.customer)), 4)
        preview, response = self.preview_then_erase(user, self.customer)
        self.assertEqual(response.status_code, 200, response.text)
        previewed = {item['key']: item['count'] for item in preview['items']}
        erased = {item['key']: item['count'] for item in response.json()['items']}
        self.assertEqual((previewed[TICKETS], erased[TICKETS]), (4, 4))
        self.assertEqual(self.leftovers(self.customer), [])
        self.assertEqual(self.matching(self.customer).mapped('active').count(False), 2)

    def test_a_requester_without_the_agent_role_never_gets_success_with_data_left(self):
        user = self.caller('pc_hd_requester', self.company, {self.company: [ADMIN, EMPLOYEE], self.branch: [ADMIN]})
        self.seed(self.company, requester=user)
        self.seed(self.company, requester=user, archived=True)
        before = self.snapshot(self.customer)
        preview, response = self.preview_then_erase(user, self.customer)
        self.assertTrue(preview['reach']['covers_all'], preview['reach'])
        self.assert_refused_incomplete(response, self.customer, before)

    def test_the_export_of_a_caller_with_the_support_role_only_in_the_branch_has_the_branch_rows(self):
        ticket = self.seed(self.branch)
        archived = self.seed(self.branch, archived=True)
        self.as_user(self.role_in_branch_only('pc_hd_exporter'))
        response = self.privacy_post(self.customer, 'export', {'reason': 'Access request'})
        self.assertEqual(response.status_code, 200, response.text)
        workbook = openpyxl.load_workbook(io.BytesIO(response.content))
        rows = {name: list(workbook[name].values)[1:] for name in workbook.sheetnames}
        _logger.info(
            'PRIVACY-EVIDENCE %s: export 200 sheets=%s tickets=%s not_included=%s', self._testMethodName,
            workbook.sheetnames, len(rows['Support tickets']), rows.get('Not included'),
        )
        self.assertEqual({row[0] for row in rows['Support tickets']}, {ticket.id, archived.id})

    def test_the_preview_lists_chatter_and_stored_documents_as_not_covered(self):
        ticket = self.seed(self.company)
        message = ticket.message_post(body=f'{NAME} called again', subtype_xmlid='mail.mt_note')
        attachment = self.env['ir.attachment'].create({
            'name': 'subject.txt', 'raw': NAME.encode(), 'res_model': 'helpdesk.ticket', 'res_id': ticket.id,
        })
        user = self.caller('pc_hd_files', self.company, {
            self.company: [ADMIN, SUPERVISOR], self.branch: [ADMIN, SUPERVISOR],
        })
        preview, response = self.preview_then_erase(user, self.customer)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue({'chatter_history', 'stored_documents'} <= set(preview['not_covered']), preview['not_covered'])
        self.env.invalidate_all()
        _logger.info(
            'PRIVACY-EVIDENCE %s: not_covered=%s; after erase the ticket note exists=%s, the ticket attachment exists=%s',
            self._testMethodName, preview['not_covered'], bool(message.exists()), bool(attachment.exists()),
        )
