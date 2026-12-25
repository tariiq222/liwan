# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Message template registration and rendering for Subscriptions customer notices."""
from datetime import date
from unittest.mock import patch

from markupsafe import Markup, escape

from odoo.tests import tagged

from .common import LiwanSubscriptionsCase
from odoo.addons.liwan_subscriptions.models.subscription_notice import (
    CUSTOMER_TEXTS,
    SUBJECTS,
)

EXPECTED_KINDS = ('founding_ending', 'payment_overdue', 'suspended', 'suspension_ending', 'ended')
EXPECTED_VARIABLES = {'reference', 'date', 'company_name', 'customer_name'}


@tagged('post_install', '-at_install', 'liwan')
class TestSubscriptionNoticeTemplates(LiwanSubscriptionsCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.template_registry = cls.env['liwan.message.template.registry']

    def customize(self, kind, company=None, **overrides):
        values = {
            'company_id': (company or self.company).id,
            'template_key': f'subscriptions.{kind}',
            'subject_ar': f'إشعار مخصص ({kind}): {{{{reference}}}}',
            'subject_en': f'Custom notice ({kind}): {{{{reference}}}}',
            'body_ar': (
                f'مرحبًا {{{{customer_name}}}}، تنبيه ({kind}) للاشتراك {{{{reference}}}} '
                f'لدى {{{{company_name}}}} بتاريخ {{{{date}}}}.'
            ),
            'body_en': (
                f'Hello {{{{customer_name}}}}, notice ({kind}) for {{{{reference}}}} '
                f'with {{{{company_name}}}} on {{{{date}}}}.'
            ),
            **overrides,
        }
        return self.env['liwan.message.template'].create(values)

    def test_all_five_customer_notice_templates_are_registered(self):
        self.assertEqual(tuple(CUSTOMER_TEXTS), EXPECTED_KINDS)
        templates = self.template_registry._liwan_template_map()
        sample_values = {
            'reference': 'SUB-00001',
            'date': '2027-02-01',
            'company_name': self.company.name,
            'customer_name': 'Sample Customer',
        }
        for kind in EXPECTED_KINDS:
            key = f'subscriptions.{kind}'
            with self.subTest(key=key):
                self.assertIn(key, templates)
                descriptor = templates[key]
                self.assertEqual(descriptor['key'], key)
                self.assertEqual(descriptor['owner'], 'liwan_subscriptions')
                self.assertEqual(descriptor['app'], 'subscriptions')
                self.assertEqual(descriptor['feature_key'], 'subscriptions.enabled')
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
                self.assertIsNone(self.template_registry._liwan_render_email(key, sample_values, company=self.company))

    def test_uncustomized_notify_customer_keeps_default_subjects_and_bodies(self):
        subscription = self.make()
        ref_date = date(2027, 2, 15)
        for kind in EXPECTED_KINDS:
            with self.subTest(kind=kind):
                before = len(self.mails)
                subscription._liwan_notify_customer(kind, ref_date, 0)
                self.assertEqual(len(self.mails), before + 1)
                mail = self.mails[-1]
                self.assertEqual(mail['subject'], f'{SUBJECTS[kind]}: {subscription.reference}')
                arabic, english = CUSTOMER_TEXTS[kind]
                values = {'reference': subscription.reference, 'date': '2027-02-15'}
                expected_body = str(Markup('<p dir="rtl">{}</p><p dir="ltr">{}</p>').format(
                    escape(arabic % values), escape(english % values),
                ))
                self.assertEqual(mail['body'], expected_body)

    def test_customized_templates_render_in_notify_customer_for_all_five_kinds(self):
        ref_date = date(2027, 3, 1)
        for kind in EXPECTED_KINDS:
            with self.subTest(kind=kind):
                self.customize(kind)
                subscription = self.make()
                before = len(self.mails)
                subscription._liwan_notify_customer(kind, ref_date, 0)
                self.assertEqual(len(self.mails), before + 1)
                mail = self.mails[-1]
                rendered = self.template_registry._liwan_render_email(f'subscriptions.{kind}', {
                    'reference': subscription.reference,
                    'date': '2027-03-01',
                    'company_name': self.company.name,
                    'customer_name': subscription.partner_id.name,
                }, company=self.company)
                self.assertIsNotNone(rendered)
                self.assertEqual(mail['subject'], rendered['subject'])
                self.assertIn(f'إشعار مخصص ({kind}): {subscription.reference}', mail['subject'])
                self.assertIn(f'Custom notice ({kind}): {subscription.reference}', mail['subject'])
                body = mail['body']
                self.assertIn('<div dir="rtl">', body)
                self.assertIn('<hr/>', body)
                self.assertIn('<div dir="ltr">', body)
                self.assertIn(subscription.reference, body)
                self.assertIn('2027-03-01', body)
                self.assertIn(self.company.name, body)
                self.assertIn(subscription.partner_id.name, body)
                arabic, english = CUSTOMER_TEXTS[kind]
                default_values = {'reference': subscription.reference, 'date': '2027-03-01'}
                self.assertNotIn(arabic % default_values, body)
                self.assertNotIn(english % default_values, body)

    def test_single_language_custom_render_omits_empty_block_and_divider(self):
        subscription = self.make()
        rendered = {
            'subject': f'تذكير عربي: {subscription.reference}',
            'subject_ar': f'تذكير عربي: {subscription.reference}',
            'subject_en': '',
            'body_ar_html': Markup(f'<p>تنبيه عربي للاشتراك {subscription.reference}</p>'),
            'body_en_html': Markup(''),
            'body_ar_text': f'تنبيه عربي للاشتراك {subscription.reference}',
            'body_en_text': '',
        }
        with patch.object(type(self.template_registry), '_liwan_render_email', return_value=rendered):
            subscription._liwan_notify_customer('payment_overdue', date(2027, 3, 5), 0)
        mail = self.mails[-1]
        self.assertEqual(mail['subject'], rendered['subject'])
        self.assertIn('<div dir="rtl">', mail['body'])
        self.assertIn(subscription.reference, mail['body'])
        self.assertNotIn('<div dir="ltr">', mail['body'])
        self.assertNotIn('<hr/>', mail['body'])

    def test_customized_template_escapes_html_injection(self):
        tpl_payload = '<script>alert(1)</script>'
        val_payload = '<img src=x onerror=alert(2)>'
        party = self.new_party(name=f'Partner {val_payload}')
        subscription = self.make(party=party)
        self.customize(
            'suspended',
            body_ar=f'{tpl_payload} عميلنا {{{{customer_name}}}} للاشتراك {{{{reference}}}}',
            body_en=f'{tpl_payload} Customer {{{{customer_name}}}} for {{{{reference}}}}',
        )
        subscription._liwan_notify_customer('suspended', date(2027, 3, 10), 0)
        body = self.mails[-1]['body']
        self.assertNotIn(tpl_payload, body)
        self.assertNotIn(val_payload, body)
        self.assertIn(str(escape(tpl_payload)), body)
        self.assertIn(str(escape(val_payload)), body)

    def test_unlinking_customization_falls_back_to_default(self):
        row = self.customize('ended')
        first = self.make()
        first._liwan_notify_customer('ended', date(2027, 4, 1), 0)
        self.assertIn(f'Custom notice (ended): {first.reference}', self.mails[-1]['subject'])

        row.unlink()
        second = self.make()
        second._liwan_notify_customer('ended', date(2027, 4, 1), 0)
        mail = self.mails[-1]
        self.assertEqual(mail['subject'], f'{SUBJECTS["ended"]}: {second.reference}')
        arabic, english = CUSTOMER_TEXTS['ended']
        values = {'reference': second.reference, 'date': '2027-04-01'}
        expected_body = str(Markup('<p dir="rtl">{}</p><p dir="ltr">{}</p>').format(
            escape(arabic % values), escape(english % values),
        ))
        self.assertEqual(mail['body'], expected_body)
