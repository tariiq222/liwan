# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The patterns a reconciliation rule runs on bank text, and the amounts it reads from them: no database needed."""
import re
from random import Random
from time import monotonic

from odoo.tests import BaseCase, tagged

from odoo.addons.liwan_finance.models import safe_regex
from odoo.addons.liwan_finance.models.bank_rule_engine import parse_amount

ALPHABET = (
    'a', 'b', '1', '.', r'\d', r'\s', r'\w', '[ab]', '[^b]', '[.,]', 'a?', 'b?', 'a*', '.*', r'\d+', 'a+', 'a*?', '.+?', 'a{0,5}',
    'a{2,9}', r'\d{1,3}', '[ab]*', '(?:a|b)', '(?:a|ab)', '(a|a)', '(?:ab)', '(a?)', '(?:a?b?)', '(?:ab)?', '(?:ab){2}', '(?:a|b){2}',
    '(?:a?){3}', '[a-z]{0,10}', r'\b', '^', '$', r'(?:\d{3},)*', r'(\d+)', '(?:a|b|c)?', '(?:a{1,3}|b)', 'fee', '%',
)
ADVERSARIAL = (
    'a' * 128, 'ab' * 64, 'a' * 127 + '!', '1' * 128, 'a1' * 64, 'aab' * 42, 'a' * 64 + 'b' * 64, 'fee ' + '1' * 124,
    'fee1.1' * 21, '1,' * 64, '1,250.50 ' * 14, ' '.join(['a1'] * 40),
)
# Measured at about 50 ms on a loaded development machine for the worst accepted pattern; the bound leaves room for CI.
SEARCH_BOUND = 0.5


def slowest(pattern, texts=ADVERSARIAL):
    """The best of three searches of ``pattern`` (IGNORECASE, as a label condition runs) over its slowest text."""
    compiled = safe_regex.compile_safe(pattern, re.IGNORECASE)
    worst = 0.0
    for text in texts:
        best = min(_timed(compiled, text) for _ in range(3))
        worst = max(worst, best)
    return worst


def _timed(compiled, text):
    started = monotonic()
    safe_regex.search(compiled, text)
    return monotonic() - started


@tagged('post_install', '-at_install', 'liwan')
class TestSafeRegex(BaseCase):

    def test_known_exponential_and_overlapping_patterns_are_refused_without_running_them(self):
        started = monotonic()
        for pattern in (
            r'(a+)+$', r'(a|a)*b', r'(a*)*', r'(.*a){10}x', r'(a|aa)+', r'(\w+\s?)*$', r'([a-z]+)*x', r'((a|b)c)*', r'(\d+)*\d',
            r'(?=a)b', r'(?!a)b', r'(?<=a)b', r'(?<!a)b', r'(a)\1', r'(?P<x>a)(?P=x)', r'(?i)a', r'(?#comment)a', r'(a++)',
            'a{0,20}' * 6 + 'b', 'a?' * 28 + 'a' * 28 + 'b', '(?:a|a)' * 25 + 'b', 'a{1,15}' * 8 + 'b', 'a?' * 30 + 'a' * 30,
            'a?' * 60 + 'a' * 60, 'a{0,20}' * 12 + 'b', r'\d{0,20}' * 10 + 'x', r'\d*\d*\d*x', r'(?:\d{1,20}){5}x', '(?:a|ab){20}c',
            '(?:a{1,2}){50}b', '[a-z]{0,19}' * 6 + '!', r'(?:\s?\d){20}x', '(?:a|a)' * 34 + 'b', r'(?:\d|[0-9])' * 20 + 'x',
            r'\d+\s*\d+x', '|'.join([r'\d*\d*x'] * 31), r'\d*\d*x|\d*\d*y', r'a*a*a*a*b', r'.*\d+.*\d+[.,]\d+x', r'\d{1,20}' * 6 + 'x', 'a{1000}', 'x' * 256, '((((((((((((((((((a))))))))))))))))))',
        ):
            with self.subTest(pattern=pattern[:60]):
                self.assertTrue(safe_regex.check(pattern))
                with self.assertRaises(safe_regex.UnsafePattern):
                    safe_regex.compile_safe(pattern)
        self.assertLess(monotonic() - started, 1)

    def test_variants_mixing_optional_parts_alternations_classes_escapes_and_lazy_quantifiers_are_refused(self):
        for pattern in (
            'a?' * 30 + 'b', r'(?:a?b?)' * 20 + 'c', r'\d?\w?' * 12 + 'x', '[ab]?' * 30 + 'c', r'\.?' * 30 + 'c', 'a??' * 30 + 'b',
            'a*?a*?a*?a*?b', r'(?:a|b|ab)' * 12 + 'c', r'(?:\d|\w)' * 20 + '!', '(?:a|[a])' * 20 + 'b', '(?:a|a?)' * 15 + 'b',
            r'(?:a?|b?)' * 12 + 'c', r'\s*\d*\s*\d*\s*x', '.*?' * 4 + 'x',
        ):
            with self.subTest(pattern=pattern[:60]):
                self.assertTrue(safe_regex.check(pattern))

    def test_useful_patterns_are_accepted_and_cheap(self):
        for pattern in (
            r'FEE', r'^FEE-\d+$', r'fee.*?(\d+[.,]\d+)', r'FEE (\d+[.,]\d+)', r'INV\s*(\d+)', r'(\d+[.,]\d{2})',
            r'(\d{1,3}(?:[.,]\d{3})*[.,]\d{2})', r'^(?:SMS|ATM)\b', r'(?:fee )?(\d+)', 'رسوم.*?(\\d+)', r'\bVAT\s*(\d+)%',
            r'[a-z]{2,5}\d+', r'(\d{3},)*\d{3}', r'(a|b)c', r'[\d.,\u066b\u066c]+', r'([\d,.]+)', r'(\d{3},?){10}x',
            r'FEE|SMS|ATM', '|'.join([r'\d{1,3}x'] * 20), r'\d*\d*x|FEE',
        ):
            with self.subTest(pattern=pattern):
                self.assertIsNone(safe_regex.check(pattern))
                self.assertLess(slowest(pattern), SEARCH_BOUND)

    def test_a_group_with_few_choices_repeated_a_fixed_number_of_times_is_accepted_and_cheap(self):
        for pattern in (r'(?:\d{1,3}){4}!', r'(?:[ab]{0,3}){6}c', '(?:a|b){12}c'):
            with self.subTest(pattern=pattern):
                self.assertIsNone(safe_regex.check(pattern))
                self.assertLess(slowest(pattern), SEARCH_BOUND)

    def test_a_seeded_random_pattern_that_is_accepted_stays_within_the_bound_on_adversarial_texts(self):
        generator = Random(20261217)
        accepted = tried = 0
        while accepted < 300 and tried < 20000:
            tried += 1
            pattern = ''.join(generator.choice(ALPHABET) for _ in range(generator.randint(1, 12)))
            if generator.random() < 0.3:
                pattern = '(?:' + pattern + ')' + generator.choice(('', '?', '{2}'))
            pattern += generator.choice(('', 'b', 'x', '!', '$'))
            if safe_regex.check(pattern):
                continue
            accepted += 1
            with self.subTest(pattern=pattern):
                self.assertLess(slowest(pattern), SEARCH_BOUND)
        self.assertEqual(accepted, 300)

    def test_the_worst_accepted_pattern_over_a_long_text_stays_cheap(self):
        for pattern in (r'a*a*b', r'.*\d+x', r'\d+\d+x', r'.{0,100}.{0,100}x'):
            with self.subTest(pattern=pattern):
                self.assertLess(slowest(pattern, ('a' * 100000, '1' * 100000)), SEARCH_BOUND)

    def test_a_pattern_over_the_budget_is_told_how_to_bound_it(self):
        for pattern in (r'\d*\d*x|\d*\d*y', r'.*\d+.*\d+[.,]\d+x'):
            with self.subTest(pattern=pattern):
                reason = safe_regex.check(pattern)
                self.assertIn('too open', reason)
                self.assertIn('bound the repeats', reason)
                self.assertIn('put the captured amount last', reason)

    def test_a_text_is_searched_in_its_first_characters_only(self):
        compiled = safe_regex.compile_safe(r'fee (\d+)')
        self.assertTrue(safe_regex.search(compiled, 'x' * (safe_regex.MAX_TEXT - 8) + 'fee 12'))
        self.assertIsNone(safe_regex.search(compiled, 'x' * safe_regex.MAX_TEXT + 'fee 12'))


@tagged('post_install', '-at_install', 'liwan')
class TestParseAmount(BaseCase):

    def test_a_single_comma_before_three_digits_groups_thousands_in_a_currency_of_two_decimals(self):
        for text, expected in (('1,250', 1250), ('12,345', 12345), ('999,999', 999999), ('1,250,000', 1250000), ('1.250.000', 1250000)):
            with self.subTest(text=text):
                self.assertEqual(parse_amount(text, 2), expected)
                self.assertEqual(parse_amount(text, 0), expected)

    def test_a_single_dot_before_three_digits_is_ambiguous_unless_the_currency_has_three_decimals(self):
        for text in ('12.500', '1.250', '999.999'):
            for decimals in (0, 2, 4):
                with self.subTest(text=text, decimals=decimals):
                    self.assertIsNone(parse_amount(text, decimals))

    def test_a_single_dot_before_three_digits_is_the_decimal_mark_in_a_currency_of_three_decimals(self):
        for text, expected in (('2.500', 2.5), ('12.500', 12.5), ('1.250', 1.25), ('999.999', 999.999), ('0.250', 0.25), ('1234.567', 1234.567)):
            with self.subTest(text=text):
                self.assertEqual(parse_amount(text, 3), expected)

    def test_a_single_separator_otherwise_is_the_decimal_mark(self):
        for text, expected in (('1,25', 1.25), ('12.5', 12.5), ('12.50', 12.5), ('0,250', 0.25), ('1234,567', 1234.567), ('7.', 7), ('1250', 1250)):
            with self.subTest(text=text):
                self.assertEqual(parse_amount(text, 2), expected)

    def test_mixed_separators_end_with_the_decimal_mark(self):
        for text, expected in (('1.250,50', 1250.5), ('1,250.50', 1250.5), ('1,250,000.5', 1250000.5), ('1.250.000,75', 1250000.75)):
            with self.subTest(text=text):
                self.assertEqual(parse_amount(text, 2), expected)

    def test_a_currency_of_three_decimals_keeps_a_single_comma_before_three_digits_ambiguous(self):
        self.assertIsNone(parse_amount('1,250', 3))
        self.assertIsNone(parse_amount('12,345', 3))
        self.assertEqual(parse_amount('1,25', 3), 1.25)
        self.assertEqual(parse_amount('1.250,500', 3), 1250.5)
        self.assertEqual(parse_amount('0,250', 3), 0.25)

    def test_arabic_and_persian_digits_and_separators_are_read(self):
        self.assertEqual(parse_amount('١٬٢٥٠٫٥٠', 2), 1250.5)
        self.assertEqual(parse_amount('۱۲٫۵', 2), 12.5)
        self.assertEqual(parse_amount('١٢٥٠', 2), 1250)
        self.assertEqual(parse_amount('١\u060c٢٥٠', 2), 1250)

    def test_a_text_that_is_not_one_number_is_not_read(self):
        for text in ('', 'abc', '1,2,3', '1.234,567,8', '1,25.0.0', '1,,250', ',5', '1 250', '1.2.345'):
            with self.subTest(text=text):
                self.assertIsNone(parse_amount(text, 2))
