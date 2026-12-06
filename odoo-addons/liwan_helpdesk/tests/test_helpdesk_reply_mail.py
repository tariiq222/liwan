# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Replies and stage changes reach the customer through the tenant mail contract, never as stock mail."""
from unittest.mock import patch

from odoo.tests import tagged

from .common import LiwanHelpdeskCase, set_feature
from odoo.addons.liwan_helpdesk.models.helpdesk_service import (
    CLOSED_MAIL_KIND,
    REPLY_MAIL_KIND,
    STAGE_MAIL_KIND,
)

SENDER = 'odoo.addons.liwan_notify.models.mail_send.LiwanMailSend._liwan_sender'


@tagged('post_install', '-at_install', 'liwan')
class HelpdeskReplyMailTest(LiwanHelpdeskCase):

    def setUp(self):
        super().setUp()
        self.customer = self.env['res.partner'].create({
            'name': 'Acme customer', 'liwan_party': True, 'email': 'acme@example.test',
        })
        self.as_user(self.agent)
        self.ticket = self.env['helpdesk.ticket'].browse(self.ticket_body(customer_id=self.customer.id)['id'])

    def _comment(self, internal=False, body='We fixed the printer.'):
        with patch(SENDER, return_value='no-reply@example.test'):
            response = self.api(
                'POST', f'/api/v1/helpdesk/tickets/{self.ticket.id}/messages',
                json={'body': body, 'internal': internal},
            )
        self.assertEqual(response.status_code, 200, response.text)

    def _rows(self, kind):
        return self.env['mail.mail'].sudo().search([
            ('model', '=', 'helpdesk.ticket'), ('res_id', '=', self.ticket.id), ('liwan_kind', '=', kind),
        ])

    def _stock_rows(self):
        return self.env['mail.mail'].sudo().search([
            ('model', '=', 'helpdesk.ticket'), ('res_id', '=', self.ticket.id), ('liwan_kind', '=', False),
        ])

    def test_a_public_reply_is_mailed_to_the_customer(self):
        self._comment()
        [row] = self._rows(REPLY_MAIL_KIND)
        self.assertEqual(row.email_to, 'acme@example.test')
        self.assertIn(self.ticket.number, row.subject)
        self.assertIn('We fixed the printer.', row.body_html)
        self.assertIn(f'/support/{self.ticket.id}?token=', row.body_html)
        content = f'{row.subject} {row.body_html}'.lower()
        self.assertNotIn('odoo', content)
        self.assertNotIn('/mail/view', content)
        self.assertFalse(self._stock_rows())

    def test_the_link_is_left_out_when_the_page_is_off(self):
        set_feature(self, 'helpdesk.portal', False)
        self._comment()
        [row] = self._rows(REPLY_MAIL_KIND)
        self.assertNotIn('/support/', row.body_html)

    def test_an_internal_note_sends_nothing(self):
        self._comment(internal=True)
        self.assertFalse(self._rows(REPLY_MAIL_KIND))
        self.assertFalse(self._stock_rows())

    def test_no_customer_address_or_no_sender_skips_the_mail_and_keeps_the_reply(self):
        self.customer.email = 'not an address'
        self._comment()
        self.assertFalse(self._rows(REPLY_MAIL_KIND))
        self.customer.email = 'acme@example.test'
        with patch(SENDER, return_value=None):
            self.api(
                'POST', f'/api/v1/helpdesk/tickets/{self.ticket.id}/messages',
                json={'body': 'No sender', 'internal': False},
            )
        self.assertFalse(self._rows(REPLY_MAIL_KIND))
        self.assertEqual(len(self.ticket.message_ids.filtered(lambda item: item.message_type == 'comment')), 2)

    def _stages(self):
        stages = self.team._get_applicable_stages()
        return stages.filtered(lambda item: not item.closed)[1], stages.filtered('closed')[:1]

    def _move(self, stage, sender='no-reply@example.test'):
        with patch(SENDER, return_value=sender):
            response = self.as_user(self.supervisor).api(
                'POST', f'/api/v1/helpdesk/tickets/{self.ticket.id}/stage', json={'stage_id': stage.id},
            )
        self.assertEqual(response.status_code, 200, response.text)

    def _templated(self, stage, xmlid):
        stage.mail_template_id = self.env.ref(xmlid)

    def test_a_stage_with_a_template_mails_the_customer(self):
        middle, _closed = self._stages()
        self._templated(middle, 'helpdesk_mgmt.changed_stage_template')
        self._move(middle)
        [row] = self._rows(STAGE_MAIL_KIND)
        self.assertEqual(row.email_to, 'acme@example.test')
        content = f'{row.subject} {row.body_html}'
        self.assertIn(self.ticket.number, content)
        self.assertIn(middle.name, row.body_html)
        self.assertIn(f'/support/{self.ticket.id}?token=', row.body_html)
        self.assertNotIn('odoo', content.lower())
        self.assertFalse(self._stock_rows())

    def test_a_closed_stage_with_a_template_sends_the_closed_kind(self):
        _middle, closed = self._stages()
        self._templated(closed, 'helpdesk_mgmt.closed_ticket_template')
        self._move(closed)
        [row] = self._rows(CLOSED_MAIL_KIND)
        self.assertNotIn('odoo', f'{row.subject} {row.body_html}'.lower())
        self.assertFalse(self._rows(STAGE_MAIL_KIND))
        self.assertFalse(self._stock_rows())

    def test_a_stage_without_a_template_sends_nothing(self):
        middle, _closed = self._stages()
        middle.mail_template_id = False
        self._move(middle)
        self.assertFalse(self._rows(STAGE_MAIL_KIND))
        self.assertFalse(self._stock_rows())

    def test_a_stage_move_never_fails_when_the_mail_is_skipped(self):
        middle, _closed = self._stages()
        self._templated(middle, 'helpdesk_mgmt.changed_stage_template')
        self.customer.email = 'not an address'
        self._move(middle)
        self.assertFalse(self._rows(STAGE_MAIL_KIND))
        self.assertEqual(self.ticket.stage_id, middle)
        self.customer.email = 'acme@example.test'
        _stage, closed = self._stages()
        self._templated(closed, 'helpdesk_mgmt.closed_ticket_template')
        self._move(closed, sender=None)
        self.assertFalse(self._rows(CLOSED_MAIL_KIND))
        self.assertTrue(self.ticket.stage_id.closed)

    def test_an_internal_customer_is_not_mailed_on_a_stage_move(self):
        middle, _closed = self._stages()
        self._templated(middle, 'helpdesk_mgmt.changed_stage_template')
        self.ticket.partner_id = self.agent.partner_id
        self.agent.partner_id.email = 'agent@example.test'
        self._move(middle)
        self.assertFalse(self._rows(STAGE_MAIL_KIND))
