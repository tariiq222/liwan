# Part of Odoo. See LICENSE file for full copyright and licensing details.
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

BASE = 'https://webvue.liwanos.com'
LINK = f'{BASE}/join?token=a%2Bb'
WORKSPACE = ('ويب فيو', 'webvue')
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

    def test_footer_and_images(self):
        html, text = mail_layout.render(('k', 'k'), (), BASE)
        for line in FOOTER:
            self.assertIn(line, html)
            self.assertIn(line, text)
        self.assertIn(f'{BASE}/email/mark.png', html)
        self.assertIn(f'{BASE}/email/sadu-tile.png', html)
        self.assertIn('bgcolor="#14102a"', html)

    def test_without_a_base_url_the_images_are_left_out_and_the_ink_stays(self):
        html, _text = mail_layout.render(('k', 'k'), (), '')
        self.assertNotIn('<img', html)
        self.assertNotIn('/email/', html)
        self.assertIn('bgcolor="#14102a"', html)

    def test_code_box_selects_whole_and_stays_in_the_text(self):
        html, text = mail_layout.render(('k', 'k'), (Code('843879'),), BASE)
        self.assertIn('-webkit-user-select:all;user-select:all">843879</div>', html)
        self.assertIn('نسخ الرمز', html)
        self.assertIn('Copy code', html)
        self.assertIn('المس الرمز مرة واحدة لتحديده كاملًا ثم انسخه', html)
        self.assertIn('Tap the code once to select it all, then copy', html)
        self.assertIn('843879', text)

    def test_sign_in_code_message_starts_its_subject_with_the_code(self):
        content = _login_code('843879', WORKSPACE)
        self.assertEqual(content['subject'], '843879 · رمز الدخول إلى ويب فيو · Your sign-in code for webvue')
        html, text = mail_layout.render(content['kicker'], content['blocks'], BASE)
        self.assertIn('رمز الدخول إلى ويب فيو', html)
        self.assertIn('<b>webvue</b>', html)
        self.assertIn('5', text)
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
            self.assertIn('webvue', content['subject'])

    def test_a_company_name_cannot_break_the_subject_header(self):
        content = MESSAGES['invite']('Layla', ('Evil\r\nBcc: x@example.com', 'webvue'), LINK)
        self.assertNotIn('\n', content['subject'])
        self.assertNotIn('\r', content['subject'])

    def test_throttled_notice_has_no_link(self):
        content = MESSAGES['login_throttled']('Layla', WORKSPACE, None)
        html, _text = mail_layout.render(content['kicker'], content['blocks'], BASE)
        self.assertNotIn('<a ', html)
