# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import UTC, datetime

from markupsafe import Markup

from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_core.models import mail_layout
from odoo.addons.liwan_core.models.account_mail import MESSAGES, _login_code
from odoo.addons.liwan_core.models.mail_layout import (
    Button,
    Code,
    Heading,
    Note,
    Text,
    bold,
)
from odoo.addons.liwan_core.models.outbound_mail import OutboundMailNotConfigured

BASE = 'https://acme.liwanos.com'
LINK = f'{BASE}/join?token=a%2Bb'
WORKSPACE = ('شركة أكمي', 'acme')
FOOTER = (
    'هذه رسالة آلية من نظام ليوان، ولا يتم الرد على هذا البريد.',
    'This is an automated message from LiwanOS. Replies to this address are not read.',
    '© نظام ليوان',
)


@tagged('post_install', '-at_install', 'liwan')
class TestMailLayout(TransactionCase):

    def test_every_value_is_escaped_and_only_bold_adds_markup(self):
        evil = '<script>alert(1)</script>"&'
        html, text = mail_layout.render(
            (evil, evil), (Heading(evil, Markup('Hi {}').format(bold(evil))), Text(evil, evil), Note(evil, evil)), BASE,
        )
        self.assertNotIn('<script>', html)
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;&#34;&amp;', html)
        self.assertIn('<b>&lt;script&gt;', html)
        self.assertIn(f'Hi {evil}', text)
        self.assertNotIn('<b>', text)

    def test_a_link_is_escaped_and_must_be_absolute_http(self):
        html, text = mail_layout.render(('k', 'k'), (Button('ا', 'a', 'https://x.example.com/?a=1&b="2"'),), BASE)
        self.assertIn('href="https://x.example.com/?a=1&amp;b=&#34;2&#34;"', html)
        self.assertIn('https://x.example.com/?a=1&b="2"', text)
        for bad in ('javascript:alert(1)', '/relative', ''):
            with self.assertRaises(ValueError):
                mail_layout.render(('k', 'k'), (Button('ا', 'a', bad),), BASE)

    def test_layout_is_arabic_rtl_with_the_english_translation_under_it(self):
        html, text = mail_layout.render(('دعوة', 'Invitation'), (Text('مرحبًا', 'Hello'),), BASE)
        self.assertLess(html.index('dir="rtl" style="padding:0 40px'), html.index('dir="ltr" style="padding:2px 40px'))
        self.assertLess(html.index('مرحبًا'), html.index('Hello'))
        self.assertLess(text.index('مرحبًا'), text.index('Hello'))
        self.assertIn('نظام ليوان', html)
        for tag in ('<script', '<svg'):
            self.assertNotIn(tag, html)

    def test_an_invalid_base_url_drops_the_images_and_never_raises(self):
        for bad in ('', 'acme.liwanos.com', 'http://bad host', 'http://[bad', 'ftp://x.example.com',
                    'https://x.example.com/path', 'https://x.example.com:99999', 'javascript:alert(1)',
                    'https://user:pw@acme.liwanos.com', 'https://evil.com\\@acme.liwanos.com',
                    'https://x.liwanos.com")', 'https://a.b#', 'https://a.b?x=1', 'https://-a.example.com',
                    'https://a..example.com', "https://x.example.com'"):
            self.assertEqual(mail_layout.valid_origin(bad), '', bad)
            self.assertEqual(mail_layout.tenant_label(bad), '', bad)
            html, _text = mail_layout.render(('k', 'k'), (Text('أ', 'a'),), bad)
            self.assertNotIn('<img', html, bad)
        for good in ('https://x.example.com:8443', 'http://localhost:8069', 'http://10.0.0.5', 'http://[::1]:8069'):
            self.assertEqual(mail_layout.valid_origin(good + '/'), good)

    def test_the_english_name_is_a_tenant_subdomain_of_a_platform_domain_only(self):
        cases = {
            'https://acme.liwanos.com': 'acme',
            'https://acme.liwan.sa': 'acme',
            'https://acme.staging.liwanos.com': 'acme',
            'https://app.liwan.sa': '',
            'https://www.liwanos.com': '',
            'https://admin.liwanos.com': '',
            'https://portal.liwan.sa': '',
            'https://liwanos.com': '',
            'https://www.acme.com': '',
            'https://crm.acme.com': '',
            'http://10.0.0.5': '',
            'http://localhost:8069': '',
        }
        for url, label in cases.items():
            self.assertEqual(mail_layout.tenant_label(url), label, url)

    def test_footer_and_images(self):
        html, text = mail_layout.render(('k', 'k'), (), BASE)
        for line in FOOTER:
            self.assertIn(line, html)
            self.assertIn(line, text)
        self.assertIn(f'{BASE}/email/mark.png', html)
        self.assertIn(f'{BASE}/email/sadu-tile.png', html)
        self.assertIn('bgcolor="#f7f6fa"', html)
        self.assertIn('bgcolor="#14102a"', html)
        self.assertIn('<meta name="supported-color-schemes" content="light">', html)
        self.assertIn(':root{color-scheme:light only}', html)

    def test_without_a_base_url_the_images_are_left_out_and_the_light_background_stays(self):
        html, _text = mail_layout.render(('k', 'k'), (), '')
        self.assertNotIn('<img', html)
        self.assertNotIn('/email/', html)
        self.assertIn('bgcolor="#f7f6fa"', html)
        self.assertIn('bgcolor="#14102a"', html)

    def test_code_box_selects_whole_and_stays_in_the_text(self):
        html, text = mail_layout.render(('k', 'k'), (Code('843879'),), BASE)
        self.assertIn('-webkit-user-select:all;user-select:all">843879</div>', html)
        self.assertNotIn('نسخ الرمز', html)
        self.assertNotIn('Copy code', html)
        self.assertNotIn('المس الرمز', html)
        self.assertNotIn('Tap the code', html)
        self.assertIn('843879', text)

    def test_sign_in_code_message_starts_its_subject_with_the_code(self):
        content = _login_code('843879', WORKSPACE)
        self.assertEqual(content['subject'], '843879 · رمز الدخول إلى شركة أكمي · Your sign-in code for acme')
        html, text = mail_layout.render(content['kicker'], content['blocks'], BASE)
        self.assertIn('رمز الدخول إلى شركة أكمي', html)
        self.assertIn('<b>acme</b>', html)
        self.assertIn('صالح 5 دقائق.', text)
        self.assertIn('Valid for 5 minutes.', text)
        self.assertIn('843879', text)

    def test_link_messages_carry_both_languages_the_button_and_the_validity(self):
        for purpose, hours in (('invite', '72 hours'), ('reset', '60 minutes')):
            content = MESSAGES[purpose]('Layla <i>', WORKSPACE, LINK)
            html, text = mail_layout.render(content['kicker'], content['blocks'], BASE)
            self.assertIn(f'href="{LINK}"', html)
            self.assertIn(LINK, text)
            self.assertIn(hours, html)
            self.assertIn('Layla &lt;i&gt;', html)
            self.assertNotIn('<i>', html)
            self.assertIn('·', content['subject'])
            self.assertIn('acme', content['subject'])

    def test_a_company_name_cannot_break_the_subject_header(self):
        content = MESSAGES['invite']('Layla', ('Evil\r\nBcc: x@example.com', 'acme'), LINK)
        self.assertNotIn('\n', content['subject'])
        self.assertNotIn('\r', content['subject'])

    def test_new_connection_notice_is_liwanos_only_and_shows_riyadh_time(self):
        link = f'{BASE}/forgot-password'
        when = datetime(2026, 12, 4, 18, 30, tzinfo=UTC)
        content = MESSAGES['new_connection']('Layla', WORKSPACE, link, when=when, device='Chrome <b>')
        html, text = mail_layout.render(content['kicker'], content['blocks'], BASE)
        self.assertIn('تسجيل دخول من جهاز جديد', html)
        self.assertIn('New sign-in to your account', html)
        self.assertIn('إذا لم تكن أنت، غيّر كلمة المرور الآن.', html)
        self.assertIn('2026-12-04 21:30', html)
        self.assertIn('Chrome &lt;b&gt;', html)
        self.assertIn(f'href="{link}"', html)
        self.assertIn(link, text)
        for stock in ('Powered by Odoo', 'odoo.com', '/web/reset_password', 'two-factor', 'Two-factor'):
            self.assertNotIn(stock, html)
        self.assertNotIn(' من None', html)

    def test_new_connection_notice_without_a_device_names_none(self):
        content = MESSAGES['new_connection'](
            'Layla', WORKSPACE, f'{BASE}/forgot-password', when=datetime(2026, 12, 4, 18, 30, tzinfo=UTC),
        )
        html, _text = mail_layout.render(content['kicker'], content['blocks'], BASE)
        self.assertNotIn('None', html)
        self.assertIn('2026-12-04 21:30', html)

    def test_page_link_exists_only_for_page_notices_and_needs_a_base_url(self):
        mail = self.env['liwan.account.mail']
        self.assertEqual(mail._liwan_page(BASE, 'new_connection'), f'{BASE}/forgot-password')
        self.assertIsNone(mail._liwan_page(BASE, 'login_throttled'))
        with self.assertRaises(OutboundMailNotConfigured):
            mail._liwan_page('', 'new_connection')

    def test_throttled_notice_has_no_link(self):
        content = MESSAGES['login_throttled']('Layla', WORKSPACE)
        html, _text = mail_layout.render(content['kicker'], content['blocks'], BASE)
        self.assertNotIn('<a ', html)
        self.assertIn('شركة أكمي', html)
        self.assertIn('acme', html)
