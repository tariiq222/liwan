# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Message template registration and email rendering for Support Desk stage and closing emails."""
from unittest.mock import patch

from markupsafe import Markup

from odoo.tests import tagged

from .common import LiwanHelpdeskCase, set_feature
from odoo.addons.liwan_helpdesk.models.helpdesk_service import (
    CLOSED_MAIL_KIND,
    STAGE_MAIL_KIND,
)

SENDER = 'odoo.addons.liwan_notify.models.mail_send.LiwanMailSend._liwan_sender'
DESCRIPTOR_KEYS = frozenset({
    'key', 'owner', 'app', 'feature_key', 'channels', 'auto_channels',
    'title_ar', 'title_en', 'description_ar', 'description_en', 'variables',
    'default_subject_ar', 'default_subject_en',
    'default_body_ar', 'default_body_en',
    'default_sms_ar', 'default_sms_en',
})
VARIABLE_KEYS = frozenset({'key', 'label_ar', 'label_en', 'sample_ar', 'sample_en'})


@tagged('post_install', '-at_install', 'liwan')
class TestHelpdeskMailTemplates(LiwanHelpdeskCase):

    def setUp(self):
        super().setUp()
        set_feature(self, 'helpdesk.portal', True)
        self.customer = self.env['res.partner'].create({
            'name': 'Acme customer', 'liwan_party': True, 'email': 'acme@example.test',
        })

    def _create_ticket(self, **values):
        self.as_user(self.agent)
        body = self.ticket_body(customer_id=self.customer.id, **values)
        return self.env['helpdesk.ticket'].browse(body['id'])

    def _stages(self, team=None):
        stages = (team or self.team)._get_applicable_stages()
        return stages.filtered(lambda item: not item.closed)[1], stages.filtered('closed')[:1]

    def _move(self, ticket, stage):
        with patch(SENDER, return_value='no-reply@example.test'):
            response = self.as_user(self.supervisor).api(
                'POST', f'/api/v1/helpdesk/tickets/{ticket.id}/stage', json={'stage_id': stage.id},
            )
        self.assertEqual(response.status_code, 200, response.text)

    def _rows(self, ticket, kind):
        return self.env['mail.mail'].search([
            ('model', '=', 'helpdesk.ticket'),
            ('res_id', '=', ticket.id),
            ('liwan_kind', '=', kind),
        ])

    def test_helpdesk_templates_are_registered_with_expected_descriptors(self):
        descriptors = {
            item['key']: item
            for item in self.env['liwan.message.template.registry']._liwan_message_templates()
        }
        for key in (STAGE_MAIL_KIND, CLOSED_MAIL_KIND):
            with self.subTest(key=key):
                self.assertIn(key, descriptors)
                item = descriptors[key]
                self.assertEqual(set(item), DESCRIPTOR_KEYS)
                self.assertEqual(item['owner'], 'liwan_helpdesk')
                self.assertEqual(item['app'], 'helpdesk')
                self.assertEqual(item['feature_key'], 'helpdesk.enabled')
                self.assertEqual(item['channels'], ('email', 'sms'))
                self.assertEqual(item['auto_channels'], ('email',))
                self.assertEqual(
                    tuple(var['key'] for var in item['variables']),
                    ('company', 'number', 'reference', 'stage'),
                )
                for var in item['variables']:
                    self.assertEqual(set(var), VARIABLE_KEYS)

    def test_customized_stage_changed_template_renders_and_falls_back_after_unlink(self):
        template = self.env['liwan.message.template'].create({
            'company_id': self.company.id,
            'template_key': STAGE_MAIL_KIND,
            'subject_ar': 'تحديث التذكرة {{number}}',
            'subject_en': 'Ticket {{number}} update',
            'body_ar': 'لدى {{company}}: التذكرة {{reference}} الآن في {{stage}}.',
            'body_en': 'At {{company}}: ticket {{reference}} moved to {{stage}}.',
            'revision': 1,
        })
        ticket = self._create_ticket(subject='Printer <script>x</script>')
        middle, _closed = self._stages()
        self._move(ticket, middle)
        [row] = self._rows(ticket, STAGE_MAIL_KIND)
        body = str(row.body_html)
        self.assertIn(f'تحديث التذكرة {ticket.number}', row.subject)
        self.assertIn(f'Ticket {ticket.number} update', row.subject)
        self.assertIn('&lt;script&gt;x&lt;/script&gt;', body)
        self.assertNotIn('<script>x</script>', body)
        self.assertIn(middle.name, body)
        self.assertIn(self.company.name, body)
        self.assertIn('<div dir="rtl">', body)
        self.assertIn('<div dir="ltr">', body)
        self.assertIn('<hr/>', body)
        self.assertNotIn('<p><p>', body)
        self.assertIn(f'/support/{ticket.id}?token=', body)

        template.unlink()
        second = self._create_ticket(subject='Scanner issue')
        self._move(second, middle)
        [default_row] = self._rows(second, STAGE_MAIL_KIND)
        self.assertEqual(
            default_row.subject,
            f'تغيّرت حالة طلبك {second.number} / Your request {second.number} changed status',
        )
        self.assertIn('Hello Acme customer,', str(default_row.body_html))

    def test_customized_closed_template_renders_and_preserves_company_isolation(self):
        self.env['liwan.message.template'].create({
            'company_id': self.company.id,
            'template_key': CLOSED_MAIL_KIND,
            'subject_ar': 'أُغلقت تذكرتك {{number}}',
            'subject_en': 'Ticket {{number}} resolved',
            'body_ar': 'أنهت {{company}} معالجة {{reference}} ({{stage}}).',
            'body_en': '{{company}} resolved {{reference}} ({{stage}}).',
            'revision': 1,
        })
        ticket = self._create_ticket()
        _middle, closed = self._stages()
        self._move(ticket, closed)
        [row] = self._rows(ticket, CLOSED_MAIL_KIND)
        body = str(row.body_html)
        self.assertIn(f'أُغلقت تذكرتك {ticket.number}', row.subject)
        self.assertIn(f'Ticket {ticket.number} resolved', row.subject)
        self.assertIn(f'{self.company.name} resolved {ticket.number}: {ticket.name}', body)
        self.assertNotIn('<p><p>', body)
        self.assertIn(f'/support/{ticket.id}?token=', body)

        # Another company is unaffected by self.company's template.
        other_customer = self.env['res.partner'].create({
            'name': 'Other customer', 'liwan_party': True, 'email': 'other@example.test',
            'company_id': self.other_company.id,
        })
        other_stages = self.other_team._get_applicable_stages()
        other_open = other_stages.filtered(lambda item: not item.closed)[:1]
        other_closed = other_stages.filtered('closed')[:1]
        other_ticket = self.env['helpdesk.ticket'].with_company(self.other_company).create({
            'name': 'Other company issue',
            'description': 'Details',
            'company_id': self.other_company.id,
            'team_id': self.other_team.id,
            'stage_id': other_open.id,
            'partner_id': other_customer.id,
            'liwan_portal_token': 'other-company-token',
        })
        with patch(SENDER, return_value='no-reply@example.test'):
            other_ticket.write({'stage_id': other_closed.id})
        [other_row] = self._rows(other_ticket, CLOSED_MAIL_KIND)
        self.assertEqual(
            other_row.subject,
            f'تم إغلاق طلبك {other_ticket.number} / Your request {other_ticket.number} is closed',
        )
        self.assertNotIn('resolved', other_row.subject)

    def test_customized_stage_template_still_hides_intake_subject_via_reference(self):
        self.env['liwan.message.template'].create({
            'company_id': self.company.id,
            'template_key': STAGE_MAIL_KIND,
            'subject_ar': 'تحديث {{number}}',
            'subject_en': 'Update {{number}}',
            'body_ar': 'المرجع {{reference}} أصبح {{stage}}.',
            'body_en': 'Ref {{reference}} is now {{stage}}.',
            'revision': 1,
        })
        stages = self.team._get_applicable_stages()
        first_open, second_open = stages.filtered(lambda item: not item.closed)[:2]
        ticket = self.env['helpdesk.ticket'].create({
            'name': 'Secret caller subject',
            'description': 'Secret caller body',
            'company_id': self.company.id,
            'team_id': self.team.id,
            'stage_id': first_open.id,
            'partner_id': self.customer.id,
            'liwan_requester_email': 'intake@requester.test',
            'liwan_portal_token': 'intake-token-123',
        })
        with patch(SENDER, return_value='no-reply@example.test'):
            ticket.write({'stage_id': second_open.id})
        [row] = self._rows(ticket, STAGE_MAIL_KIND)
        content = f'{row.subject} {row.body_html}'
        self.assertEqual(row.email_to, 'intake@requester.test')
        self.assertIn(ticket.number, content)
        self.assertNotIn('Secret caller subject', content)

    def test_single_language_customized_stage_mail_omits_empty_section_and_separator(self):
        ticket = self._create_ticket()
        middle, _closed = self._stages()
        rendered = {
            'subject': f'تحديث عربي {ticket.number}',
            'subject_ar': f'تحديث عربي {ticket.number}',
            'subject_en': '',
            'body_ar_html': Markup('<p>تم تحديث التذكرة.</p>'),
            'body_en_html': Markup(''),
            'body_ar_text': 'تم تحديث التذكرة.',
            'body_en_text': '',
        }
        with patch.object(
            type(self.env['liwan.message.template.registry']),
            '_liwan_render_email',
            return_value=rendered,
        ):
            self._move(ticket, middle)
        [row] = self._rows(ticket, STAGE_MAIL_KIND)
        body = str(row.body_html)
        self.assertEqual(row.subject, f'تحديث عربي {ticket.number}')
        self.assertIn('<div dir="rtl">', body)
        self.assertNotIn('<div dir="ltr">', body)
        self.assertNotIn('<hr/>', body)
        self.assertNotIn('<p><p>', body)
        self.assertIn(f'/support/{ticket.id}?token=', body)
