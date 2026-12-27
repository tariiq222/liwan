# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The 19.0.1.15.0 migration clears the customer of a call only when that link is provably wrong."""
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

    def customer(self, name, number, **values):
        return self.env['res.partner'].create({'name': name, 'phone': number, 'liwan_party': True, **values})

    def migrated(self, *calls):
        """Run the migration twice; the customer each call is left with after either run."""
        migration = load()
        outcomes = []
        for _run in range(2):
            migration.migrate(self.env.cr, PREVIOUS)
            self.env.invalidate_all()
            outcomes.append([call.partner_id for call in calls])
        self.assertEqual(outcomes[0], outcomes[1])
        return outcomes[0]

    def test_a_provably_wrong_link_is_cleared(self):
        nobody = self.env['res.partner']
        supplier = nobody.create({'name': 'Supplier', 'phone': '+966500000021'})
        first = self.customer('First', '+966500000022')
        self.customer('Second', '+966500000022')
        active = self.customer('Active', '+966500000023')
        archived = self.customer('Archived', '+966500000023', active=False)
        calls = [
            self.linked_call('1764600000.1', supplier, supplier.phone),
            self.linked_call('1764600000.2', supplier, PARTNER_NUMBER),
            self.linked_call('1764600000.3', first, first.phone),
            self.linked_call('1764600000.4', active, active.phone),
            self.linked_call('1764600000.5', archived, archived.phone),
        ]
        with self.assertLogs('odoo.addons.liwan_telephony.migrations', 'INFO') as logs:
            self.assertEqual(self.migrated(*calls), [nobody] * len(calls))
        self.assertEqual([record.args for record in logs.records], [
            (len(calls), sorted(call.id for call in calls)), (0, []),
        ])

    def test_a_link_that_may_be_right_is_kept(self):
        changed = self.customer('Changed', '+966500000031')
        replaced = self.customer('Replaced', '+966500000032')
        lost = self.customer('Lost', '+966500000033')
        archived = self.customer('Archived', '+966500000034', active=False)
        branch = self.env['res.company'].create({'name': 'Holder branch', 'parent_id': self.company.id})
        scoped = self.customer('Scoped', '+966500000035')
        self.customer('Of another branch', '+966500000035', company_id=branch.id)
        customers = [changed, replaced, lost, archived, scoped]
        calls = [
            self.linked_call(f'1764600001.{index}', customer, customer.phone)
            for index, customer in enumerate(customers)
        ]
        changed.phone = '+966500000041'
        replaced.phone = '+966500000042'
        self.customer('New holder', '+966500000032')
        lost.phone = False
        self.assertEqual(self.migrated(*calls), customers)
        self.assertEqual(self.call.partner_id, self.partner)

    def test_a_call_without_a_number_and_an_unlinked_call_are_left_alone(self):
        supplier = self.env['res.partner'].create({'name': 'Supplier', 'phone': '+966500000021'})
        no_number = self.linked_call('1764600002.1', supplier, False)
        unlinked = self.linked_call('1764600002.2', self.env['res.partner'], PARTNER_NUMBER)
        self.assertEqual(self.migrated(no_number, unlinked), [supplier, self.env['res.partner']])

    def test_a_new_install_changes_nothing(self):
        supplier = self.env['res.partner'].create({'name': 'Supplier', 'phone': '+966500000021'})
        call = self.linked_call('1764600000.6', supplier, supplier.phone)
        load().migrate(self.env.cr, None)
        self.assertEqual(call.partner_id, supplier)
