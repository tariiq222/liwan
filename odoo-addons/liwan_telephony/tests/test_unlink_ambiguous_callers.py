# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The 19.0.1.15.0 migration clears the customer of a call unless exactly that customer has the number."""
import importlib.util
from pathlib import Path

from odoo.tests import tagged

from .common import PARTNER_NUMBER, LiwanTelephonyCase

MIGRATION = Path(__file__).parents[1] / 'migrations' / '19.0.1.15.0' / 'post-unlink-ambiguous-callers.py'
PREVIOUS = '19.0.1.14.0'


def load():
    spec = importlib.util.spec_from_file_location('post_unlink_ambiguous_callers', MIGRATION)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


@tagged('post_install', '-at_install', 'liwan')
class TestUnlinkAmbiguousCallers(LiwanTelephonyCase):

    def linked_call(self, linkedid, partner, number):
        return self.env['liwan.telephony.call'].create({
            'linkedid': linkedid, 'direction': 'in', 'state': 'ended', 'remote_number': number, 'partner_id': partner.id,
        })

    def test_only_the_single_customer_of_the_number_stays_linked(self):
        Partner = self.env['res.partner']
        supplier = Partner.create({'name': 'Supplier', 'phone': '+966500000021'})
        first, _second = Partner.create([
            {'name': name, 'phone': '+966500000022', 'liwan_party': True} for name in ('First', 'Second')
        ])
        wrong = (
            self.linked_call('1764600000.1', supplier, supplier.phone)
            | self.linked_call('1764600000.2', first, first.phone)
            | self.linked_call('1764600000.3', supplier, PARTNER_NUMBER)
        )
        no_number = self.linked_call('1764600000.4', supplier, False)
        unlinked = self.linked_call('1764600000.5', Partner, PARTNER_NUMBER)
        migration = load()
        for _run in range(2):
            migration.migrate(self.env.cr, PREVIOUS)
            self.env.invalidate_all()
            self.assertFalse(wrong.partner_id)
            self.assertEqual((self.call.partner_id, no_number.partner_id), (self.partner, supplier))
            self.assertFalse(unlinked.partner_id, 'the migration links nothing new')

    def test_a_new_install_changes_nothing(self):
        supplier = self.env['res.partner'].create({'name': 'Supplier', 'phone': '+966500000021'})
        call = self.linked_call('1764600000.6', supplier, supplier.phone)
        load().migrate(self.env.cr, None)
        self.assertEqual(call.partner_id, supplier)
