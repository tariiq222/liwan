# Part of Odoo. See LICENSE file for full copyright and licensing details.
import importlib.util

from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tools.misc import file_path

from .common import CompanyTaxCase

BEFORE = '19.0.1.25.0'


def migrate(cr, stage):
    script = file_path(f'liwan_core/migrations/19.0.1.26.0/{stage}-branch-identity.py')
    spec = importlib.util.spec_from_file_location(f'{stage}_branch_identity', script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.migrate(cr, BEFORE)


@tagged('post_install', '-at_install', 'liwan')
class TestBranchIdentityUpgrade(CompanyTaxCase):
    """liwan_core 19.0.1.26.0 on a branch that was archived before its root changed the price mode."""

    def setUp(self):
        super().setUp()
        self.branch = self.clean_archived_branch
        self.clean_root.write({'account_price_include': 'tax_excluded'})
        self.assertEqual(self.branch.account_price_include, 'tax_included')

    def clear(self, *columns, branch=None):
        # ``account`` queues a chart load for a new branch until the next savepoint, which would give an emptied branch the
        # country of the chart. A commit runs it long before an upgrade.
        self.env.cr.flush()
        for column in columns:
            self.env.cr.execute(f'UPDATE res_partner SET {column} = NULL WHERE id = %s', [(branch or self.branch).partner_id.id])
        self.env.invalidate_all()

    def upgrade(self):
        for stage in ('pre', 'end'):
            migrate(self.env.cr, stage)
        self.env.flush_all()
        self.env.invalidate_all()
        self.assertEqual((self.branch.vat, self.branch.country_id), (self.clean_root.vat, self.clean_root.country_id))

    def book(self):
        self.invoice(self.branch, self.env['account.tax'])

    def test_without_journal_items_the_mode_follows_the_root(self):
        self.clear('vat', 'country_id')
        self.upgrade()
        self.assertEqual(self.branch.account_price_include, 'tax_excluded')

    def test_with_journal_items_the_number_alone_is_taken_and_the_mode_stays(self):
        self.book()
        self.clear('vat')
        self.upgrade()
        self.assertEqual(self.branch.account_price_include, 'tax_included')

    def test_with_journal_items_a_missing_country_stops_the_upgrade_by_name(self):
        self.book()
        self.clear('vat', 'country_id')
        with self.assertRaises(ValidationError) as raised:
            migrate(self.env.cr, 'pre')
        self.assertIn(self.branch.name, str(raised.exception))
        self.assertNotIn(self.clean_branch.name, str(raised.exception))

    def nested(self):
        """A branch of the archived branch, in the price mode of its parent, which is not the one of the root."""
        nested = self.saudi_branch(self.branch, 'Clean nested branch')
        self.assertEqual(nested.account_price_include, 'tax_included')
        return nested

    def test_a_nested_branch_keeps_the_mode_of_a_parent_that_keeps_its_own(self):
        """Stock compares a branch with its parent. The parent lacks no country, so its mode stays, booked items or not."""
        nested = self.nested()
        self.invoice(nested, self.env['account.tax'])
        self.clear('vat', 'country_id', branch=nested)
        self.upgrade()
        self.assertEqual((nested.vat, nested.country_id), (self.clean_root.vat, self.clean_root.country_id))
        self.assertEqual((self.branch | nested).mapped('account_price_include'), ['tax_included', 'tax_included'])

    def test_a_nested_branch_follows_a_parent_that_takes_the_mode_of_the_root(self):
        nested = self.nested()
        for branch in (self.branch, nested):
            self.clear('vat', 'country_id', branch=branch)
        self.upgrade()
        self.assertEqual((nested.vat, nested.country_id), (self.clean_root.vat, self.clean_root.country_id))
        self.assertEqual((self.branch | nested).mapped('account_price_include'), ['tax_excluded', 'tax_excluded'])

    def test_journal_items_of_a_nested_branch_stop_the_parent_that_would_change_its_mode(self):
        nested = self.nested()
        self.invoice(nested, self.env['account.tax'])
        for branch in (self.branch, nested):
            self.clear('vat', 'country_id', branch=branch)
        with self.assertRaises(ValidationError) as raised:
            migrate(self.env.cr, 'pre')
        self.assertIn(self.branch.name, str(raised.exception))
