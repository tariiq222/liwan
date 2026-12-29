# Part of Odoo. See LICENSE file for full copyright and licensing details.
import io
import re
from pathlib import Path

import openpyxl

from odoo.tests import new_test_user, tagged

from .common import LiwanSubscriptionsCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_customers.models.privacy_hooks import ACTION_RETAIN
from odoo.addons.liwan_subscriptions.models import gate

ADDON = Path(__file__).resolve().parents[1]
WALL_CLOCK = re.compile(r'Date\.today\(|date\.today\(|datetime\.now\(|datetime\.today\(|Datetime\.now\(|Datetime\.today\(|\.utcnow\(')


@tagged('post_install', '-at_install', 'liwan')
class TestNoWallClock(LiwanSubscriptionsCase):

    def test_no_file_of_the_addon_reads_the_server_clock_for_a_day(self):
        """Every date of the addon comes from ``_liwan_today``, in the company's timezone."""
        offenders = []
        for path in sorted(ADDON.rglob('*.py')):
            if 'tests' in path.parts:
                continue
            for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
                if WALL_CLOCK.search(line.split('#')[0]) and 'fields.Datetime.now' not in line:
                    offenders.append(f'{path.relative_to(ADDON)}:{number}: {line.strip()}')
        self.assertEqual(offenders, [])

    def test_the_model_clock_is_the_companys_day(self):
        self.assertEqual(self.env['liwan.subscription']._liwan_today(), self.START)


@tagged('post_install', '-at_install', 'liwan')
class TestPickHooks(LiwanSubscriptionsCase):

    def test_whoever_manages_picks_customers_and_products_and_a_reader_prices(self):
        customers, products = self.env['liwan.customers.service'], self.env['liwan.products.service']
        self.assertTrue(customers.with_user(self.manage_only)._liwan_can_pick())
        self.assertTrue(products.with_user(self.manage_only)._liwan_can_pick())
        self.assertFalse(customers.with_user(self.reader)._liwan_can_pick())
        self.assertFalse(products.with_user(self.reader)._liwan_can_pick())
        self.assertTrue(products.with_user(self.reader)._liwan_can_price())
        self.assertIn('subscriptions.enabled', customers._liwan_customers_feature_keys())
        self.assertIn('subscriptions.enabled', products._liwan_products_feature_keys())


@tagged('post_install', '-at_install', 'liwan')
class TestPrivacyAndExport(LiwanSubscriptionsCase):

    def hooks(self):
        return self.env['liwan.customers.privacy.hooks']

    def test_the_customer_export_carries_the_subscriptions(self):
        subscription = self.make()
        partners = subscription.partner_id
        sheets = {sheet['key']: sheet for sheet in self.hooks()._liwan_subject_export(partners)}
        self.assertEqual([row[0] for row in sheets['subscriptions']['rows']], [subscription.id])
        preview = {item['key']: item for item in self.hooks()._liwan_subject_erase_preview(partners)}
        self.assertEqual((preview['subscriptions']['action'], preview['subscriptions']['count']), (ACTION_RETAIN, 1))
        self.assertIn('subscriptions', self.hooks()._liwan_subject_coverage())

    def test_an_erase_is_refused_while_a_subscription_is_live(self):
        subscription = self.make()
        with self.assertRaises(LiwanAccessRule) as caught:
            self.hooks()._liwan_subject_erase(subscription.partner_id)
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'erase_incomplete'))

    def test_an_erase_clears_the_administrator_of_an_ended_subscription_and_keeps_the_record(self):
        subscription = self.make()
        subscription._liwan_end('over')
        revision = subscription.revision
        counts = self.hooks()._liwan_subject_erase(subscription.partner_id)
        subscription.invalidate_recordset()
        self.assertEqual(counts['subscriptions'], 1)
        self.assertEqual((subscription.admin_name, subscription.admin_login), (f'Erased {subscription.id}', f'erased-{subscription.id}'))
        # Two revisions (the customer's own data, then the administrator), told in one event.
        self.assertEqual((subscription.status, subscription.revision), ('ended', revision + 2))

    def test_a_privacy_caller_without_subscriptions_read_is_answered_and_told_what_is_missing(self):
        """A system administrator holds the privacy capabilities and no Subscriptions one."""
        subscription = self.make()
        subscription._liwan_end('over')
        admin = new_test_user(
            self.env, login='subscriptions_privacy_admin', password='subscriptions_privacy_admin_pass_123',
            name='Privacy administrator', groups='liwan_core.group_employee',
        )
        self.env['liwan.access.service']._liwan_replace_assignments(
            admin, [{'role_id': self.env.ref('liwan_core.role_system_admin').id, 'company_id': self.company.id}],
        )
        customer = subscription.partner_id
        privacy = f'/api/v1/customers/{customer.id}/privacy'
        missing = {'key': 'subscriptions', 'owner': 'liwan_subscriptions', 'reason': 'caller_cannot_reach_all_records'}

        preview = self.call(admin, 'POST', f'{privacy}/erase-preview')
        self.assertIn(missing, preview['incomplete'])
        item = next(item for item in preview['items'] if item['key'] == 'subscriptions')
        self.assertEqual((item['count'], item['complete']), (0, False))

        export = self.api_as(admin, 'POST', f'{privacy}/export', json={'reason': 'Access request'})
        self.assertEqual(export.status_code, 200, export.text)
        workbook = openpyxl.load_workbook(io.BytesIO(export.content))
        self.assertIn(tuple(missing.values()), list(workbook['Not included'].values))
        self.assertEqual(len(list(workbook['Subscriptions'].values)), 1, 'the header only')

        refusal = self.call(
            admin, 'POST', f'{privacy}/erase',
            json={'token': preview['token'], 'confirmation': customer.name, 'reason': 'Request'}, expect=409,
        )
        self.assertEqual(refusal['code'], 'erase_incomplete', refusal)
        subscription.invalidate_recordset()
        self.assertEqual((subscription.admin_name, subscription.admin_login), ('Sara', 'sara@rowad.example.sa'))

    def test_the_tenant_export_has_a_dataset_for_each_model_and_names_the_notice_log(self):
        export = self.env['liwan.tenant.export.hooks']
        keys = {dataset['key'] for dataset in export._liwan_export_datasets() if dataset['app'] == 'subscriptions'}
        self.assertEqual(
            keys, {'subscriptions', 'subscription_lines', 'subscription_charges', 'subscription_charge_lines', 'subscription_log', 'subscriptions_settings'},
        )
        self.assertIn('liwan.subscription.notice', export._liwan_export_technical_models())

    def test_the_tenant_export_tells_the_base_alone_from_no_choice_of_modules(self):
        unchosen, base = self.make().line_ids[0], self.make().line_ids[0]
        with gate.opened('liwan.subscription.line'):
            base.options = []
        dataset = next(
            item for item in self.env['liwan.tenant.export.hooks']._liwan_export_datasets() if item['key'] == 'subscription_lines'
        )
        rows, _last, _done = dataset['rows'](0, 100000)
        exported = {row[0]: row[dataset['header'].index('options')] for row in rows}
        self.assertEqual((exported[unchosen.id], exported[base.id]), (None, '[]'))
