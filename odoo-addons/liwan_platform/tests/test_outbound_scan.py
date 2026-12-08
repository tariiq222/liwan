# Part of Odoo. See LICENSE file for full copyright and licensing details.
import json

from odoo.tests import TransactionCase, tagged
from odoo.tools import file_open

from odoo.addons.liwan_platform.outbound_scan import withhold_text


@tagged('post_install', '-at_install', 'liwan')
class TestOutboundScanCases(TransactionCase):
    """The cases the TypeScript scan (apps/web/shared/utils/sensitiveValues.ts) is tested against, from the same file."""

    def test_every_shared_case_reads_as_expected(self):
        with file_open('liwan_platform/tests/outbound_cases.json') as stream:
            cases = json.load(stream)
        self.assertTrue(cases)
        for case in cases:
            with self.subTest(case['name']):
                self.assertEqual(withhold_text(case['text']), case['withheld'])
