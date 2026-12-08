# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, tagged


@tagged('liwan', '-at_install', 'post_install')
class TestTelephonyIndexes(TransactionCase):

    def test_event_call_link_is_indexed(self):
        self.env.cr.execute("SELECT indexdef FROM pg_indexes WHERE tablename = 'liwan_telephony_event'")
        self.assertTrue(any('(call_id)' in row[0] for row in self.env.cr.fetchall()))
