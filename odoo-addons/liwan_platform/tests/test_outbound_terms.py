# Part of Odoo. See LICENSE file for full copyright and licensing details.
import json
import time

from odoo.tests import TransactionCase, tagged
from odoo.tools import file_open

from odoo.addons.liwan_platform.outbound_terms import (
    MARKER,
    protect_outbound,
    withhold_sentences,
)


@tagged('post_install', '-at_install', 'liwan')
class TestOutboundTerms(TransactionCase):
    """The sentence scan, on the cases the TypeScript scan (apps/web/server/utils/ai/sensitiveTerms.ts) is tested against too."""

    def _read(self, path):
        with file_open(f'liwan_platform/{path}') as stream:
            return json.load(stream)

    def test_every_shared_case_reads_as_expected_and_a_second_pass_changes_nothing(self):
        cases = self._read('tests/outbound_term_cases.json')
        self.assertTrue(cases)
        for case in cases:
            for scan in (withhold_sentences, protect_outbound):
                with self.subTest(case['name'], scan=scan.__name__):
                    self.assertEqual(scan(case['text']), case['withheld'])
                    self.assertEqual(scan(case['withheld']), case['withheld'])

    def test_every_listed_term_is_withheld_and_every_ordinary_phrase_passes(self):
        listed = self._read('data/sensitive_terms.json')
        for category, languages in listed['terms'].items():
            for term in (term for terms in languages.values() for term in terms):
                with self.subTest(category, term=term):
                    self.assertEqual(withhold_sentences(term), MARKER)
        for phrase in listed['ordinary']:
            with self.subTest(phrase):
                self.assertEqual(withhold_sentences(phrase), phrase)

    def test_the_sentences_are_withheld_before_the_values(self):
        self.assertEqual(
            protect_outbound('المريض على 0551234567. اتصل على 0551234567 أو ali@example.sa'),
            f'{MARKER} اتصل على [phone withheld] أو [email withheld]',
        )

    def test_a_term_glued_to_a_value_is_found_once_the_value_is_withheld(self):
        for text in ('cancer\u00adahmed@example.sa', 'cancer\u00adSA0380000000608010167519', 'مريض\u00adأحمد@example.sa'):
            with self.subTest(text):
                self.assertEqual(protect_outbound(f'{text} today. The plan is ready'), f'{MARKER} The plan is ready')
                self.assertEqual(protect_outbound(f'{MARKER} The plan is ready'), f'{MARKER} The plan is ready')

    def test_an_email_between_the_words_of_a_term_hides_nothing(self):
        self.assertEqual(protect_outbound('ملف ahmed.ali@example.sa الطبي. العقد جاهز'), f'{MARKER} العقد جاهز')

    def test_a_long_text_is_scanned_in_linear_time(self):
        for text in ('مراجعة عقد الصيانة قبل نهاية الأسبوع. ' * 5_000, 'مريض\n' * 40_000, 'a' * 200_000, '.' * 200_000,
                     '.a' * 100_000, 'credit ' * 29_000, 'حالة ' + 'ـ ' * 100_000, 'و\u064e' * 100_000,
                     'حالة ' * 40_000, 'حالة أحمد ' * 20_000, 'غير معروف ' * 20_000, 'حالة ' + 'م' * 200_000,
                     'علاج المشكلة\u200bالصحية ' * 9_000, '\u200b' * 200_000, 'a\u200b' * 100_000):
            with self.subTest(text[:20]):
                started = time.monotonic()
                protect_outbound(text)
                self.assertLess(time.monotonic() - started, 2)
