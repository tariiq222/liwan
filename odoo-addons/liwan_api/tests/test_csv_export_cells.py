# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_api.serializers.csv_export import phone_cell, safe_cell


@tagged('post_install', '-at_install', 'liwan')
class TestCsvExportCells(TransactionCase):

    def test_a_formula_behind_ignored_leading_characters_or_a_pipe_is_neutralised(self):
        for value in ('=1', ' =1', '\n=1', ' \n @SUM(A1)', ' \tx', '|cmd', ' |cmd', ' -5'):
            with self.subTest(value=value):
                self.assertEqual(safe_cell(value), f"'{value}")

    def test_ordinary_text_is_left_as_it_is(self):
        for value in ('', ' ', ' Riyadh', '\nsecond line', 'a=b', 'a | b', '0501234567', '12.5'):
            with self.subTest(value=value):
                self.assertEqual(safe_cell(value), value)

    def test_an_international_phone_keeps_its_plus_sign(self):
        self.assertEqual(phone_cell('+966501234567'), '\t+966501234567')
        self.assertEqual(phone_cell(' =1'), "' =1")
