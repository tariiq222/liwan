# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The website record, its enabled components and the rules of its one key (spec 2027-01-01, sections 5.1 to 5.3)."""
from psycopg2.errors import CheckViolation, UniqueViolation

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .test_integration_keys_auth import (
    BOUND_MODEL,
    FORM_COMPONENT,
    ITEMS_COMPONENT,
    ORIGIN,
    IntegrationKeyCase,
)
from odoo.addons.liwan_integrations_sa.models.constants import (
    SITE_COMPONENT_MODEL,
    SITE_MODEL,
)

TURNSTILE_KEY = '0x4AAAAAAA-site-key-0123'


@tagged('post_install', '-at_install', 'liwan')
class TestIntegrationSites(IntegrationKeyCase):

    def make_turnstile(self, company=None):
        return self.env['liwan.integration.connection'].create({
            'company_id': (company or self.env.company).id, 'provider': 'turnstile', 'external_id': TURNSTILE_KEY,
            'state': 'connected',
        })

    def set_by_sql(self, key, assignment, *params):
        self.env.flush_all()
        self.env.cr.execute(f'UPDATE liwan_integration_key SET {assignment} WHERE id = %s', [*params, key.id])

    def test_a_site_is_created_with_one_publishable_key_without_scopes(self):
        site, value = self.make_site(rate_limit_per_minute=30)
        key = site._liwan_key()
        self.assertRegex(value, r'^liwan_pk_[A-Za-z0-9_-]{43}$')
        self.assertEqual((key.kind, key.scopes, key.bound_model, key.bound_res_id), ('publishable', False, SITE_MODEL, site.id))
        self.assertEqual((key.name, key.company_id), (site.name, site.company_id))
        self.assertEqual((key.allowed_origins, key.rate_limit_per_minute), ([ORIGIN], 30))
        self.assertEqual((site.company_id, site.active, site.visitor_limit_per_minute, site.revision), (self.env.company, True, 5, 1))
        self.env.cr.execute('SELECT scopes IS NULL FROM liwan_integration_key WHERE id = %s', [key.id])
        self.assertTrue(self.env.cr.fetchone()[0])

    def test_a_second_key_for_the_site_is_refused(self):
        site, _value = self.make_site()
        with mute_logger('odoo.sql_db'), self.assertRaises(UniqueViolation):
            self.make_site_key(site)

    def make_site_key(self, site, **values):
        """A key given field by field, as no settings route makes one."""
        return self.make_key(**{
            'kind': 'publishable', 'scopes': False, 'bound_model': SITE_MODEL, 'bound_res_id': site.id,
            'allowed_origins': [ORIGIN], **values,
        })

    def test_a_publishable_key_must_be_site_bound_and_a_secret_key_never_is(self):
        foreign = self.env[SITE_MODEL].create({'name': 'Foreign without a key', 'company_id': self.other.id})
        site = self.env[SITE_MODEL].create({'name': 'Without a key'})
        customer = self.env['res.partner'].create({'name': 'Customer', 'company_id': self.env.company.id})
        secret = {'kind': 'secret', 'allowed_origins': False}
        refused = {
            'publishable without a binding': {'bound_model': False, 'bound_res_id': False, 'scopes': ['test_keys.bound']},
            'publishable on an application record': {
                'bound_model': BOUND_MODEL, 'bound_res_id': self.intake.id, 'scopes': ['test_keys.bound'],
            },
            'publishable on a site of another company': {'bound_res_id': foreign.id},
            'publishable on a missing site': {'bound_res_id': site.id + 1000},
            'publishable with a customer': {'customer_id': customer.id},
            'publishable without origins': {'allowed_origins': False},
            'secret on a site without scopes': secret,
            'secret with a browser-only scope': {
                **secret, 'bound_model': BOUND_MODEL, 'bound_res_id': self.intake.id, 'scopes': ['test_keys.items'],
            },
        }
        # Scopes beside the site binding never reach the rules of the model: the CHECK refuses the row itself.
        refused_by_check = {
            'publishable with scopes of its own': {'scopes': ['test_keys.bound']},
            'secret on a site': {**secret, 'scopes': ['test_keys.bound']},
        }
        for name, values in refused.items():
            with self.subTest(name), self.assertRaises(ValidationError):
                self.make_site_key(site, **values)
        for name, values in refused_by_check.items():
            with self.subTest(name), mute_logger('odoo.sql_db'), self.assertRaises(CheckViolation):
                self.make_site_key(site, **values)
        self.assertTrue(self.make_site_key(site))

    def test_scopes_are_null_exactly_for_a_site_key(self):
        site, _value = self.make_site()
        secret, _value = self.make_key()
        for name, key, assignment, params in (
            ('a site key with scopes', site._liwan_key(), 'scopes = %s::jsonb', ['["test_keys.bound"]']),
            ('a secret key without scopes', secret, 'scopes = NULL', []),
            ('a site key that leaves its site', site._liwan_key(), 'bound_model = NULL', []),
        ):
            with self.subTest(name), mute_logger('odoo.sql_db'), self.assertRaises(CheckViolation):
                self.set_by_sql(key, assignment, *params)

    def test_the_scopes_and_the_site_of_a_key_are_fixed(self):
        key, _value = self.make_publishable()
        for values in ({'scopes': ['test_keys.bound']}, {'bound_res_id': self.site.id}):
            with self.subTest(values=values), self.assertRaises(UserError):
                key.write(values)

    def test_deleting_a_site_deletes_its_key_and_leaves_an_audit_row(self):
        site, _value = self.make_site()
        key = site._liwan_key()
        key_id, rows = key.id, site.component_ids
        self.assertTrue(rows)
        site.unlink()
        self.assertFalse(key.exists() | self.env['liwan.integration.key'].search([('id', '=', key_id)]))
        self.assertFalse(rows.exists())
        audit = self.env['liwan.integration.key.audit'].search([('key_record_id', '=', key_id)])
        self.assertEqual(set(audit.mapped('action')), {'create', 'delete'})

    def test_the_key_follows_the_name_of_its_site(self):
        site, _value = self.make_site()
        site.name = 'Renamed'
        self.assertEqual(site._liwan_key().name, 'Renamed')

    def test_rotation_keeps_the_key_row(self):
        site, value = self.make_site()
        key = site._liwan_key()
        new_value = site._liwan_rotate_key()
        self.assertNotEqual(new_value, value)
        self.assertEqual(site._liwan_key(), key)

    def test_the_company_of_a_site_is_fixed(self):
        site, _value = self.make_site()
        with self.assertRaises(UserError):
            site.company_id = self.other

    def test_the_human_check_connection_is_of_the_same_company_and_a_human_check_provider(self):
        site, _value = self.make_site()
        for name, connection in (
            ('another company', self.make_turnstile(self.other)), ('another provider', self.intake),
        ):
            with self.subTest(name), self.assertRaises(ValidationError):
                site.human_check_connection_id = connection
        connection = self.make_turnstile()
        self.assertEqual(connection._liwan_definition()['capabilities'], ('human_check',))
        site.human_check_connection_id = connection
        self.assertEqual(site.human_check_connection_id, connection)

    def test_a_connection_a_site_names_is_in_use(self):
        registry, connection = self.env['liwan.integration.registry'], self.make_turnstile()
        site, _value = self.make_site()
        self.assertNotIn('turnstile.human_check', registry._liwan_connection_uses(connection))
        site.human_check_connection_id = connection
        self.assertIn('turnstile.human_check', registry._liwan_connection_uses(connection))
        site.active = False
        self.assertIn('turnstile.human_check', registry._liwan_connection_uses(connection), 'an archived site keeps its connection')

    def test_the_visitor_limit_is_1_to_60(self):
        site, _value = self.make_site()
        for limit in (1, 60):
            site.visitor_limit_per_minute = limit
            self.env.flush_all()
        for limit in (0, 61):
            with self.subTest(limit=limit), mute_logger('odoo.sql_db'), self.assertRaises(CheckViolation):
                site.visitor_limit_per_minute = limit
                self.env.flush_all()

    def test_enabling_twice_keeps_one_row_and_disabling_keeps_the_field_values(self):
        site, _value = self.make_site(components=())
        self.assertEqual(site._liwan_enabled_components(), ())
        site._liwan_set_component(FORM_COMPONENT, True, {'visitor_limit_per_minute': 9})
        site._liwan_set_component(FORM_COMPONENT, True, {})
        self.assertEqual(self.env[SITE_COMPONENT_MODEL].search_count([('site_id', '=', site.id)]), 1)
        self.assertEqual(site._liwan_enabled_components(), (FORM_COMPONENT,))
        for _ in range(2):
            site._liwan_set_component(FORM_COMPONENT, False, {})
            self.assertEqual(site._liwan_enabled_components(), ())
        self.assertEqual(site.visitor_limit_per_minute, 9)
        site._liwan_set_component(ITEMS_COMPONENT, True, {})
        site._liwan_set_component(FORM_COMPONENT, True, {})
        self.assertEqual(site._liwan_enabled_components(), (FORM_COMPONENT, ITEMS_COMPONENT), 'in registration order')

    def test_an_unknown_component_and_a_field_it_does_not_declare_are_refused(self):
        site, _value = self.make_site(components=())
        for key, values in (('test_keys.nothing', {}), (FORM_COMPONENT, {'name': 'Taken'}), (ITEMS_COMPONENT, {'active': False})):
            with self.subTest(key=key), self.assertRaises(ValidationError):
                site._liwan_set_component(key, True, values)
        self.assertFalse(site.component_ids)

    def test_the_machine_identity_reads_sites_and_components_and_writes_neither(self):
        mine, _value = self.make_site()
        foreign, _value = self.make_site(company=self.other)
        for model, own in ((SITE_MODEL, mine), (SITE_COMPONENT_MODEL, mine.component_ids)):
            records = self.env[model].with_user(self.machine).with_context(allowed_company_ids=self.env.company.ids)
            self.assertEqual(records.search([]), own, 'pinned to one company')
            for operation in ('write', 'create', 'unlink'):
                with self.subTest(model=model, operation=operation), self.assertRaises(AccessError):
                    records.browse(own.ids).check_access(operation)
        with self.assertRaises(AccessError):
            foreign.with_user(self.machine).with_context(allowed_company_ids=self.env.company.ids).read(['name'])

    def test_a_manager_and_a_reader_reach_the_sites_of_their_company_only(self):
        mine, _value = self.make_site()
        foreign, _value = self.make_site(company=self.other)
        for user, writes in ((self.admin, True), (self.reader, False)):
            for model, own, other in (
                (SITE_MODEL, mine, foreign), (SITE_COMPONENT_MODEL, mine.component_ids, foreign.component_ids),
            ):
                with self.subTest(user=user.login, model=model):
                    records = self.env[model].with_user(user)
                    here = records.with_context(allowed_company_ids=self.env.company.ids)
                    self.assertEqual(here.search([]), own)
                    for operation in ('write', 'unlink'):
                        self.assertEqual(here.browse(own.ids).has_access(operation), writes)
                        self.assertFalse(here.browse(other.ids).has_access(operation))
                    self.assertFalse(here.browse(other.ids).has_access('read'))
        employee = self.env[SITE_MODEL].with_user(self.employee)
        self.assertFalse(employee.has_access('read'))
