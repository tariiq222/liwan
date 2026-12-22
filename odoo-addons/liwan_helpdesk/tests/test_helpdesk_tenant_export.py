# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The Support Desk's contribution to the tenant export."""
from odoo.tests import tagged

from .test_helpdesk_intake import IntakeCase, request_body
from odoo.addons.liwan_api.tests.tenant_export_support import (
    assert_contribution,
    column,
    rows_of,
)
from odoo.addons.liwan_helpdesk.tests.common import LiwanHelpdeskCase

REQUEST_COLUMNS = (
    'liwan_request_type', 'liwan_requester_name', 'liwan_requester_email', 'liwan_requester_login',
    'liwan_request_page', 'liwan_request_application',
)


class HelpdeskTenantExportTest(LiwanHelpdeskCase):
    def test_the_export_carries_the_tickets_and_the_settings(self):
        self.as_user(self.agent)
        created = self.ticket_body()
        datasets = assert_contribution(self, ['helpdesk_tickets', 'helpdesk_settings'], required={
            'helpdesk_tickets': ['number', 'name', 'stage_id', 'team_id'],
            'helpdesk_settings': ['visibility', 'reference_prefix'],
        })
        ticket = datasets['helpdesk_tickets']
        rows = ticket['rows'](0, 1000)[0]
        self.assertIn(created['number'], [row[ticket['header'].index('number')] for row in rows])

    def test_the_customer_page_token_is_never_exported(self):
        """The token is the only authorization of the customer page, so the export must not carry it.

        An export is a file a tenant keeps and shares; a live token inside it would open a ticket's customer page to
        whoever holds the file, long after the export left the system.
        """
        self.as_user(self.agent)
        created = self.ticket_body()
        ticket = self.env['helpdesk.ticket'].browse(created['id'])
        self.env['liwan.helpdesk.portal']._liwan_issue_token(ticket)
        self.assertTrue(ticket.liwan_portal_token, 'the ticket must hold a token for this test to mean anything')
        dataset = {
            item['key']: item for item in self.env['liwan.tenant.export.hooks']._liwan_export_datasets()
        }['helpdesk_tickets']
        self.assertNotIn('liwan_portal_token', dataset['header'])


@tagged('post_install', '-at_install', 'liwan')
class HelpdeskIntakePrivacyTest(IntakeCase):
    """What a product's request leaves on the ticket: exported with the tickets, erased with the customer."""

    def setUp(self):
        super().setUp()
        self.ticket = self.opened(self.call(request_body(type='feedback')))

    def test_the_export_carries_the_request_columns(self):
        dataset = {
            item['key']: item for item in self.env['liwan.tenant.export.hooks']._liwan_export_datasets()
        }['helpdesk_tickets']
        for name in REQUEST_COLUMNS:
            self.assertIn(name, dataset['header'])
        rows = [row for row in rows_of(dataset) if row[dataset['header'].index('id')] == self.ticket.id]
        self.assertEqual(
            [column(dataset, rows, name)[0] for name in REQUEST_COLUMNS],
            ['feedback', 'Huda Ali', 'huda@customer.test', 'huda', '/invoices/12', 'billing'],
        )

    def test_the_subject_export_carries_the_request_and_the_erase_clears_the_personal_part(self):
        hooks = self.env['liwan.customers.privacy.hooks'].with_user(self.manager)
        sheet = next(item for item in hooks._liwan_subject_export(self.customer) if item['key'] == 'helpdesk_tickets')
        row = dict(zip(sheet['header'], sheet['rows'][0], strict=True))
        self.assertEqual(
            (row['request_type'], row['request_requester_name'], row['request_requester_email'],
             row['request_requester_login'], row['request_page'], row['request_application']),
            ('feedback', 'Huda Ali', 'huda@customer.test', 'huda', '/invoices/12', 'billing'),
        )
        hooks._liwan_subject_erase(self.customer)
        self.ticket.invalidate_recordset()
        self.assertEqual(
            (self.ticket.liwan_requester_name, self.ticket.liwan_requester_email,
             self.ticket.liwan_requester_login, self.ticket.liwan_request_page,
             self.ticket.partner_name, self.ticket.partner_email),
            (False,) * 6,
        )
        self.assertEqual(
            (self.ticket.liwan_request_type, self.ticket.liwan_request_application, self.ticket.name),
            ('feedback', 'billing', 'Cannot sign in'),
        )

    def test_an_erased_ticket_shows_no_sender_in_the_detail_and_the_list(self):
        hooks = self.env['liwan.customers.privacy.hooks'].with_user(self.manager)
        self.as_user(self.agent)
        before = self.api('GET', f'/api/v1/helpdesk/tickets/{self.ticket.id}').json()
        self.assertEqual(before['request_requester']['login'], 'huda')
        hooks._liwan_subject_erase(self.customer)
        detail = self.api('GET', f'/api/v1/helpdesk/tickets/{self.ticket.id}').json()
        self.assertEqual((detail['request_requester'], detail['request_page'], detail['request_type']),
                         (None, None, 'feedback'))
        listed = self.api('GET', '/api/v1/helpdesk/tickets?request_type=feedback').json()
        self.assertEqual([(row['id'], row['request_type']) for row in listed['items']], [(self.ticket.id, 'feedback')])
        self.assertNotIn('request_requester', listed['items'][0])
