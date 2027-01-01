# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The 19.0.1.17.0 scripts: the intake's rate buckets lose their kind, and every publishable key of a web form becomes the
key of a website."""
import importlib.util
from pathlib import Path
from unittest.mock import patch

from psycopg2.extras import Json

from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools.sql import column_exists

from .test_crm_lead_intake import ORIGIN, VERIFY, CrmIntakeCase, lead_body
from odoo.addons.liwan_crm.models.integration_registry import (
    INTAKE_MODEL,
    LEAD_FORM_COMPONENT,
)
from odoo.addons.liwan_integrations_sa.models.constants import SITE_MODEL

MIGRATIONS = Path(__file__).parents[1] / 'migrations' / '19.0.1.17.0'
SERVICE_CHECK = (
    Path(__file__).parents[2] / 'liwan_integrations_sa' / 'migrations' / '19.0.1.8.0' / 'end-publishable-keys-site-bound.py'
)
PREVIOUS = '19.0.1.16.0'
OLD_COLUMNS = ('human_check', 'per_client_limit_per_minute')


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem.replace('-', '_'), path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


@tagged('post_install', '-at_install', 'liwan')
class TestCrmSiteMigration(CrmIntakeCase):

    def setUp(self):
        super().setUp()
        self.buckets = load(MIGRATIONS / 'pre-intake-bucket-kind.py')
        self.sites = load(MIGRATIONS / 'post-sites-from-web-forms.py')
        self.check = load(SERVICE_CHECK)

    def old_columns(self, limit=5):
        """The two columns of the intake as 19.0.1.16.0 left them."""
        self.env.flush_all()
        self.env.cr.execute('ALTER TABLE crm_lead_intake ADD COLUMN human_check varchar, ADD COLUMN per_client_limit_per_minute integer')
        self.env.cr.execute(
            "UPDATE crm_lead_intake SET human_check = CASE mode WHEN 'web_form' THEN 'turnstile' ELSE 'off' END,"
            ' per_client_limit_per_minute = %s', [limit])

    def old_key(self, intake, *, company=None, active=True):
        """``(key, value)`` of a publishable key bound to ``intake`` with a scope of its own, as 19.0.1.16.0 made them."""
        site, value = self.make_site(company, forms={})
        key = site._liwan_key()
        self.env.flush_all()
        self.env.cr.execute(
            'UPDATE liwan_integration_key SET bound_model = %s, bound_res_id = %s, scopes = %s, active = %s, name = %s WHERE id = %s',
            [INTAKE_MODEL, intake.id, Json(['crm.leads.create']), active, 'Landing page', key.id])
        self.env.cr.execute('DELETE FROM liwan_integration_site WHERE id = %s', [site.id])
        self.env.invalidate_all()
        return key, value

    def migrate(self, version=PREVIOUS):
        self.sites.migrate(self.env.cr, version)
        self.env.invalidate_all()

    def site_of(self, key):
        self.assertEqual(key.bound_model, SITE_MODEL)
        return self.env[SITE_MODEL].with_context(active_test=False).browse(key.bound_res_id).exists()

    def sites_of(self, company):
        return self.env[SITE_MODEL].with_context(active_test=False).search([('company_id', '=', company.id)])

    def test_a_publishable_key_becomes_a_site_with_the_same_hash(self):
        foreign = self.make_intake(self.other_company, name='Foreign form', mode='web_form')
        key, _value = self.old_key(self.form)
        foreign_key, _foreign_value = self.old_key(foreign, company=self.other_company)
        secret, _secret_value = self.make_key(self.server)
        stored = key.read(['value_hash', 'prefix', 'allowed_origins', 'rate_limit_per_minute', 'kind'])
        secret_before = secret.read(['bound_model', 'bound_res_id', 'scopes', 'active'])
        self.old_columns()
        self.migrate()
        self.assertEqual(key.read(['value_hash', 'prefix', 'allowed_origins', 'rate_limit_per_minute', 'kind']), stored)
        self.env.cr.execute('SELECT scopes IS NULL FROM liwan_integration_key WHERE id IN %s', [(key | foreign_key)._ids])
        self.assertEqual(self.env.cr.fetchall(), [(True,), (True,)])
        for migrated, company, intake in ((key, self.company, self.form), (foreign_key, self.other_company, foreign)):
            with self.subTest(company=company.name):
                site = self.site_of(migrated)
                self.assertEqual((site.name, site.company_id, site.active), ('Landing page', company, True))
                self.assertEqual(site._liwan_enabled_components(), (LEAD_FORM_COMPONENT,))
                self.assertEqual([(form.name, form.intake_id, form.company_id) for form in site.crm_form_ids], [('default', intake, company)])
                self.assertEqual(site._liwan_key(), migrated)
        self.assertEqual(secret.read(['bound_model', 'bound_res_id', 'scopes', 'active']), secret_before)
        # What the integrations service asks at the end of the upgrade, and the rules of the key model.
        self.check.migrate(self.env.cr, '19.0.1.7.0')
        (key | foreign_key)._check_key_rules()

    def test_the_visitor_limit_and_the_lowest_connected_turnstile_are_copied(self):
        self.connection.state = 'disabled'
        lowest = self.connect_turnstile(external_id='0x4AAAAAAA-second')
        self.connect_turnstile(external_id='0x4AAAAAAA-third')
        foreign = self.make_intake(self.other_company, name='Foreign form', mode='web_form')
        key, _value = self.old_key(self.form)
        foreign_key, _foreign_value = self.old_key(foreign, company=self.other_company)
        self.old_columns(limit=17)
        self.migrate()
        site, foreign_site = self.site_of(key), self.site_of(foreign_key)
        self.assertEqual((site.visitor_limit_per_minute, site.human_check_connection_id), (17, lowest))
        # No connection of its own company: none, never another company's.
        self.assertFalse(foreign_site.human_check_connection_id)

    def test_a_disabled_key_gives_an_inactive_site_and_an_active_key(self):
        key, value = self.old_key(self.form, active=False)
        self.old_columns()
        self.migrate()
        site = self.site_of(key)
        self.assertEqual((site.active, key.active), (False, True))
        self.assertEqual(self.post_form(value).status_code, 404)
        site.active = True
        self.assertEqual(self.post_form(value).status_code, 202)

    def test_a_key_of_a_missing_or_server_intake_stops_the_upgrade_naming_it(self):
        gone = self.make_intake(name='Gone form', mode='web_form')
        foreign = self.make_intake(self.other_company, name='Foreign form', mode='web_form')
        good, _good_value = self.old_key(self.form)
        self.old_columns()
        for label, intake in (('missing', gone), ('server', self.server), ('another company', foreign)):
            with self.subTest(label), self.env.cr.savepoint() as savepoint:
                key, _value = self.old_key(intake)
                if intake == gone:
                    intake.unlink()
                    self.env.flush_all()
                with self.assertRaisesRegex(UserError, rf'\b{key.id} \(Landing page\)') as raised:
                    self.migrate()
                self.assertNotIn(f'{good.id} (', str(raised.exception))
                savepoint.rollback()
                self.env.invalidate_all()
        # Nothing was changed before it stopped.
        self.assertEqual(good.bound_model, INTAKE_MODEL)
        self.assertFalse(self.sites_of(self.company))
        self.assertTrue(column_exists(self.env.cr, 'crm_lead_intake', 'per_client_limit_per_minute'))

    def test_a_second_run_changes_nothing_and_a_fresh_install_runs_nothing(self):
        key, _value = self.old_key(self.form)
        self.old_columns()
        self.migrate(version=None)
        self.assertEqual(key.bound_model, INTAKE_MODEL)
        self.assertTrue(column_exists(self.env.cr, 'crm_lead_intake', 'human_check'))
        self.migrate()
        site = self.site_of(key)
        after = (site.read(), site.crm_form_ids.read(), key.read())
        self.migrate()
        self.assertEqual(self.sites_of(self.company), site)
        self.assertEqual((site.read(), site.crm_form_ids.read(), key.read()), after)

    def test_the_old_value_still_creates_a_lead_after_the_migration(self):
        _key, value = self.old_key(self.form)
        self.assertEqual(self.post_form(value).status_code, 404, 'the old binding no longer opens the route')
        self.old_columns(limit=3)
        self.migrate()
        response = self.post_form(value)
        self.assertEqual((response.status_code, response.json()), (202, {'status': 'received'}), response.text)
        lead = self.env['crm.lead'].search([('company_id', '=', self.company.id)])
        self.assertEqual(lead.liwan_intake_id, self.form)
        # The human check still runs, and the copied limit still counts the visitor.
        refused = self.post_form(value, verify={'success': False, 'hostname': '', 'error_codes': ()})
        self.assertEqual((refused.status_code, refused.json()['field']), (422, 'human_check'))
        self.assertEqual(self.post_form(value, lead_body(human_check_token='')).status_code, 422)
        with patch(VERIFY) as verify:
            self.assertEqual(self.call(value, lead_body(human_check_token='token'), origin=ORIGIN).status_code, 429)
        verify.assert_not_called()
        self.assertEqual(self.lead_count(), 1)

    def test_the_intake_columns_and_the_bucket_kind_are_gone(self):
        cr = self.env.cr
        gone = [('crm_lead_intake', column) for column in OLD_COLUMNS] + [('liwan_crm_lead_intake_bucket', 'kind')]
        for table, column in gone:
            self.assertFalse(column_exists(cr, table, column), f'{table}.{column} in the upgraded database')
        self.old_columns()
        Bucket = self.env['liwan.crm.lead.intake.bucket']
        Bucket._liwan_charge(self.server)
        self.env.flush_all()
        cr.execute("ALTER TABLE liwan_crm_lead_intake_bucket ADD COLUMN kind varchar DEFAULT 'intake'")
        self.buckets.migrate(cr, None)
        self.assertEqual(self.bucket_total(self.server), 1, 'a fresh install runs nothing')
        for _run in range(2):
            self.buckets.migrate(cr, PREVIOUS)
            self.migrate()
        for table, column in gone:
            self.assertFalse(column_exists(cr, table, column), f'{table}.{column}')
        self.env.invalidate_all()
        self.assertFalse(Bucket.search([]))
        # A later run finds no old layout, so it leaves the counters of the new one.
        self.assertEqual(Bucket._liwan_charge(self.server), 0)
        self.buckets.migrate(cr, PREVIOUS)
        self.assertEqual(self.bucket_total(self.server), 1)
