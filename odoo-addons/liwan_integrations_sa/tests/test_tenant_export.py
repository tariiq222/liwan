# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The websites of every company in the tenant export, and nothing that lets a reader act as one of them."""
from odoo.tests import tagged

from .tenant_export_columns import COLUMNS
from .test_integration_keys_auth import FORM_COMPONENT, ORIGIN, IntegrationKeyCase
from odoo.addons.liwan_api.tests.tenant_export_support import (
    assert_columns_pinned,
    assert_contribution,
    rows_of,
)
from odoo.addons.liwan_integrations_sa.models.constants import (
    SITE_COMPONENT_MODEL,
    SITE_MODEL,
)


@tagged('post_install', '-at_install', 'liwan')
class TestIntegrationsTenantExport(IntegrationKeyCase):

    def exported(self, key):
        """The rows of a dataset as ``{id: {column: value}}``."""
        dataset = assert_contribution(self, COLUMNS)[key]
        return {row[0]: dict(zip(dataset['header'], row, strict=True)) for row in rows_of(dataset)}

    def test_sites_and_components_of_every_company_are_exported_under_their_own_company(self):
        site, _value = self.make_site(visitor_limit_per_minute=7)
        site.write({'human_check_connection_id': self.make_turnstile().id, 'active': False})
        foreign, _value = self.make_site(company=self.other)
        sites, components = self.exported('integrations_sites'), self.exported('integrations_site_components')
        row = sites[site.id]
        self.assertEqual(
            (row['name'], row['active'], row['company_id'], row['human_check_connection_id'], row['visitor_limit_per_minute']),
            ('Test site', False, self.env.company.id, site.human_check_connection_id.id, 7),
        )
        self.assertEqual(sites[foreign.id]['company_id'], self.other.id)
        for record in (site, foreign):
            row = components[record.component_ids.id]
            self.assertEqual(
                (row['site_id'], row['component'], row['company_id']), (record.id, FORM_COMPONENT, record.company_id.id),
            )

    def test_the_settings_of_a_site_key_are_exported_without_its_value_or_hash(self):
        site, value = self.make_site(rate_limit_per_minute=30)
        secret, secret_value = self.make_key()
        key = site._liwan_key()
        rows = self.exported('integrations_site_keys')
        row = rows[key.id]
        self.assertEqual(
            (row['bound_res_id'], row['company_id'], row['prefix'], row['allowed_origins'], row['rate_limit_per_minute']),
            (site.id, self.env.company.id, key.prefix, f'["{ORIGIN}"]', 30),
        )
        self.assertNotIn(secret.id, rows)
        exported = ' '.join(str(self.exported(dataset)) for dataset in COLUMNS)
        for hidden in (value, key.value_hash, secret_value, secret.value_hash, secret.prefix):
            self.assertNotIn(hidden, exported)

    def test_the_manifest_states_that_only_website_keys_are_exported(self):
        datasets = assert_contribution(self, COLUMNS)
        self.assertEqual(datasets['integrations_sites']['models'], (SITE_MODEL,))
        self.assertEqual(datasets['integrations_site_components']['models'], (SITE_COMPONENT_MODEL,))
        self.assertIsNone(datasets['integrations_sites']['filter'])
        self.assertIsNone(datasets['integrations_site_components']['filter'])
        keys = datasets['integrations_site_keys']
        self.assertEqual(keys['filter']['domain'], [('bound_model', '=', SITE_MODEL)])
        self.assertIn('secret keys are not exported', keys['filter']['scope'])

    def test_the_exported_columns_are_pinned(self):
        assert_columns_pinned(self, COLUMNS)
