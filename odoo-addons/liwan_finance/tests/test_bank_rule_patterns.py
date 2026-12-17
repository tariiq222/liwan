# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The patterns a reconciliation rule runs on bank text, and the amounts it reads from them: no database needed."""
from time import monotonic

from odoo.tests import BaseCase, tagged

from odoo.addons.liwan_finance.models import safe_regex
from odoo.addons.liwan_finance.models.bank_rule_engine import parse_amount


@tagged('post_install', '-at_install', 'liwan')
class TestSafeRegex(BaseCase):

    def test_known_exponential_and_unbounded_patterns_are_refused_without_running_them(self):
        started = monotonic()
        for pattern in (
            r'(a+)+$', r'(a|a)*b', r'(a*)*', r'(.*a){10}x', r'(a|aa)+', r'(\w+\s?)*$', r'([a-z]+)*x', r'((a|b)c)*', r'(\d+)*\d',
            r'(?=a)b', r'(?!a)b', r'(?<=a)b', r'(?<!a)b', r'(a)\1', r'(?P<x>a)(?P=x)', r'(?i)a', r'(?#comment)a', r'(a++)',
            r'a*a*a*a*b', r'.*\d+.*\d+[.,]\d+', r'a{1000}', r'x' * 256,
        ):
            with self.subTest(pattern=pattern):
                self.assertTrue(safe_regex.check(pattern))
                with self.assertRaises(safe_regex.UnsafePattern):
                    safe_regex.compile_safe(pattern)
        self.assertLess(monotonic() - started, 1)

    def test_useful_patterns_are_accepted(self):
        for pattern in (
            r'FEE', r'^FEE-\d+$', r'fee.*?(\d+[.,]\d+)', r'(\d+[.,]\d{2})', r'(\d{1,3}(?:[.,]\d{3})*[.,]\d{2})', r'^(?:SMS|ATM)\b',
            r'(?:fee )?(\d+)', 'رسوم.*?(\\d+)', r'(?P<amount>\d+(?:[.,]\d+)?)', r'\bVAT\s*(\d+)%', r'[a-z]{2,5}\d+', r'(\d{3},)*\d{3}',
            r'(a|b)c', r'[\d.,٫٬]+',
        ):
            with self.subTest(pattern=pattern):
                self.assertIsNone(safe_regex.check(pattern))

    def test_the_worst_accepted_pattern_over_a_long_text_stays_cheap(self):
        started = monotonic()
        for pattern in (r'a*a*a*b', r'.*\d+.*x', r'\d+\d+\d+x', r'.{0,100}.{0,100}.{0,100}x'):
            compiled = safe_regex.compile_safe(pattern)
            self.assertIsNone(safe_regex.search(compiled, ('a' if pattern.startswith('a') else '1') * 100000))
        self.assertLess(monotonic() - started, 2)

    def test_a_text_is_searched_in_its_first_characters_only(self):
        compiled = safe_regex.compile_safe(r'fee (\d+)')
        self.assertTrue(safe_regex.search(compiled, 'x' * (safe_regex.MAX_TEXT - 8) + 'fee 12'))
        self.assertIsNone(safe_regex.search(compiled, 'x' * safe_regex.MAX_TEXT + 'fee 12'))


@tagged('post_install', '-at_install', 'liwan')
class TestParseAmount(BaseCase):

    def test_a_single_separator_before_three_digits_groups_thousands_in_a_currency_of_two_decimals(self):
        for text, expected in (('1,250', 1250), ('1.250', 1250), ('12,345', 12345), ('999.999', 999999), ('1,250,000', 1250000)):
            with self.subTest(text=text):
                self.assertEqual(parse_amount(text, 2), expected)
                self.assertEqual(parse_amount(text, 0), expected)

    def test_a_single_separator_otherwise_is_the_decimal_mark(self):
        for text, expected in (('1,25', 1.25), ('12.5', 12.5), ('0,250', 0.25), ('1234,567', 1234.567), ('7.', 7), ('1250', 1250)):
            with self.subTest(text=text):
                self.assertEqual(parse_amount(text, 2), expected)

    def test_mixed_separators_end_with_the_decimal_mark(self):
        for text, expected in (('1.250,50', 1250.5), ('1,250.50', 1250.5), ('1,250,000.5', 1250000.5), ('1.250.000,75', 1250000.75)):
            with self.subTest(text=text):
                self.assertEqual(parse_amount(text, 2), expected)

    def test_a_currency_of_three_decimals_keeps_a_single_separator_before_three_digits_ambiguous(self):
        self.assertIsNone(parse_amount('1,250', 3))
        self.assertIsNone(parse_amount('12.345', 3))
        self.assertEqual(parse_amount('1,25', 3), 1.25)
        self.assertEqual(parse_amount('1.250,500', 3), 1250.5)
        self.assertEqual(parse_amount('0,250', 3), 0.25)

    def test_arabic_and_persian_digits_and_separators_are_read(self):
        self.assertEqual(parse_amount('١٬٢٥٠٫٥٠', 2), 1250.5)
        self.assertEqual(parse_amount('۱۲٫۵', 2), 12.5)
        self.assertEqual(parse_amount('١٢٥٠', 2), 1250)

    def test_a_text_that_is_not_one_number_is_not_read(self):
        for text in ('', 'abc', '1,2,3', '1.234,567,8', '1,25.0.0', '1,,250', ',5', '1 250', '1.2.345'):
            with self.subTest(text=text):
                self.assertIsNone(parse_amount(text, 2))
