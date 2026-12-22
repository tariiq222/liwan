# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The requester's two mails: the acknowledgement of a new ticket and the notice of an agent's public reply."""
import re
from unittest.mock import patch

from odoo.tests import tagged

from .common import LiwanHelpdeskCase, set_feature
from .test_helpdesk_intake import IntakeCase, request_body
from odoo.addons.liwan_helpdesk.models.helpdesk_request_type import DEFAULT_NEXT_STEPS
from odoo.addons.liwan_helpdesk.models.helpdesk_service import (
    ACK_MAIL_KIND,
    CLOSED_MAIL_KIND,
    REPLY_MAIL_KIND,
    STAGE_MAIL_KIND,
)
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

SENDER = 'odoo.addons.liwan_notify.models.mail_send.LiwanMailSend._liwan_sender'
OPEN_REQUEST = {
    'type': 'issue', 'subject': 'Secret subject line', 'body': 'Secret description text', 'name': 'Huda Ali',
    'email': 'huda@requester.test', 'login': 'huda', 'page': '/invoices/12', 'application': 'billing',
}


@tagged('post_install', '-at_install', 'liwan')
class HelpdeskRequesterMailTest(LiwanHelpdeskCase):

    def setUp(self):
        super().setUp()
        self.env['ir.config_parameter'].sudo().set_param('web.base.url', 'https://liwan.test')
        set_feature(self, 'helpdesk.portal', True)
        self.customer = self.env['res.partner'].create({
            'name': 'Acme customer', 'liwan_party': True, 'email': 'acme@example.test',
        })
        self.intake = self.env['liwan.helpdesk.intake'].create({'name': 'Product', 'team_id': self.team.id})

    def _rows(self, kind, ticket=None):
        domain = [('model', '=', 'helpdesk.ticket'), ('liwan_kind', '=', kind)]
        if ticket:
            domain.append(('res_id', '=', ticket.id))
        return self.env['mail.mail'].sudo().search(domain)

    def _open(self, **changes):
        request_type = self.env['liwan.helpdesk.request.type']._liwan_for(self.company, 'issue')
        with patch(SENDER, return_value='no-reply@example.test'):
            return self.intake._liwan_open_ticket(self.customer, request_type, {**OPEN_REQUEST, **changes})

    def _agent_create(self, **values):
        self.as_user(self.agent)
        with patch(SENDER, return_value='no-reply@example.test'):
            response = self.create_ticket(customer_id=self.customer.id, **values)
        self.assertEqual(response.status_code, 200, response.text)
        return self.env['helpdesk.ticket'].browse(response.json()['id'])

    def test_the_intake_ticket_mails_its_requester_once(self):
        ticket = self._open()
        [row] = self._rows(ACK_MAIL_KIND, ticket)
        self.assertEqual(row.email_to, 'huda@requester.test')
        self.assertIn(ticket.number, row.subject)
        self.assertIn(f'/support/{ticket.id}?token={ticket.liwan_portal_token}', row.body_html)
        self.assertIn('Hello,', row.body_html)
        self.assertIn('مرحبًا،', row.body_html)
        self.assertNotIn('Huda Ali', row.body_html)

    def test_the_ack_holds_the_next_step_in_both_languages_and_no_ticket_content(self):
        ticket = self._open()
        [row] = self._rows(ACK_MAIL_KIND, ticket)
        arabic, english = DEFAULT_NEXT_STEPS['issue']
        self.assertIn(arabic, row.body_html)
        self.assertIn(english, row.body_html)
        content = f'{row.subject} {row.body_html}'
        self.assertNotIn('Secret subject line', content)
        self.assertNotIn('Secret description text', content)

    def test_a_tenant_next_step_text_replaces_the_default(self):
        self.env['liwan.helpdesk.request.type']._liwan_save(
            self.company, 'issue', {'next_step_ar': 'خطوتنا التالية', 'next_step_en': 'Our own next step'},
        )
        [row] = self._rows(ACK_MAIL_KIND, self._open())
        self.assertIn('خطوتنا التالية', row.body_html)
        self.assertIn('Our own next step', row.body_html)

    def test_an_agent_ticket_for_a_customer_mails_the_contact_once_without_next_step(self):
        ticket = self._agent_create()
        [row] = self._rows(ACK_MAIL_KIND, ticket)
        self.assertEqual(row.email_to, 'acme@example.test')
        for arabic, english in DEFAULT_NEXT_STEPS.values():
            self.assertNotIn(arabic, row.body_html)
            self.assertNotIn(english, row.body_html)
        self.assertNotIn('Printer is down', f'{row.subject} {row.body_html}')
        self.assertNotIn('It does not print.', row.body_html)

    def test_an_employee_own_request_mails_nothing(self):
        self.as_user(self.requester)
        with patch(SENDER, return_value='no-reply@example.test'):
            response = self.create_ticket()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(self._rows(ACK_MAIL_KIND))

    def test_the_ack_setting_off_sends_no_ack(self):
        self.settings.write({'requester_ack_mail': False})
        self.assertFalse(self._rows(ACK_MAIL_KIND, self._open()))
        self.assertFalse(self._rows(ACK_MAIL_KIND, self._agent_create()))

    def test_no_address_or_no_sender_sends_no_ack(self):
        self.customer.email = False
        ticket = self._open(email='')
        self.assertTrue(ticket)
        self.assertFalse(self._rows(ACK_MAIL_KIND, ticket))
        self.customer.email = 'acme@example.test'
        request_type = self.env['liwan.helpdesk.request.type']._liwan_for(self.company, 'issue')
        with patch(SENDER, return_value=None):
            ticket = self.intake._liwan_open_ticket(self.customer, request_type, OPEN_REQUEST)
        self.assertFalse(self._rows(ACK_MAIL_KIND, ticket))

    def test_a_rolled_back_creation_leaves_no_queued_mail(self):
        before = self._rows(ACK_MAIL_KIND)
        with self.env.cr.savepoint(flush=False) as savepoint:
            self._open()
            self.assertEqual(len(self._rows(ACK_MAIL_KIND)), len(before) + 1)
            savepoint.rollback()
        self.env.invalidate_all()
        self.assertEqual(self._rows(ACK_MAIL_KIND), before)

    def test_an_email_that_does_not_normalize_sends_nothing_and_not_to_the_contact(self):
        ticket = self._open(email=',@x')
        self.assertTrue(ticket)
        self.assertFalse(self._rows(ACK_MAIL_KIND, ticket))
        self._reply(ticket)
        self.assertFalse(self._rows(REPLY_MAIL_KIND, ticket))
        # Normalizing would extract another address from this one.
        ticket = self._open(email='huda,ali@x.test')
        self.assertTrue(ticket)
        self._reply(ticket)
        self.assertFalse(self.env['mail.mail'].sudo().search([
            ('model', '=', 'helpdesk.ticket'), ('res_id', '=', ticket.id),
        ]))
        self.assertFalse(self.env['mail.mail'].sudo().search([('email_to', 'ilike', 'acme@example.test')]))

    def test_a_workspace_that_may_not_act_outward_opens_the_ticket_and_queues_no_ack(self):
        profile = self.env.ref('liwan_platform.tenant_profile')
        profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({
            'status': 'suspended', 'suspension_reason': 'non_payment',
        })
        ticket = self._open()
        self.assertTrue(ticket)
        self.assertFalse(self._rows(ACK_MAIL_KIND, ticket))

    def test_mails_of_an_intake_ticket_hold_none_of_the_caller_name_or_subject(self):
        ticket = self._open(name='Huda http://evil.example', subject='Visit http://evil.example')
        stages = self.team._get_applicable_stages()
        middle, closed = stages.filtered(lambda item: not item.closed)[1], stages.filtered('closed')[:1]
        with patch(SENDER, return_value='no-reply@example.test'):
            ticket.write({'stage_id': middle.id})
            ticket.write({'stage_id': closed.id})
        for kind in (ACK_MAIL_KIND, STAGE_MAIL_KIND, CLOSED_MAIL_KIND):
            [row] = self._rows(kind, ticket)
            self.assertEqual(row.email_to, 'huda@requester.test')
            content = f'{row.subject} {row.body_html}'
            self.assertIn(ticket.number, content)
            self.assertIn('Hello,', row.body_html)
            self.assertNotIn('evil.example', content)
            self.assertNotIn('Acme customer', row.body_html)

    def test_the_ack_link_opens_its_ticket_and_no_other(self):
        ticket = self._open()
        other = self._open(subject='Another')
        [row] = self._rows(ACK_MAIL_KIND, ticket)
        ticket_id, token = re.search(r'/support/(\d+)\?token=([\w-]+)', row.body_html).groups()
        self.assertEqual(int(ticket_id), ticket.id)
        base = '/api/v1/public/helpdesk/tickets'
        self.assertEqual(self.url_open(f'{base}/{ticket.id}?token={token}').status_code, 200)
        self.assertEqual(self.url_open(f'{base}/{other.id}?token={token}').status_code, 404)

    # ------------------------------------------------------------------ reply notice

    def _reply(self, ticket, body='We fixed the printer.'):
        self.as_user(self.agent)
        with patch(SENDER, return_value='no-reply@example.test'):
            response = self.api(
                'POST', f'/api/v1/helpdesk/tickets/{ticket.id}/messages', json={'body': body, 'internal': False},
            )
        self.assertEqual(response.status_code, 200, response.text)

    def test_the_reply_setting_off_sends_no_reply_notice(self):
        ticket = self._agent_create()
        self.settings.write({'requester_reply_mail': False})
        self._reply(ticket)
        self.assertFalse(self._rows(REPLY_MAIL_KIND, ticket))
        self.assertEqual(len(self._rows(ACK_MAIL_KIND, ticket)), 1, 'the ack has its own setting')

    def test_the_requester_own_reply_sends_nothing(self):
        self.as_user(self.requester)
        with patch(SENDER, return_value='no-reply@example.test'):
            body = self.ticket_body()
            response = self.api('POST', f'/api/v1/helpdesk/tickets/{body["id"]}/messages', json={'body': 'Thanks'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(self._rows(REPLY_MAIL_KIND))
        self.assertFalse(self._rows(ACK_MAIL_KIND))

    def test_a_reply_on_an_intake_ticket_goes_to_the_requester(self):
        ticket = self._open()
        self._reply(ticket)
        [row] = self._rows(REPLY_MAIL_KIND, ticket)
        self.assertEqual(row.email_to, 'huda@requester.test')


@tagged('post_install', '-at_install', 'liwan')
class HelpdeskRequesterMailRouteTest(IntakeCase):

    def test_the_route_as_the_machine_identity_queues_one_ack_for_the_requester(self):
        self.customer.email = 'acme@example.test'
        with patch(SENDER, return_value='no-reply@example.test'):
            ticket = self.opened(self.call())
        [row] = self.env['mail.mail'].sudo().search([
            ('model', '=', 'helpdesk.ticket'), ('res_id', '=', ticket.id), ('liwan_kind', '=', ACK_MAIL_KIND),
        ])
        self.assertEqual(row.email_to, 'huda@customer.test')

    def test_an_unusable_requester_email_still_opens_the_ticket_and_mails_nobody(self):
        self.customer.email = 'acme@example.test'
        with patch(SENDER, return_value='no-reply@example.test'):
            response = self.call(request_body(user={'name': 'Huda Ali', 'email': ',@x', 'login': 'huda'}))
        ticket = self.opened(response)
        self.assertFalse(self.env['mail.mail'].sudo().search([
            ('model', '=', 'helpdesk.ticket'), ('res_id', '=', ticket.id),
        ]))
