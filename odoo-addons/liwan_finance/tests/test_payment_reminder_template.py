# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Message template registration and rendering for Finance payment reminders."""
from datetime import date
from unittest.mock import patch

from markupsafe import Markup, escape

from odoo import Command
from odoo.tests import tagged
from odoo.tools import format_amount

from .common import LiwanFinanceCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_finance.models.payment_reminder import MAIL_KIND

SENDER = 'no-reply@liwanos.example'
TODAY = date(2026, 11, 20)
EXPECTED_VARIABLES = {'company_name', 'customer_name', 'number', 'amount', 'due_date'}


@tagged('post_install', '-at_install', 'liwan')
class TestPaymentReminderTemplate(LiwanFinanceCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ir.config_parameter'].set_param('mail.default.from', SENDER)
        cls.customer = cls.env['res.partner'].create({
            'name': 'Template Reminder Customer',
            'email': 'template-customer@example.com',
            'liwan_party': True,
        })
        cls.reminders = cls.env['liwan.finance.payment.reminder']
        cls.template_registry = cls.env['liwan.message.template.registry']

    def enable_reminders(self, company=None):
        row = self.env['liwan.finance.settings'].search([('company_id', '=', (company or self.company).id)])
        row.write({'payment_reminders_enabled': True})

    def new_invoice(self, due='2026-11-20', company=None, partner=None):
        move = self.env['account.move'].with_company(company or self.company).create({
            'move_type': 'out_invoice',
            'partner_id': (partner or self.customer).id,
            'invoice_date': '2026-10-18',
            'invoice_date_due': due,
            'invoice_line_ids': [Command.create({
                'name': 'Consulting', 'quantity': 1, 'price_unit': 1000, 'tax_ids': [],
            })],
        })
        move.action_post()
        return move

    def run_reminders(self, today=TODAY):
        with patch.object(type(self.reminders), '_liwan_today', lambda _self, _company: today), \
                patch.object(type(self.env['ir.cron']), '_commit_progress', return_value=float('inf')):
            self.reminders._liwan_run_payment_reminders()

    def mails(self, move):
        return self.env['mail.mail'].search([
            ('model', '=', 'account.move'), ('res_id', '=', move.id), ('liwan_kind', '=', MAIL_KIND),
        ])

    def customize(self, company=None, **overrides):
        values = {
            'company_id': (company or self.company).id,
            'template_key': MAIL_KIND,
            'subject_ar': 'إشعار مخصص للفاتورة {{number}}',
            'subject_en': 'Custom notice for {{number}}',
            'body_ar': 'أهلًا {{customer_name}}، فاتورتكم {{number}} من {{company_name}} بمبلغ {{amount}} تستحق في {{due_date}}.',
            'body_en': 'Dear {{customer_name}}, invoice {{number}} from {{company_name}} for {{amount}} is due {{due_date}}.',
            **overrides,
        }
        return self.env['liwan.message.template'].create(values)

    def test_payment_reminder_is_registered_in_template_registry(self):
        templates = self.template_registry._liwan_template_map()
        self.assertIn(MAIL_KIND, templates)
        descriptor = templates[MAIL_KIND]
        self.assertEqual(descriptor['key'], MAIL_KIND)
        self.assertEqual(descriptor['owner'], 'liwan_finance')
        self.assertEqual(descriptor['app'], 'finance')
        self.assertEqual(descriptor['feature_key'], 'finance.enabled')
        self.assertEqual(descriptor['channels'], ('email', 'sms'))
        self.assertEqual(descriptor['auto_channels'], ('email',))
        for field_name in (
            'title_ar', 'title_en', 'description_ar', 'description_en',
            'default_subject_ar', 'default_subject_en', 'default_body_ar', 'default_body_en',
            'default_sms_ar', 'default_sms_en',
        ):
            self.assertTrue(descriptor[field_name], field_name)
        self.assertEqual({var['key'] for var in descriptor['variables']}, EXPECTED_VARIABLES)
        for variable in descriptor['variables']:
            for attr in ('label_ar', 'label_en', 'sample_ar', 'sample_en'):
                self.assertTrue(variable[attr], (variable['key'], attr))
        self.assertIsNone(self.template_registry._liwan_render_email(MAIL_KIND, {
            'company_name': self.company.name,
            'customer_name': self.customer.name,
            'number': 'INV/2026/0001',
            'amount': '1,000.00 SAR',
            'due_date': '2026-11-20',
        }, company=self.company))

    def test_uncustomized_reminder_keeps_default_qweb_subject_and_body(self):
        set_probe_feature(self, key='payments.enabled', enabled=True)
        self.enable_reminders()
        move = self.new_invoice()
        self.run_reminders()
        mail = self.mails(move)
        self.assertEqual(len(mail), 1)
        self.assertEqual(mail.subject, f'تذكير بالدفع: {move.name} / Payment reminder: {move.name}')
        body = str(mail.body_html)
        self.assertIn('تذكير من', body)
        self.assertIn('تستحق الفاتورة اليوم.', body)
        self.assertIn('A reminder from', body)
        self.assertIn('Due today.', body)
        self.assertIn(f'/pay/invoice/{move.id}?access_token=', body)

    def test_customized_subject_and_body_are_used_in_queued_mail(self):
        set_probe_feature(self, key='payments.enabled', enabled=False)
        self.customize()
        self.enable_reminders(self.company)
        self.enable_reminders(self.other_company)
        move = self.new_invoice(company=self.company)
        other_move = self.new_invoice(company=self.other_company)
        self.run_reminders()

        mail = self.mails(move)
        self.assertEqual(len(mail), 1)
        expected_amount = format_amount(self.env, move.amount_residual, move.currency_id)
        rendered = self.template_registry._liwan_render_email(MAIL_KIND, {
            'company_name': self.company.name,
            'customer_name': self.customer.name,
            'number': move.name,
            'amount': expected_amount,
            'due_date': '2026-11-20',
        }, company=self.company)
        self.assertIsNotNone(rendered)
        self.assertEqual(mail.subject, rendered['subject'])
        self.assertIn(f'إشعار مخصص للفاتورة {move.name}', mail.subject)
        self.assertIn(f'Custom notice for {move.name}', mail.subject)

        body = str(mail.body_html)
        self.assertIn('<div dir="rtl">', body)
        self.assertIn('<hr/>', body)
        self.assertIn('<div dir="ltr">', body)
        self.assertIn(f'أهلًا {self.customer.name}', body)
        self.assertIn(f'Dear {self.customer.name}', body)
        self.assertIn(self.company.name, body)
        self.assertIn(move.name, body)
        self.assertIn(expected_amount, body)
        self.assertIn('2026-11-20', body)
        self.assertNotIn('تستحق الفاتورة اليوم.', body)
        self.assertNotIn('Due today.', body)

        # Another company without a customization row keeps the uncustomized default.
        other_mail = self.mails(other_move)
        self.assertEqual(len(other_mail), 1)
        self.assertEqual(other_mail.subject, f'تذكير بالدفع: {other_move.name} / Payment reminder: {other_move.name}')
        self.assertIn('Due today.', str(other_mail.body_html))

    def test_html_injection_in_custom_template_and_values_is_escaped(self):
        tpl_payload = '<script>alert(1)</script>'
        val_payload = '<img src=x onerror=alert(2)>'
        partner = self.env['res.partner'].create({
            'name': f'Customer {val_payload}',
            'email': 'xss-customer@example.com',
            'liwan_party': True,
        })
        self.customize(
            body_ar=f'{tpl_payload} مرحبًا {{{{customer_name}}}} للفاتورة {{{{number}}}}',
            body_en=f'{tpl_payload} Hello {{{{customer_name}}}} for {{{{number}}}}',
        )
        self.enable_reminders()
        move = self.new_invoice(partner=partner)
        self.run_reminders()
        body = str(self.mails(move).body_html)
        self.assertNotIn(tpl_payload, body)
        self.assertNotIn(val_payload, body)
        self.assertIn(str(escape(tpl_payload)), body)
        self.assertIn(str(escape(val_payload)), body)

    def test_pay_link_is_preserved_when_payable_and_omitted_when_not(self):
        self.customize(
            body_ar='يرجى سداد الفاتورة {{number}}.',
            body_en='Please settle invoice {{number}}.',
        )
        self.enable_reminders()

        set_probe_feature(self, key='payments.enabled', enabled=True)
        payable_move = self.new_invoice()
        self.run_reminders()
        payable_body = str(self.mails(payable_move).body_html)
        self.assertIn(f'يرجى سداد الفاتورة {payable_move.name}.', payable_body)
        self.assertIn(f'Please settle invoice {payable_move.name}.', payable_body)
        self.assertIn(f'/pay/invoice/{payable_move.id}?access_token=', payable_body)
        self.assertIn('ادفع الآن', payable_body)
        self.assertIn('Pay now', payable_body)

        # Single-language rendered block omits the empty language block and divider, keeping its pay CTA.
        ar_only_body = str(self.reminders._liwan_custom_body({
            'subject': 'تذكير',
            'subject_ar': 'تذكير',
            'subject_en': '',
            'body_ar_html': Markup('<p>تذكير عربي فقط</p>'),
            'body_en_html': Markup(''),
            'body_ar_text': 'تذكير عربي فقط',
            'body_en_text': '',
        }, payable_move, pay_open=True))
        self.assertIn('<div dir="rtl">', ar_only_body)
        self.assertIn('تذكير عربي فقط', ar_only_body)
        self.assertIn('ادفع الآن', ar_only_body)
        self.assertIn(f'/pay/invoice/{payable_move.id}?access_token=', ar_only_body)
        self.assertNotIn('<div dir="ltr">', ar_only_body)
        self.assertNotIn('<hr/>', ar_only_body)

        set_probe_feature(self, key='payments.enabled', enabled=False)
        unpayable_move = self.new_invoice()
        self.run_reminders()
        unpayable_body = str(self.mails(unpayable_move).body_html)
        self.assertIn(f'يرجى سداد الفاتورة {unpayable_move.name}.', unpayable_body)
        self.assertNotIn('/pay/invoice/', unpayable_body)
        self.assertNotIn('ادفع الآن', unpayable_body)
        self.assertNotIn('Pay now', unpayable_body)

    def test_unlinking_customization_falls_back_to_default(self):
        set_probe_feature(self, key='payments.enabled', enabled=False)
        self.enable_reminders()
        customization = self.customize()
        first_move = self.new_invoice()
        self.run_reminders()
        self.assertIn(f'Custom notice for {first_move.name}', self.mails(first_move).subject)

        customization.unlink()
        second_move = self.new_invoice()
        self.run_reminders()
        mail = self.mails(second_move)
        self.assertEqual(mail.subject, f'تذكير بالدفع: {second_move.name} / Payment reminder: {second_move.name}')
        body = str(mail.body_html)
        self.assertIn('تستحق الفاتورة اليوم.', body)
        self.assertIn('Due today.', body)
