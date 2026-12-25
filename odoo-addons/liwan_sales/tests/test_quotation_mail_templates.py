# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Message template registration and email rendering for Sales quotations and order confirmations."""
from unittest.mock import patch

from markupsafe import Markup

from odoo.tests import tagged

from .common import FAKE_PDF, QuotationCase
from odoo.addons.liwan_sales.models.quotation_document import (
    MAIL_KIND_CONFIRMATION,
    MAIL_KIND_QUOTATION,
)

DESCRIPTOR_KEYS = frozenset({
    'key', 'owner', 'app', 'feature_key', 'channels', 'auto_channels',
    'title_ar', 'title_en', 'description_ar', 'description_en', 'variables',
    'default_subject_ar', 'default_subject_en',
    'default_body_ar', 'default_body_en',
    'default_sms_ar', 'default_sms_en',
})
VARIABLE_KEYS = frozenset({'key', 'label_ar', 'label_en', 'sample_ar', 'sample_en'})


@tagged('post_install', '-at_install', 'liwan')
class TestQuotationMailTemplates(QuotationCase):

    def _new_mails(self, before_ids, kind):
        return self.env['mail.mail'].search([
            ('id', 'not in', before_ids),
            ('model', '=', 'sale.order'),
            ('liwan_kind', '=', kind),
        ])

    def test_sales_templates_are_registered_with_expected_descriptors(self):
        descriptors = {
            item['key']: item
            for item in self.env['liwan.message.template.registry']._liwan_message_templates()
        }
        for key in (MAIL_KIND_QUOTATION, MAIL_KIND_CONFIRMATION):
            with self.subTest(key=key):
                self.assertIn(key, descriptors)
                item = descriptors[key]
                self.assertEqual(set(item), DESCRIPTOR_KEYS)
                self.assertEqual(item['owner'], 'liwan_sales')
                self.assertEqual(item['app'], 'sales')
                self.assertEqual(item['feature_key'], 'sales.enabled')
                self.assertEqual(item['channels'], ('email', 'sms'))
                self.assertEqual(item['auto_channels'], ('email',))
                self.assertEqual(
                    tuple(var['key'] for var in item['variables']),
                    ('customer', 'company', 'number'),
                )
                for var in item['variables']:
                    self.assertEqual(set(var), VARIABLE_KEYS)

    def test_customized_quotation_template_renders_and_falls_back_after_unlink(self):
        template = self.env['liwan.message.template'].create({
            'company_id': self.company.id,
            'template_key': MAIL_KIND_QUOTATION,
            'subject_ar': 'عرض خاص {{number}}',
            'subject_en': 'Special quote {{number}}',
            'body_ar': 'تحية إلى {{customer}} من {{company}} بخصوص {{number}}.',
            'body_en': 'Greetings {{customer}} from {{company}} regarding {{number}}.',
            'revision': 1,
        })
        order = self.quotation(customer='Almadar <script>x</script>')
        before = self.env['mail.mail'].search([]).ids
        self.send_via_api(self.agent, order.id)
        order.invalidate_recordset()
        [mail] = self._new_mails(before, MAIL_KIND_QUOTATION)
        body = str(mail.body_html)
        self.assertIn(f'عرض خاص {order.name}', mail.subject)
        self.assertIn(f'Special quote {order.name}', mail.subject)
        self.assertIn('&lt;script&gt;x&lt;/script&gt;', body)
        self.assertNotIn('<script>x</script>', body)
        self.assertIn(self.company.name, body)
        self.assertIn(order.name, body)
        self.assertIn('<div dir="rtl">', body)
        self.assertIn('<div dir="ltr">', body)
        self.assertIn('<hr/>', body)
        self.assertNotIn('<p><p>', body)
        self.assertIn(f'{order.get_base_url()}/quote/{order.id}?access_token={order.access_token}', body)
        self.assertEqual(len(mail.attachment_ids), 1)
        self.assertEqual((mail.attachment_ids.mimetype, mail.attachment_ids.raw), ('application/pdf', FAKE_PDF))

        # Another company (branch) keeps the uncustomized default.
        branch_order = self.quotation(self.in_branch)
        before = self.env['mail.mail'].search([]).ids
        self.send_via_api(self.in_branch.agent, branch_order.id)
        [branch_mail] = self._new_mails(before, MAIL_KIND_QUOTATION)
        self.assertEqual(branch_mail.subject, f'عرض سعر {branch_order.name} / Quotation {branch_order.name}')
        self.assertNotIn('Special quote', branch_mail.subject)

        # Removing the company template restores the default copy.
        template.unlink()
        before = self.env['mail.mail'].search([]).ids
        self.send_via_api(self.agent, order.id)
        [default_mail] = self._new_mails(before, MAIL_KIND_QUOTATION)
        self.assertEqual(default_mail.subject, f'عرض سعر {order.name} / Quotation {order.name}')
        self.assertIn('sent you quotation', str(default_mail.body_html))

    def test_customized_order_confirmation_template_renders_and_falls_back_after_unlink(self):
        order = self.sent()
        template = self.env['liwan.message.template'].create({
            'company_id': self.company.id,
            'template_key': MAIL_KIND_CONFIRMATION,
            'subject_ar': 'تم اعتماد طلبك {{number}}',
            'subject_en': 'Approved order {{number}}',
            'body_ar': 'شكرًا {{customer}}، اعتمدت {{company}} الطلب {{number}}.',
            'body_en': 'Thanks {{customer}}, {{company}} approved order {{number}}.',
            'revision': 1,
        })
        doc = self.env['liwan.sales.document'].with_user(self.agent)
        before = self.env['mail.mail'].search([]).ids
        mail = doc._liwan_queue_confirmation_mail(order.with_user(self.agent))
        self.assertEqual(mail, self._new_mails(before, MAIL_KIND_CONFIRMATION))
        body = str(mail.body_html)
        self.assertIn(f'تم اعتماد طلبك {order.name}', mail.subject)
        self.assertIn(f'Approved order {order.name}', mail.subject)
        self.assertIn(f'اعتمدت {self.company.name} الطلب {order.name}', body)
        self.assertIn(f'{self.company.name} approved order {order.name}', body)
        self.assertIn('<div dir="rtl">', body)
        self.assertIn('<div dir="ltr">', body)
        self.assertIn('<hr/>', body)
        self.assertNotIn('<p><p>', body)
        self.assertIn(f'/quote/{order.id}?access_token={order.access_token}', body)

        template.unlink()
        before = self.env['mail.mail'].search([]).ids
        default_mail = doc._liwan_queue_confirmation_mail(order.with_user(self.agent))
        self.assertEqual(default_mail, self._new_mails(before, MAIL_KIND_CONFIRMATION))
        self.assertEqual(default_mail.subject, f'تأكيد الطلب {order.name} / Order {order.name} confirmed')
        self.assertIn('confirmed your order', str(default_mail.body_html))

    def test_single_language_customized_quotation_omits_empty_section_and_separator(self):
        order = self.quotation()
        rendered = {
            'subject': f'عرض مخصص {order.name}',
            'subject_ar': f'عرض مخصص {order.name}',
            'subject_en': '',
            'body_ar_html': Markup('<p>نص عربي مخصص للعرض.</p>'),
            'body_en_html': Markup(''),
            'body_ar_text': 'نص عربي مخصص للعرض.',
            'body_en_text': '',
        }
        before = self.env['mail.mail'].search([]).ids
        with patch.object(
            type(self.env['liwan.message.template.registry']),
            '_liwan_render_email',
            return_value=rendered,
        ):
            self.send_via_api(self.agent, order.id)
        order.invalidate_recordset()
        [mail] = self._new_mails(before, MAIL_KIND_QUOTATION)
        body = str(mail.body_html)
        self.assertEqual(mail.subject, f'عرض مخصص {order.name}')
        self.assertIn('<div dir="rtl">', body)
        self.assertNotIn('<div dir="ltr">', body)
        self.assertNotIn('<hr/>', body)
        self.assertNotIn('<p><p>', body)
        self.assertIn(f'/quote/{order.id}?access_token={order.access_token}', body)
        self.assertEqual(len(mail.attachment_ids), 1)
