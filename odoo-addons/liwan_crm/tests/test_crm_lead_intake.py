# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The CRM lead intake: its settings routes, the Turnstile connection and the lead route of integration keys."""
import base64
import csv
import io
import os
import threading
import time
from datetime import timedelta
from unittest.mock import MagicMock, patch

from psycopg2.errors import (
    DeadlockDetected,
    LockNotAvailable,
    SerializationFailure,
    UniqueViolation,
)

from odoo import SUPERUSER_ID, Command, api, fields
from odoo.exceptions import AccessError, ConcurrencyError, UserError, ValidationError
from odoo.sql_db import db_connect
from odoo.tests import tagged

from .common import LiwanCrmCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_core.models import secret_box
from odoo.addons.liwan_crm.models import crm_lead_awaiting
from odoo.addons.liwan_crm.models.crm_lead_intake_bucket import INTAKE, OVERFLOW
from odoo.addons.liwan_crm.providers import turnstile
from odoo.addons.liwan_crm.serializers import free_mail
from odoo.addons.liwan_integrations_sa.controllers.integration import (
    charge_publishable_key,
)
from odoo.addons.liwan_integrations_sa.models import integration_key_usage
from odoo.addons.liwan_integrations_sa.models.constants import INTEGRATION_USER

INTAKES = '/api/v1/crm/intakes'
LEADS = '/api/v1/integration/crm/leads'
ORIGIN = 'https://forms.example.com'
SITE_KEY = '0x4AAAAAAA-site-key-0123'
SECRET_KEY = 'turnstile-secret-key-0123456789'
WRONG_VALUE = 'liwan_sk_' + 'A' * 43
VERIFY = 'odoo.addons.liwan_crm.providers.turnstile.verify'
CHARGE_KEY = 'odoo.addons.liwan_crm.controllers.lead_intake.charge_publishable_key'
PASSED = {'success': True, 'hostname': 'forms.example.com', 'error_codes': ()}
MODES = {'saas': 'control_plane', 'non_saas': 'local_policy'}
PHONE = '+966 50 123 4567'
PHONE_E164 = '+966501234567'


def lead_body(**values):
    return {'name': 'Visitor One', 'email': 'visitor@acme-corp.com', **values}


@tagged('post_install', '-at_install', 'liwan')
class TestCrmLeadIntake(LiwanCrmCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        key = base64.urlsafe_b64encode(os.urandom(32)).decode()
        key_patch = patch.dict(os.environ, {secret_box.KEYS_ENV: f'k1:{key}', secret_box.KEY_ID_ENV: 'k1'})
        key_patch.start()
        cls.addClassCleanup(key_patch.stop)
        cls.machine = cls.env.ref(INTEGRATION_USER)
        cls.source = cls.env.ref('liwan_crm.source_website')
        cls.set_settings(distribution_mode='manual')

    def setUp(self):
        super().setUp()
        # The routes of this addon were defined after the routing map may have been built.
        self.env.registry.clear_cache('routing')
        # The scheduled action commits after every batch; the test transaction must stay open.
        self.commits = MagicMock(return_value=float('inf'))
        self.startPatcher(patch.object(type(self.env['ir.cron']), '_commit_progress', self.commits))
        self.server = self.make_intake(name='Server intake')
        self.form = self.make_intake(name='Web form', mode='web_form', human_check='turnstile')
        self.connection = self.connect_turnstile()

    # --- fixtures ---

    def make_intake(self, company=None, **values):
        company = company or self.company
        values = {'name': 'Intake', 'mode': 'server', 'source_id': self.source.id, **values}
        return self.env['crm.lead.intake'].with_company(company).create({'company_id': company.id, **values})

    def connect_turnstile(self, company=None, state='connected'):
        company = company or self.company
        connection = self.env['liwan.integration.connection'].create({
            'company_id': company.id, 'provider': 'turnstile', 'external_id': SITE_KEY, 'state': state,
        })
        connection._liwan_store_secrets({'secret_key': SECRET_KEY})
        return connection

    def other_provider_connection(self):
        """A connection of another provider and its secret, in the same company."""
        connection = self.env['liwan.integration.connection'].search([
            ('company_id', '=', self.company.id), ('provider', '!=', 'turnstile'),
        ], limit=1)
        if not connection:
            connection = self.env['liwan.integration.connection'].create({
                'company_id': self.company.id, 'provider': 'meta', 'external_id': '10000', 'state': 'connected',
            })
            connection._liwan_store_secrets({'access_token': 'other-provider-token-0123456789'})
        return connection

    def make_key(self, intake, company=None, **values):
        company = company or self.company
        publishable = intake.mode == 'web_form'
        values = {
            'name': 'Intake key', 'kind': 'publishable' if publishable else 'secret', 'scopes': ['crm.leads.create'],
            'bound_model': 'crm.lead.intake', 'bound_res_id': intake.id,
            **({'allowed_origins': [ORIGIN]} if publishable else {}), **values,
        }
        return self.env['liwan.integration.key'].with_company(company)._liwan_create_key(values)

    def call(self, value=None, body=None, *, origin=None, headers=None, method='POST'):
        sent = {'Content-Type': 'application/json', **(headers or {})}
        if value is not None:
            sent['Authorization'] = f'Bearer {value}'
        if origin:
            sent['Origin'] = origin
        return self.url_open(LEADS, json=lead_body() if body is None else body, headers=sent, method=method)

    def post_form(self, value, body=None, verify=None):
        body = {'human_check_token': 'token', **(lead_body() if body is None else body)}
        with patch(VERIFY, return_value=verify or PASSED):
            return self.call(value, body, origin=ORIGIN)

    def lead_count(self, company=None):
        return self.env['crm.lead'].with_context(active_test=False).search_count([
            ('company_id', '=', (company or self.company).id),
        ])

    def bucket_total(self, intake, kind=INTAKE):
        buckets = self.env['liwan.crm.lead.intake.bucket'].search([('intake_id', '=', intake.id), ('kind', '=', kind)])
        return sum(buckets.mapped('request_count'))

    def wait_for_a_fresh_minute(self):
        """Rate counters are per minute: start a counting test with enough of the minute left."""
        now = fields.Datetime.now()
        if now.second > 50:
            time.sleep(61 - now.second)

    def set_mode(self, mode):
        profile = self.env.ref('liwan_platform.tenant_profile')
        self.env.cr.execute(
            'UPDATE liwan_tenant_profile SET commercial_mode=%s, entitlement_source=%s, valid_until=NULL WHERE id=%s',
            [mode, MODES[mode], profile.id],
        )
        profile.invalidate_recordset()

    def intake_body(self, **values):
        return {'name': 'Landing page', 'mode': 'server', 'source_id': self.source.id, **values}

    # --- the lead route: keys and bindings ---

    def test_a_secret_key_creates_a_lead_with_the_intake_settings_and_gets_its_id(self):
        team = self.env['crm.team'].create({'name': 'Inbound team', 'company_id': self.company.id})
        tag = self.env['crm.tag'].create({'name': 'Inbound'})
        self.server.write({'team_id': team.id, 'user_id': self.agent.id, 'tag_ids': [Command.set(tag.ids)]})
        _key, value = self.make_key(self.server)
        response = self.call(value, lead_body(phone=PHONE, company='Acme Corp', message='Hello', page_url='https://acme.test/p'))
        self.assertEqual(response.status_code, 202, response.text)
        body = response.json()
        self.assertEqual(body['status'], 'received')
        lead = self.env['crm.lead'].browse(body['lead_id'])
        self.assertEqual(lead.company_id, self.company)
        self.assertEqual(lead.type, 'opportunity')
        self.assertEqual((lead.name, lead.contact_name), ('Visitor One', 'Visitor One'))
        self.assertEqual(lead.email_from, 'visitor@acme-corp.com')
        self.assertEqual(lead.phone_sanitized, PHONE_E164)
        self.assertEqual(lead.partner_name, 'Acme Corp')
        self.assertEqual(lead.source_id, self.source)
        self.assertEqual((lead.team_id, lead.tag_ids), (team, tag))
        self.assertEqual(lead.stage_id, self.env.ref('liwan_crm.stage_new'))
        # The route never assigns: the scheduled action does (the tests below).
        self.assertFalse(lead.user_id)
        self.assertFalse(self.bell_rows(self.agent, lead, 'crm.assigned'))

    # --- the new lead waits for the scheduled action ---

    def post_lead(self, intake, **values):
        _key, value = self.make_key(intake)
        response = self.call(value, lead_body(**values))
        self.assertEqual(response.status_code, 202, response.text)
        return self.env['crm.lead'].browse(response.json()['lead_id'])

    def distribute(self):
        self.env['crm.lead']._liwan_cron_distribute()
        self.env.invalidate_all()

    def test_the_route_stores_the_lead_unassigned_and_awaiting_the_action(self):
        self.set_settings(distribution_mode='round_robin')
        self.server.user_id = self.agent
        lead = self.post_lead(self.server)
        self.assertFalse(lead.user_id)
        self.assertTrue(lead.liwan_awaiting_distribution)
        self.assertEqual(lead.liwan_intake_id, self.server)
        self.assertFalse(self.bell_rows(self.agent, lead, 'crm.assigned'))

    def test_the_action_gives_the_lead_to_the_intake_agent_and_tells_them_once(self):
        self.server.user_id = self.agent
        lead = self.post_lead(self.server)
        self.distribute()
        self.assertEqual(lead.user_id, self.agent)
        self.assertFalse(lead.liwan_awaiting_distribution)
        self.assertEqual(len(self.bell_rows(self.agent, lead, 'crm.assigned')), 1)
        self.distribute()
        self.assertEqual(len(self.bell_rows(self.agent, lead, 'crm.assigned')), 1)

    def test_the_action_gives_the_lead_to_the_company_distribution_when_the_intake_names_no_agent(self):
        self.set_settings(distribution_mode='round_robin')
        lead = self.post_lead(self.server)
        self.distribute()
        self.assertIn(lead.user_id, self.env['liwan.crm.distribution']._liwan_eligible_agents(self.company))
        self.assertFalse(lead.liwan_awaiting_distribution)
        self.assertEqual(len(self.bell_rows(lead.user_id, lead, 'crm.assigned')), 1)
        owner = lead.user_id
        self.distribute()
        self.assertEqual(lead.user_id, owner)
        self.assertEqual(len(self.bell_rows(owner, lead, 'crm.assigned')), 1)

    def test_a_manual_company_leaves_the_lead_in_the_pool_and_clears_the_flag(self):
        lead = self.post_lead(self.server)
        self.distribute()
        self.assertFalse(lead.user_id)
        self.assertFalse(lead.liwan_awaiting_distribution)

    def test_a_lead_taken_closed_or_archived_before_the_action_is_left_as_it_is(self):
        self.server.user_id = self.agent
        taken = self.post_lead(self.server, email='taken@acme-corp.com')
        taken.user_id = self.agent2
        archived = self.post_lead(self.server, email='archived@acme-corp.com')
        archived.active = False
        self.distribute()
        self.assertEqual(taken.user_id, self.agent2)
        self.assertFalse(self.bell_rows(self.agent, taken, 'crm.assigned'))
        self.assertFalse(archived.user_id)
        self.assertFalse((taken | archived).filtered('liwan_awaiting_distribution'))

    def test_the_intake_agent_is_the_one_named_when_the_lead_is_distributed(self):
        self.server.user_id = self.agent
        lead = self.post_lead(self.server)
        self.server.user_id = self.agent2
        self.distribute()
        self.assertEqual(lead.user_id, self.agent2)

    def test_a_deleted_intake_sends_its_lead_to_the_company_distribution(self):
        self.set_settings(distribution_mode='round_robin')
        intake = self.make_intake(name='Gone', user_id=self.agent.id)
        lead = self.post_lead(intake)
        intake.unlink()
        self.assertFalse(lead.liwan_intake_id)
        self.distribute()
        self.assertIn(lead.user_id, self.env['liwan.crm.distribution']._liwan_eligible_agents(self.company))

    def test_one_failing_lead_keeps_its_flag_and_blocks_no_other(self):
        self.server.user_id = self.agent
        first = self.post_lead(self.server, email='first@acme-corp.com')
        broken = self.post_lead(self.server, email='broken@acme-corp.com')
        last = self.post_lead(self.server, email='last@acme-corp.com')
        original = type(first)._liwan_distribute_new

        def fail_for_broken(lead):
            if lead == broken:
                message = 'visitor@acme-corp.com'
                raise ValueError(message)
            return original(lead)

        with patch.object(type(first), '_liwan_distribute_new', fail_for_broken), self.assertLogs(
            'odoo.addons.liwan_crm.models.crm_lead_awaiting', 'ERROR',
        ) as logs:
            self.distribute()
        self.assertEqual((first.user_id, last.user_id), (self.agent, self.agent))
        self.assertTrue(broken.liwan_awaiting_distribution)
        self.assertFalse(broken.user_id)
        self.assertIn(str(broken.id), logs.output[0])
        self.assertNotIn('acme-corp', logs.output[0])
        self.distribute()
        self.assertEqual(broken.user_id, self.agent)
        self.assertFalse(broken.liwan_awaiting_distribution)

    def assert_falls_back_to_the_distribution(self, intake, agent):
        self.set_settings(distribution_mode='round_robin')
        lead = self.post_lead(intake)
        self.distribute()
        self.assertTrue(lead.user_id)
        self.assertNotEqual(lead.user_id, agent)
        self.assertIn(lead.user_id, self.env['liwan.crm.distribution']._liwan_eligible_agents(self.company))
        self.assertFalse(lead.liwan_awaiting_distribution)
        self.assertFalse(self.bell_rows(agent, lead, 'crm.assigned'))

    def test_an_intake_agent_who_lost_the_work_capability_gets_no_lead(self):
        reader = self.custom_user('crm_reader_only', ['crm.leads.read'])
        self.server.user_id = reader
        self.assert_falls_back_to_the_distribution(self.server, reader)

    def test_an_intake_agent_removed_from_the_company_gets_no_lead(self):
        self.server.user_id = self.agent2
        self.agent2.write({'company_ids': [Command.set([self.other_company.id])], 'company_id': self.other_company.id})
        self.assert_falls_back_to_the_distribution(self.server, self.agent2)

    def test_the_action_takes_the_backlog_in_batches_and_commits_each(self):
        self.server.user_id = self.agent
        leads = [self.post_lead(self.server, email=f'b{index}@acme-corp.com') for index in range(5)]
        with patch.object(crm_lead_awaiting, 'DISTRIBUTION_BATCH', 2):
            self.distribute()
        self.assertEqual([call.args[0] for call in self.commits.call_args_list], [2, 2, 1])
        self.assertTrue(all(lead.user_id == self.agent and not lead.liwan_awaiting_distribution for lead in leads))

    def test_a_failing_lead_is_skipped_by_the_run_and_kept_for_the_next(self):
        self.server.user_id = self.agent
        broken = self.post_lead(self.server, email='broken@acme-corp.com')
        later = self.post_lead(self.server, email='later@acme-corp.com')
        original = type(broken)._liwan_distribute_new

        def fail_for_broken(lead):
            if lead == broken:
                message = 'failed'
                raise ValueError(message)
            return original(lead)

        with patch.object(crm_lead_awaiting, 'DISTRIBUTION_BATCH', 1), patch.object(
            type(broken), '_liwan_distribute_new', fail_for_broken,
        ), self.assertLogs('odoo.addons.liwan_crm.models.crm_lead_awaiting', 'ERROR'):
            self.distribute()
        self.assertEqual((later.user_id, broken.liwan_awaiting_distribution), (self.agent, True))

    def test_a_run_out_of_time_wakes_the_action_again_and_leaves_the_rest_awaiting(self):
        self.server.user_id = self.agent
        first, second = (self.post_lead(self.server, email=f't{index}@acme-corp.com') for index in range(2))
        self.commits.return_value = 0
        cron = self.env.ref('liwan_crm.ir_cron_lead_distribution')
        before = self.env['ir.cron.trigger'].search_count([('cron_id', '=', cron.id)])
        with patch.object(crm_lead_awaiting, 'DISTRIBUTION_BATCH', 1):
            self.distribute()
        self.assertEqual((first.user_id, second.user_id), (self.agent, self.env['res.users']))
        self.assertTrue(second.liwan_awaiting_distribution)
        self.assertEqual(self.env['ir.cron.trigger'].search_count([('cron_id', '=', cron.id)]), before + 1)

    def claim_fails(self, times):
        Lead = type(self.env['crm.lead'])
        original, calls = Lead._liwan_awaiting_claim, []

        def claim(model, after_id=0):
            calls.append(after_id)
            if len(calls) <= times:
                raise SerializationFailure
            return original(model, after_id)

        return patch.object(Lead, '_liwan_awaiting_claim', claim), calls

    def test_a_claim_that_meets_a_concurrent_update_is_asked_again_in_a_fresh_transaction(self):
        self.server.user_id = self.agent
        lead = self.post_lead(self.server)
        claim, calls = self.claim_fails(2)
        with claim, patch.object(self.env.cr, 'rollback') as rollback:
            self.distribute()
        self.assertEqual(rollback.call_count, 2)
        self.assertEqual(lead.user_id, self.agent)
        self.assertGreaterEqual(len(calls), 3)

    def test_a_claim_that_keeps_failing_ends_the_run_cleanly_and_asks_for_a_later_one(self):
        self.server.user_id = self.agent
        lead = self.post_lead(self.server)
        cron = self.env.ref('liwan_crm.ir_cron_lead_distribution')
        claim, calls = self.claim_fails(100)
        with claim, patch.object(self.env.cr, 'rollback') as rollback, self.assertLogs(
            'odoo.addons.liwan_crm.models.crm_lead_awaiting', 'WARNING',
        ):
            self.distribute()
        self.assertEqual((rollback.call_count, len(calls)), (crm_lead_awaiting.CLAIM_ATTEMPTS,) * 2)
        self.assertTrue(lead.liwan_awaiting_distribution)
        later = self.env['ir.cron.trigger'].search([('cron_id', '=', cron.id), ('call_at', '>', fields.Datetime.now())])
        self.assertTrue(later)

    def later_triggers(self):
        cron = self.env.ref('liwan_crm.ir_cron_lead_distribution')
        return self.env['ir.cron.trigger'].search([('cron_id', '=', cron.id), ('call_at', '>', fields.Datetime.now())])

    def test_a_lead_that_meets_a_concurrent_update_asks_for_a_run_in_a_minute(self):
        self.server.user_id = self.agent
        lead = self.post_lead(self.server)
        self.assertFalse(self.later_triggers())

        def fail(_lead):
            raise SerializationFailure

        with patch.object(type(lead), '_liwan_distribute_new', fail), self.assertLogs(
            'odoo.addons.liwan_crm.models.crm_lead_awaiting', 'WARNING',
        ) as logs:
            self.distribute()
        self.assertEqual([record.levelname for record in logs.records], ['WARNING'])
        self.assertTrue(lead.liwan_awaiting_distribution)
        self.assertEqual(len(self.later_triggers()), 1)

    def test_a_deadlock_or_a_lock_timeout_on_a_lead_also_asks_for_a_run_in_a_minute(self):
        self.server.user_id = self.agent
        lead = self.post_lead(self.server)

        for error in (DeadlockDetected, LockNotAvailable):
            def fail(_lead, error=error):
                raise error

            with patch.object(type(lead), '_liwan_distribute_new', fail), self.assertLogs(
                'odoo.addons.liwan_crm.models.crm_lead_awaiting', 'WARNING',
            ):
                self.distribute()
        self.assertTrue(lead.liwan_awaiting_distribution)
        self.assertTrue(self.later_triggers())

    def test_a_lead_that_fails_for_another_reason_waits_for_the_safety_net_run(self):
        self.server.user_id = self.agent
        lead = self.post_lead(self.server)

        def fail(_lead):
            raise ValueError

        with patch.object(type(lead), '_liwan_distribute_new', fail), self.assertLogs(
            'odoo.addons.liwan_crm.models.crm_lead_awaiting', 'ERROR',
        ):
            self.distribute()
        self.assertFalse(self.later_triggers())

    def test_a_claim_that_skips_a_lead_another_worker_holds_asks_for_a_run_in_a_minute(self):
        self.server.user_id = self.agent
        first, held = (self.post_lead(self.server, email=f'h{index}@acme-corp.com') for index in range(2))
        Lead = type(first)
        original = Lead.try_lock_for_update
        self.patch(Lead, 'try_lock_for_update', lambda records, *args, **kwargs: original(records - held, *args, **kwargs))
        self.distribute()
        self.assertEqual(first.user_id, self.agent)
        self.assertTrue(held.liwan_awaiting_distribution)
        self.assertEqual(len(self.later_triggers()), 1)

    def test_a_full_claim_asks_for_no_later_run(self):
        self.server.user_id = self.agent
        self.post_lead(self.server)
        self.distribute()
        self.assertFalse(self.later_triggers())

    def test_the_route_asks_for_the_action_to_run_and_a_repeat_does_not(self):
        cron = self.env.ref('liwan_crm.ir_cron_lead_distribution')
        Trigger = self.env['ir.cron.trigger']
        before = Trigger.search_count([('cron_id', '=', cron.id)])
        self.post_lead(self.server, email='wake@acme-corp.com')
        self.assertEqual(Trigger.search_count([('cron_id', '=', cron.id)]), before + 1)
        self.post_lead(self.server, email='wake@acme-corp.com', message='again')
        self.assertEqual(Trigger.search_count([('cron_id', '=', cron.id)]), before + 1)

    def test_the_action_is_a_15_minute_job_of_the_superuser(self):
        cron = self.env.ref('liwan_crm.ir_cron_lead_distribution')
        self.assertEqual((cron.interval_number, cron.interval_type, cron.user_id), (15, 'minutes', self.env.ref('base.user_root')))
        self.assertTrue(cron.active)

    def test_a_lead_made_in_the_product_is_not_awaiting_and_keeps_its_distribution(self):
        self.set_settings(distribution_mode='round_robin')
        lead = self.make_lead(self.agent, name='Typed in')
        self.assertFalse(lead.liwan_awaiting_distribution)
        self.assertFalse(lead.liwan_intake_id)
        created = self.as_manager().api('POST', '/api/v1/crm/opportunities', json={
            'contact_name': 'Via the API', 'phone': '0507654321'})
        self.assertEqual(created.status_code, 200, created.text)
        api_lead = self.env['crm.lead'].browse(created.json()['id'])
        self.assertFalse(api_lead.liwan_awaiting_distribution)
        self.assertTrue(api_lead.user_id)
        self.distribute()
        self.assertEqual(self.env['crm.lead'].search_count([('liwan_awaiting_distribution', '=', True)]), 0)

    def test_a_publishable_key_gets_no_lead_id_and_the_cors_headers(self):
        _key, value = self.make_key(self.form)
        response = self.post_form(value)
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json(), {'status': 'received'})
        self.assertEqual(response.headers['Access-Control-Allow-Origin'], ORIGIN)
        self.assertEqual(self.lead_count(), 1)

    def test_a_key_that_is_wrong_missing_or_lacks_the_scope_gets_the_single_404(self):
        _key, value = self.make_key(self.server)
        scope = {
            'key': 'test_intake.other', 'owner': 'liwan_crm', 'feature': 'crm.enabled', 'browser_safe': False,
            'binding_model': None, 'needs_customer': False,
        }
        registry = type(self.env['liwan.integration.registry'])
        original = registry._liwan_key_scope_definitions
        self.patch(registry, '_liwan_key_scope_definitions', lambda model: (*original(model), scope))
        _other, other_value = self.env['liwan.integration.key'].with_company(self.company)._liwan_create_key(
            {'name': 'No lead scope', 'kind': 'secret', 'scopes': ['test_intake.other']},
        )
        answers = {
            (response.status_code, response.text)
            for response in (self.call(None), self.call(WRONG_VALUE), self.call(other_value))
        }
        self.assertEqual(len(answers), 1)
        self.assertEqual(next(iter(answers))[0], 404)
        self.assertEqual(self.call(value).status_code, 202)
        self.assertEqual(self.lead_count(), 1)

    def test_a_key_creates_leads_only_with_the_settings_of_the_intake_it_is_bound_to(self):
        other = self.make_intake(name='Other intake', source_id=self.env.ref('liwan_crm.source_phone').id)
        _key, value = self.make_key(self.server)
        _other_key, other_value = self.make_key(other)
        first = self.env['crm.lead'].browse(self.call(value, lead_body(email='a@acme-corp.com')).json()['lead_id'])
        second = self.env['crm.lead'].browse(self.call(other_value, lead_body(email='b@acme-corp.com')).json()['lead_id'])
        self.assertEqual(first.source_id, self.source)
        self.assertEqual(second.source_id, self.env.ref('liwan_crm.source_phone'))

    def test_a_disabled_deleted_or_archived_intake_answers_404(self):
        _key, value = self.make_key(self.server)
        self.assertEqual(self.call(value).status_code, 202)
        self.server.active = False
        self.assertEqual(self.call(value, lead_body(email='x@acme-corp.com')).status_code, 404)
        self.server.active = True
        self.assertEqual(self.call(value, lead_body(email='y@acme-corp.com')).status_code, 202)
        self.server.unlink()
        self.assertEqual(self.call(value, lead_body(email='z@acme-corp.com')).status_code, 404)
        self.assertEqual(self.lead_count(), 2)

    def test_a_key_of_the_wrong_kind_for_the_intake_mode_answers_404(self):
        _secret, secret_on_form = self.make_key(self.form, kind='secret', allowed_origins=None)
        _pk, publishable_on_server = self.make_key(self.server, kind='publishable', allowed_origins=[ORIGIN])
        self.assertEqual(self.call(secret_on_form).status_code, 404)
        self.assertEqual(self.post_form(publishable_on_server).status_code, 404)
        self.assertEqual(self.lead_count(), 0)

    def test_another_companys_key_works_in_its_own_company_only(self):
        other_company = self.other_company
        foreign_intake = self.make_intake(other_company, name='Foreign')
        _key, own_value = self.make_key(self.server)
        _foreign_key, foreign_value = self.make_key(foreign_intake, company=other_company)
        self.call(own_value, lead_body(email='same@acme-corp.com'))
        body = self.call(foreign_value, lead_body(email='same@acme-corp.com')).json()
        foreign_lead = self.env['crm.lead'].browse(body['lead_id'])
        # The open lead of the first company is no match for the second company's submission.
        self.assertEqual(foreign_lead.company_id, other_company)
        self.assertEqual((self.lead_count(), self.lead_count(other_company)), (1, 1))
        with self.assertRaises(ValidationError):
            self.make_key(foreign_intake, company=self.company)

    # --- body validation and the free-mail check ---

    def test_the_body_is_validated_with_the_field_named(self):
        _key, value = self.make_key(self.server)
        cases = (
            ({}, 'name'),
            ({'name': ''}, 'name'),
            ({'name': 'x' * 201, 'email': 'a@acme-corp.com'}, 'name'),
            ({'name': 'x'}, 'email'),
            ({'name': 'x', 'email': 'not-an-email'}, 'email'),
            ({'name': 'x', 'email': 'Name <a@acme-corp.com>'}, 'email'),
            ({'name': 'x', 'phone': 'abc'}, 'phone'),
            ({'name': 'x', 'phone': '1' * 33}, 'phone'),
            ({'name': 'x', 'email': 'a@acme-corp.com', 'company': 'c' * 201}, 'company'),
            ({'name': 'x', 'email': 'a@acme-corp.com', 'message': 'm' * 5001}, 'message'),
            ({'name': 'x', 'email': 'a@acme-corp.com', 'page_url': 'http://acme.test'}, 'page_url'),
            ({'name': 'x', 'email': 'a@acme-corp.com', 'page_url': 'https://' + 'a' * 2050}, 'page_url'),
            ({'name': 'x', 'email': 'a@acme-corp.com', 'extra': 1}, 'extra'),
            ({'name': 'x', 'email': 'a@acme-corp.com', 'name_extra': 1}, 'name_extra'),
            ({'name': 'a\x00b', 'email': 'a@acme-corp.com'}, 'name'),
            ({'name': 'a\nb', 'email': 'a@acme-corp.com'}, 'name'),
            ({'name': 'a\ud800b', 'email': 'a@acme-corp.com'}, 'name'),
            ({'name': 'x', 'email': 'a@acme-corp.com', 'message': 'a\udfffb'}, 'message'),
            ({'name': 'x', 'email': 'a@acme-corp.com', 'company': 'a\x00b'}, 'company'),
            ({'name': 'x', 'email': 'a@acme-corp.com', 'message': 'a\x00b'}, 'message'),
            ({'name': 'x', 'email': 'a@acme-corp.com', 'message': 'a\x07b'}, 'message'),
            ({'name': 'x', 'email': 'a@acme-corp.com', 'page_url': 'https://a.test/\x00'}, 'page_url'),
            ({'name': 'x', 'phone': '+966501234567\x00'}, 'phone'),
            ({'name': 'x', 'email': 'a@acme-corp.com', 'human_check_token': 'a\x00b'}, 'human_check_token'),
            *(
                ({'name': f'a{char}b', 'email': 'a@acme-corp.com'}, 'name')
                for char in ('\u202a', '\u202e', '\u2066', '\u2069', '\u2028', '\u2029')
            ),
            ({'name': 'x', 'email': 'a@acme-corp.com', 'company': 'Acme\u202eLtd'}, 'company'),
            ({'name': 'x', 'email': 'a@acme-corp.com', 'page_url': 'https://a.test/\u2067'}, 'page_url'),
        )
        for body, field in cases:
            with self.subTest(field=field, body=body):
                response = self.call(value, body)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual((response.json()['code'], response.json()['field']), ('invalid', field))
        self.assertEqual(self.lead_count(), 0)
        self.assertEqual(self.bucket_total(self.server), 0)

    def test_an_unknown_field_name_is_echoed_only_up_to_64_characters(self):
        _key, value = self.make_key(self.server)
        response = self.call(value, {'name': 'x', 'email': 'a@acme-corp.com', 'z' * 5000: 1})
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()['field'], 'z' * 64)

    def test_a_message_keeps_its_line_breaks_and_tabs(self):
        _key, value = self.make_key(self.server)
        response = self.call(value, lead_body(message='line one\r\n\tline two\nline three'))
        self.assertEqual(response.status_code, 202, response.text)
        self.assertIn('line two', self.env['crm.lead'].browse(response.json()['lead_id']).description)

    def test_a_new_lead_keeps_the_page_url_in_its_description(self):
        _key, value = self.make_key(self.server)
        page = 'https://acme-corp.com/pricing?a=1&b=<2>'
        with_page = self.env['crm.lead'].browse(self.call(value, lead_body(page_url=page)).json()['lead_id'])
        # The text is escaped (and the address linked) by plaintext2html: no raw ``<2>`` reaches the markup.
        self.assertIn('Page: ', with_page.description)
        self.assertIn('https://acme-corp.com/pricing?a=1&amp;b=&lt;2&gt;', with_page.description)
        self.assertNotIn('<2>', with_page.description)
        with_both = self.env['crm.lead'].browse(self.call(
            value, lead_body(email='both@acme-corp.com', page_url=page, message='Hello there')).json()['lead_id'])
        self.assertIn('Hello there', with_both.description)
        self.assertIn('https://acme-corp.com/pricing', with_both.description)
        neither = self.env['crm.lead'].browse(self.call(value, lead_body(email='none@acme-corp.com')).json()['lead_id'])
        self.assertFalse(neither.description)
        # The person's own fields are not repeated in the free text of a new lead.
        full = self.env['crm.lead'].browse(self.call(value, lead_body(
            email='full@acme-corp.com', phone=PHONE, company='Acme Corp', message='Only this', page_url=page)).json()['lead_id'])
        for personal in ('Visitor One', 'full@acme-corp.com', PHONE_E164, 'Acme Corp', 'Email:', 'Phone:', 'Name:', 'Company:'):
            self.assertNotIn(personal, full.description)
        self.assertIn('Only this', full.description)
        # A repeat leaves the description it found; the submission goes into a note.
        self.call(value, lead_body(page_url='https://acme-corp.com/other', message='Again'))
        self.assertNotIn('Again', with_page.description or '')

    def test_a_phone_only_submission_is_stored_with_its_e164_phone(self):
        _key, value = self.make_key(self.server)
        lead = self.env['crm.lead'].browse(self.call(value, {'name': 'Phone only', 'phone': PHONE}).json()['lead_id'])
        self.assertEqual((lead.phone_sanitized, lead.email_from), (PHONE_E164, False))

    def test_a_free_mail_address_is_refused_only_when_the_intake_wants_a_business_email(self):
        _key, value = self.make_key(self.server)
        free = lead_body(email='someone@gmail.com')
        self.assertEqual(self.call(value, free).status_code, 202)
        self.server.business_email_only = True
        for email in ('someone@GMAIL.com', 'someone@mail.gmail.com', 'someone@outlook.sa'):
            with self.subTest(email=email):
                response = self.call(value, lead_body(email=email))
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual((response.json()['code'], response.json()['field']), ('invalid', 'email'))
        self.assertEqual(self.call(value, {'name': 'x', 'phone': PHONE}).status_code, 422)
        self.assertEqual(self.call(value, lead_body(email='someone@acme-corp.com.sa')).status_code, 202)
        self.assertEqual(self.lead_count(), 2)

    def test_free_mail_matching_is_on_the_registrable_domain(self):
        self.assertEqual(free_mail.company_domain('a@mail.Acme.co.uk'), 'acme.co.uk')
        self.assertEqual(free_mail.company_domain('a@acme.com.sa'), 'acme.com.sa')
        self.assertIsNone(free_mail.company_domain('a@com.sa'))
        self.assertIsNone(free_mail.company_domain('a@team.github.io'))
        for address in ('a@gmail.com', 'a@Yahoo.com.br', 'a@x.hotmail.co.uk', 'a@icloud.com', 'a@yandex.ru'):
            self.assertFalse(free_mail.is_business_email(address), address)
        for address in ('a@acme.com', 'a@fake-gmail.com', 'a@gmail.com.acme.com', 'a@acme.com.sa'):
            self.assertTrue(free_mail.is_business_email(address), address)
        self.assertTrue({'gmail.com', 'outlook.sa', 'proton.me', 'zohomail.sa'} <= free_mail.FREE_MAIL_DOMAINS)
        self.assertEqual(len(free_mail.FREE_MAIL_DOMAINS), 76)

    # --- dedup ---

    def test_a_repeat_submission_updates_the_open_lead_and_a_different_email_makes_a_second_one(self):
        _key, value = self.make_key(self.server)
        first_id = self.call(value, lead_body(name='First Name')).json()['lead_id']
        again = self.call(value, lead_body(
            name='Second Name', phone=PHONE, company='Acme Corp', message='Please call me'))
        self.assertEqual(again.json(), {'status': 'received', 'lead_id': first_id})
        lead = self.env['crm.lead'].browse(first_id)
        self.assertEqual(self.lead_count(), 1)
        # The empty fields were filled, the ones that were set kept.
        self.assertEqual((lead.name, lead.contact_name), ('First Name', 'First Name'))
        self.assertEqual((lead.phone_sanitized, lead.partner_name), (PHONE_E164, 'Acme Corp'))
        self.assertIn('Please call me', lead.description)
        messages = lead.message_ids.filtered(lambda message: 'Please call me' in (message.body or ''))
        self.assertEqual(len(messages), 1)
        different = self.call(value, lead_body(email='other@acme-corp.com'))
        self.assertNotEqual(different.json()['lead_id'], first_id)
        self.assertEqual(self.lead_count(), 2)

    def test_dedup_matches_by_the_configured_fields(self):
        _key, value = self.make_key(self.server)
        first = self.call(value, lead_body(phone=PHONE)).json()['lead_id']
        cases = (
            ('email', {'email': 'visitor@acme-corp.com', 'phone': '+966555555555'}, True),
            ('phone', {'email': 'new2@acme-corp.com', 'phone': PHONE}, True),
            ('phone', {'email': 'visitor@acme-corp.com', 'phone': '+966555555556'}, False),
            ('email_or_phone', {'email': 'new3@acme-corp.com', 'phone': PHONE}, True),
            ('email_or_phone', {'email': 'visitor@ACME-corp.com', 'phone': '+966555555557'}, True),
        )
        for dedup, body, matches in cases:
            with self.subTest(dedup=dedup, body=body):
                self.server.dedup = dedup
                lead_id = self.call(value, lead_body(**body)).json()['lead_id']
                self.assertEqual(lead_id == first, matches)

    def test_a_lead_that_is_won_lost_or_archived_is_not_a_match(self):
        _key, value = self.make_key(self.server)
        first = self.env['crm.lead'].browse(self.call(value).json()['lead_id'])
        first.action_set_won()
        self.assertNotEqual(self.call(value).json()['lead_id'], first.id)
        second = self.env['crm.lead'].search([('id', '!=', first.id), ('email_from', '=', 'visitor@acme-corp.com')])
        second.active = False
        self.assertNotIn(self.call(value).json()['lead_id'], (first.id, second.id))

    def test_a_match_never_overwrites_a_field_that_is_set(self):
        existing = self.make_lead(
            self.agent, contact_name='Set Name', email_from='visitor@acme-corp.com', phone=PHONE_E164,
            partner_name='Set Company',
        )
        _key, value = self.make_key(self.server)
        lead_id = self.call(value, lead_body(
            name='Other Name', phone='+966555555555', company='Other Company', message='New message')).json()['lead_id']
        self.assertEqual(lead_id, existing.id)
        self.assertEqual(
            (existing.contact_name, existing.phone_sanitized, existing.partner_name),
            ('Set Name', PHONE_E164, 'Set Company'),
        )

    def test_an_intake_matching_on_email_alone_joins_the_lead_that_holds_the_phone(self):
        self.server.dedup = 'email'
        existing = self.make_lead(self.agent, contact_name='Holder', phone=PHONE_E164)
        _key, value = self.make_key(self.server)
        body = self.call(value, lead_body(email='fresh@acme-corp.com', phone=PHONE)).json()
        self.assertEqual(body['lead_id'], existing.id)
        self.assertEqual(self.lead_count(), 1)

    def test_a_phone_holder_this_snapshot_cannot_read_replays_the_request(self):
        """A unique violation on the phone whose holder is not visible yet must not merge into an empty recordset."""
        Lead = type(self.env['crm.lead'])
        violation = UniqueViolation()
        submission = {
            'name': 'Visitor', 'email': '', 'phone': PHONE_E164, 'company': '', 'message': '', 'page_url': '',
        }
        with patch.object(Lead, 'create', side_effect=violation), patch.object(
            Lead, '_liwan_is_duplicate_phone', return_value=True,
        ), patch.object(type(self.server), '_liwan_merge') as merge:
            with self.assertRaises(ConcurrencyError):
                self.server._liwan_submit(submission)
        merge.assert_not_called()

    def notes_with(self, lead, text):
        return lead.message_ids.filtered(lambda message: text in (message.body or '') and message.message_type == 'notification')

    def test_a_repeat_of_the_same_submission_text_adds_no_second_note(self):
        _key, value = self.make_key(self.server)
        lead = self.env['crm.lead'].browse(self.call(value, lead_body(message='First text')).json()['lead_id'])
        # The text the lead was made from is its last intake text: repeating it adds nothing.
        self.call(value, lead_body(message='First text'))
        self.assertFalse(self.notes_with(lead, 'First text'))
        for _repeat in range(3):
            self.call(value, lead_body(message='Second text'))
        self.assertEqual(len(self.notes_with(lead, 'Second text')), 1)
        # A different text is a note, and the first text once more is no longer the last one.
        self.call(value, lead_body(message='First text'))
        self.assertEqual(len(self.notes_with(lead, 'First text')), 1)
        self.assertEqual(self.lead_count(), 1)

    def test_the_merge_still_fills_only_the_empty_fields_when_it_skips_the_note(self):
        _key, value = self.make_key(self.server)
        lead = self.env['crm.lead'].browse(self.call(value, lead_body(message='Same')).json()['lead_id'])
        self.call(value, lead_body(message='Same', company='Late Company'))
        self.assertEqual(lead.partner_name, 'Late Company')

    def submission(self, email='visitor@acme-corp.com'):
        return {'name': 'Visitor', 'email': email, 'phone': '', 'company': '', 'message': '', 'page_url': ''}

    def test_a_submission_whose_email_is_held_by_another_request_waits_for_it(self):
        holder = db_connect(self.registry.db_name).cursor()
        holder.execute(
            "SELECT pg_advisory_xact_lock(hashtext('liwan.crm.lead.intake.email'), hashtext(%s))",
            [f'{self.company.id}:visitor@acme-corp.com'],
        )
        # Another email is not held up by it.
        self.server._liwan_submit(self.submission('other@acme-corp.com'))
        # The holder stored nothing: once it lets go the request goes on and stores its own lead, no replay. The timer starts
        # right before the submit, so the wait is the submit's own and no wall-clock bound is asserted on the other email.
        released = threading.Timer(0.5, lambda: (holder.rollback(), holder.close()))
        self.addCleanup(released.join)
        started = time.monotonic()
        released.start()
        self.server._liwan_submit(self.submission())
        self.assertGreaterEqual(time.monotonic() - started, 0.4)
        self.assertEqual(self.lead_count(), 2)

    def commit_lead_on_another_connection(self, email):
        """A lead another request committed after this test's snapshot opened; removed again when the test ends."""
        with db_connect(self.registry.db_name).cursor() as cr:
            lead = api.Environment(cr, SUPERUSER_ID, {})['crm.lead'].with_context(
                mail_create_nolog=True, tracking_disable=True,
            ).create({
                'name': 'Committed elsewhere', 'type': 'opportunity', 'company_id': self.company.id, 'email_from': email,
            })
            lead_id = lead.id

        def remove():
            with db_connect(self.registry.db_name).cursor() as cr:
                api.Environment(cr, SUPERUSER_ID, {})['crm.lead'].with_context(active_test=False).browse(lead_id).unlink()

        self.addCleanup(remove)
        return lead_id

    def test_a_free_lock_does_not_hide_a_lead_this_snapshot_cannot_see(self):
        """REPEATABLE READ: the holder committed before the lock was free, but after this request's snapshot opened."""
        lead_id = self.commit_lead_on_another_connection('visitor@acme-corp.com')
        self.assertFalse(self.env['crm.lead'].search([('id', '=', lead_id)]), 'the test snapshot must predate the lead')

        # A test hands out a cursor on the test transaction; production hands out one of its own, as this does.
        def separate_cursor(readonly=False):
            return db_connect(self.registry.db_name).cursor()

        with patch.object(self.registry, 'cursor', separate_cursor), self.assertRaises(ConcurrencyError):
            self.server._liwan_submit(self.submission())
        self.assertEqual(self.lead_count(), 0)

    def test_a_lead_both_snapshots_see_is_merged_into_without_a_replay(self):
        existing = self.make_lead(self.agent, contact_name='Seen', email_from='visitor@acme-corp.com')
        self.assertEqual(self.server._liwan_submit(self.submission()), existing.id)
        self.assertEqual(self.lead_count(), 1)

    def test_a_phone_only_intake_takes_no_email_lock(self):
        self.server.dedup = 'phone'
        with patch.object(type(self.server), '_liwan_serialize_email') as lock:
            self.server._liwan_submit({**self.submission(), 'phone': PHONE_E164})
        lock.assert_not_called()

    def test_the_answer_does_not_tell_a_new_lead_from_a_matched_one(self):
        _key, value = self.make_key(self.server)
        new = self.call(value)
        matched = self.call(value)
        self.assertEqual((new.status_code, matched.status_code), (202, 202))
        self.assertEqual(set(new.json()), set(matched.json()))
        _pk, publishable = self.make_key(self.form)
        first, repeat = self.post_form(publishable, lead_body(email='p@acme-corp.com')), self.post_form(
            publishable, lead_body(email='p@acme-corp.com'))
        self.assertEqual((first.status_code, first.json()), (repeat.status_code, repeat.json()))

    # --- visitor input is data ---

    def test_markup_and_formulas_are_stored_as_plain_data(self):
        _key, value = self.make_key(self.server)
        evil = '=HYPERLINK("http://evil.example","click")'
        lead_id = self.call(value, lead_body(
            name=evil, company='<img src=x onerror=alert(1)>', message='<script>alert(1)</script>')).json()['lead_id']
        lead = self.env['crm.lead'].browse(lead_id)
        self.assertEqual(lead.name, evil)
        self.assertEqual(lead.partner_name, '<img src=x onerror=alert(1)>')
        self.assertNotIn('<script>', lead.description)
        self.assertIn('&lt;script&gt;', lead.description)
        self.call(value, lead_body(message='<b>again</b>'))
        bodies = ' '.join(lead.message_ids.mapped('body'))
        self.assertNotIn('<b>again</b>', bodies)
        self.assertIn('&lt;b&gt;again&lt;/b&gt;', bodies)

    def test_the_export_does_not_run_a_submitted_formula(self):
        _key, value = self.make_key(self.server)
        for index, name in enumerate(('=cmd|"/c calc"!A1', '+SUM(A1)', '-2+3', '@SUM(1)')):
            self.call(value, lead_body(name=name, email=f'f{index}@acme-corp.com'))
        response = self.as_manager().api('GET', '/api/v1/crm/export')
        self.assertEqual(response.status_code, 200, response.text)
        rows = list(csv.reader(io.StringIO(response.content.decode('utf-8-sig'))))[1:]
        self.assertEqual(len(rows), 4)
        for row in rows:
            self.assertFalse(row[0].lstrip(' \n').startswith(('=', '+', '-', '@', '\t', '\r')), row[0])

    # --- limits and the human check ---

    def test_the_key_limit_answers_429_with_retry_after(self):
        self.wait_for_a_fresh_minute()
        _key, value = self.make_key(self.server, rate_limit_per_minute=1)
        self.assertEqual(self.call(value).status_code, 202)
        response = self.call(value, lead_body(email='two@acme-corp.com'))
        self.assertEqual((response.status_code, response.json()['code']), (429, 'rate_limited'))
        self.assertTrue(int(response.headers['Retry-After']) >= 1)
        self.assertEqual(self.lead_count(), 1)

    def test_the_intake_limit_applies_to_every_kind_of_key(self):
        self.wait_for_a_fresh_minute()
        self.server.rate_limit_per_minute = 2
        _key, value = self.make_key(self.server)
        _second, other_value = self.make_key(self.server)
        self.assertEqual(self.call(value, lead_body(email='1@acme-corp.com')).status_code, 202)
        self.assertEqual(self.call(other_value, lead_body(email='2@acme-corp.com')).status_code, 202)
        response = self.call(value, lead_body(email='3@acme-corp.com'))
        self.assertEqual((response.status_code, response.json()['code']), (429, 'rate_limited'))
        self.assertTrue(int(response.headers['Retry-After']) >= 1)
        self.assertEqual(self.lead_count(), 2)
        self.wait_for_a_fresh_minute()
        self.form.rate_limit_per_minute = 1
        _pk, publishable = self.make_key(self.form)
        self.assertEqual(self.post_form(publishable, lead_body(email='p1@acme-corp.com')).status_code, 202)
        refused = self.post_form(publishable, lead_body(email='p2@acme-corp.com'))
        self.assertEqual((refused.status_code, refused.json()['code']), (429, 'rate_limited'))

    def test_the_per_client_limit_applies_to_a_publishable_key_before_the_human_check(self):
        self.wait_for_a_fresh_minute()
        self.form.per_client_limit_per_minute = 2
        _key, value = self.make_key(self.form)
        for index in range(2):
            self.assertEqual(self.post_form(value, lead_body(email=f'c{index}@acme-corp.com')).status_code, 202)
        with patch(VERIFY, return_value=PASSED) as verify:
            response = self.call(value, lead_body(email='c9@acme-corp.com'), origin=ORIGIN)
        self.assertEqual((response.status_code, response.json()['code']), (429, 'rate_limited'))
        self.assertTrue(int(response.headers['Retry-After']) >= 1)
        verify.assert_not_called()
        self.assertEqual(self.lead_count(), 2)

    def overflow(self):
        """Every client of the key counts as an overflow client, as when 50 other clients already filled the minute."""
        return patch.object(integration_key_usage, 'KEY_CLIENT_ROWS_MAX', 0)

    def test_an_overflow_client_still_passes_the_human_check_while_the_shared_budget_lasts(self):
        self.wait_for_a_fresh_minute()
        self.form.rate_limit_per_minute = 2
        _key, value = self.make_key(self.form)
        with self.overflow():
            for index in range(2):
                response = self.post_form(value, lead_body(email=f'o{index}@acme-corp.com'))
                self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual((self.lead_count(), self.bucket_total(self.form, OVERFLOW)), (2, 2))

    def test_an_overflow_client_is_refused_before_the_human_check_when_the_shared_budget_is_spent(self):
        self.wait_for_a_fresh_minute()
        self.form.rate_limit_per_minute = 1
        _key, value = self.make_key(self.form)
        with self.overflow():
            self.assertEqual(self.post_form(value, lead_body(email='first@acme-corp.com')).status_code, 202)
            with patch(VERIFY, return_value=PASSED) as verify:
                response = self.call(value, lead_body(email='second@acme-corp.com', human_check_token='token'), origin=ORIGIN)
        self.assertEqual((response.status_code, response.json()['code']), (429, 'rate_limited'))
        self.assertTrue(int(response.headers['Retry-After']) >= 1)
        verify.assert_not_called()
        self.assertEqual(self.lead_count(), 1)

    def test_the_overflow_budget_is_apart_from_the_intake_limit_and_the_per_client_limit(self):
        self.wait_for_a_fresh_minute()
        self.form.write({'rate_limit_per_minute': 3, 'per_client_limit_per_minute': 1})
        _key, value = self.make_key(self.form)
        with self.overflow():
            self.assertEqual(self.post_form(value, lead_body(email='o1@acme-corp.com')).status_code, 202)
        # The overflow request passed the human check, so it also spent the intake's own counter, once.
        self.assertEqual((self.bucket_total(self.form, OVERFLOW), self.bucket_total(self.form, INTAKE)), (1, 1))
        # Clients the key still tells apart keep their own limit, and spend no overflow budget.
        self.assertEqual(self.post_form(value, lead_body(email='n1@acme-corp.com')).status_code, 202)
        with patch(VERIFY, return_value=PASSED) as verify:
            refused = self.call(value, lead_body(email='n2@acme-corp.com', human_check_token='token'), origin=ORIGIN)
        self.assertEqual(refused.status_code, 429)
        verify.assert_not_called()
        self.assertEqual((self.bucket_total(self.form, OVERFLOW), self.bucket_total(self.form, INTAKE)), (1, 2))

    def replay_once(self):
        """Make the submission of the first attempt fail the way Odoo replays: after the checks and counters ran."""
        Intake = type(self.env['crm.lead.intake'])
        original = Intake._liwan_submit
        failures = [True]

        def submit(intake, submission):
            if failures:
                failures.pop()
                msg = 'forced replay'
                raise ConcurrencyError(msg)
            return original(intake, submission)

        return patch.object(Intake, '_liwan_submit', autospec=True, side_effect=submit)

    def counting_intake_charge(self):
        Bucket = type(self.env['liwan.crm.lead.intake.bucket'])
        return patch.object(Bucket, '_liwan_charge', autospec=True, side_effect=Bucket._liwan_charge)

    def test_a_replayed_request_asks_cloudflare_and_charges_the_intake_once(self):
        self.wait_for_a_fresh_minute()
        _key, value = self.make_key(self.form)
        Key = type(self.env['liwan.integration.key'])
        with self.replay_once() as submit, patch(VERIFY, return_value=PASSED) as verify, patch.object(
            Key, '_liwan_charge_request', autospec=True, side_effect=Key._liwan_charge_request,
        ) as key_charge, self.counting_intake_charge() as intake_charge:
            response = self.call(value, lead_body(human_check_token='token'), origin=ORIGIN)
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(submit.call_count, 2, 'the request was replayed once')
        verify.assert_called_once()
        key_charge.assert_called_once()
        # The counter commits on a cursor of its own in production; a test cursor is rolled back with the replay, so the
        # calls are counted instead of the rows.
        intake_charge.assert_called_once()
        self.assertEqual(self.lead_count(), 1)

    def test_a_replayed_secret_key_request_charges_the_intake_once(self):
        self.wait_for_a_fresh_minute()
        _key, value = self.make_key(self.server)
        with self.replay_once() as submit, self.counting_intake_charge() as intake_charge:
            self.assertEqual(self.call(value).status_code, 202)
        self.assertEqual(submit.call_count, 2)
        intake_charge.assert_called_once()
        self.assertEqual(self.lead_count(), 1)

    def test_a_replayed_request_keeps_a_failed_human_check_failed(self):
        _key, value = self.make_key(self.form)
        refused = {'success': False, 'hostname': 'forms.example.com', 'error_codes': ('invalid-input-response',)}
        with patch(VERIFY, return_value=refused) as verify:
            response = self.call(value, lead_body(human_check_token='token'), origin=ORIGIN)
        self.assertEqual(response.status_code, 422)
        verify.assert_called_once()

    def test_a_failed_human_check_reaches_no_counter_no_lead_and_no_dedup(self):
        existing = self.make_lead(self.agent, contact_name='Existing', email_from='visitor@acme-corp.com')
        _key, value = self.make_key(self.form)
        failures = (
            ({'success': False, 'hostname': 'forms.example.com', 'error_codes': ('invalid-input-response',)}, 'token'),
            ({'success': True, 'hostname': 'evil.example.com', 'error_codes': ()}, 'token'),
            (PASSED, None),
        )
        for verify, token in failures:
            with self.subTest(verify=verify, token=token), patch(CHARGE_KEY) as charge, \
                    patch(VERIFY, return_value=verify):
                body = lead_body(message='SHOULD NOT LAND', **({'human_check_token': token} if token else {}))
                response = self.call(value, body, origin=ORIGIN)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual((response.json()['code'], response.json()['field']), ('invalid', 'human_check'))
                charge.assert_not_called()
        # With a token that passes, the same body lands.
        self.assertEqual(self.lead_count(), 1)
        self.assertEqual(self.bucket_total(self.form), 0)
        self.assertFalse(existing.message_ids.filtered(lambda message: 'SHOULD NOT LAND' in (message.body or '')))

    def test_the_turnstile_hostname_must_equal_an_allowed_origin_host(self):
        self.form.per_client_limit_per_minute = 60
        _key, value = self.make_key(self.form, allowed_origins=['https://example.com'])
        body = lead_body(human_check_token='token')
        outcomes = (
            ('example.com', 202),
            ('other.test', 422),
            ('www.example.com', 422),
            ('sub.example.com', 422),
            ('evilexample.com', 422),
            ('example.com.evil.test', 422),
            ('', 422),
        )
        for hostname, status in outcomes:
            with self.subTest(hostname=hostname), patch(
                VERIFY, return_value={'success': True, 'hostname': hostname, 'error_codes': ()},
            ):
                self.assertEqual(self.call(value, body, origin='https://example.com').status_code, status)
        self.assertEqual(self.lead_count(), 1)

    def test_the_human_check_fails_closed(self):
        _key, value = self.make_key(self.form)
        body = lead_body(human_check_token='token')
        with patch(VERIFY, side_effect=turnstile.ProviderError('down', retryable=True)):
            self.assertEqual(self.call(value, body, origin=ORIGIN).status_code, 422)
        for error in (KeyError('hostname'), RuntimeError('unexpected')):
            with patch(VERIFY, side_effect=error), self.assertLogs('odoo.addons.liwan_crm.controllers.lead_intake', 'WARNING'):
                self.assertEqual(self.call(value, body, origin=ORIGIN).status_code, 422)
        self.connection.state = 'disabled'
        with patch(VERIFY, return_value=PASSED) as verify:
            self.assertEqual(self.call(value, body, origin=ORIGIN).status_code, 422)
        verify.assert_not_called()
        self.assertEqual(self.lead_count(), 0)

    def test_the_human_check_passes_the_secret_the_token_and_the_client_address(self):
        _key, value = self.make_key(self.form)
        with patch(VERIFY, return_value=PASSED) as verify:
            response = self.call(value, lead_body(human_check_token='the-token'), origin=ORIGIN)
        self.assertEqual(response.status_code, 202, response.text)
        verify.assert_called_once_with(SECRET_KEY, 'the-token', '127.0.0.1')

    def test_on_the_shared_stack_the_human_check_gets_the_address_the_guard_relays(self):
        _key, value = self.make_key(self.form)
        with patch.dict(os.environ, {'LIWAN_TENANCY_MODE': 'shared'}), patch(VERIFY, return_value=PASSED) as verify:
            response = self.call(value, lead_body(human_check_token='the-token'), origin=ORIGIN,
                                 headers={'X-Liwan-Client-Ip': '203.0.113.9'})
        self.assertEqual(response.status_code, 202, response.text)
        verify.assert_called_once_with(SECRET_KEY, 'the-token', '203.0.113.9')

    def test_a_check_that_passes_charges_the_key_and_the_intake(self):
        _key, value = self.make_key(self.form)
        with patch(CHARGE_KEY, wraps=charge_publishable_key) as charge:
            self.assertEqual(self.post_form(value).status_code, 202)
        charge.assert_called_once()
        self.assertEqual(self.bucket_total(self.form), 1)

    def test_the_bucket_purge_deletes_what_is_older_than_a_day(self):
        Bucket = self.env['liwan.crm.lead.intake.bucket']
        minute = fields.Datetime.now().replace(second=0, microsecond=0)
        Bucket.create({'intake_id': self.server.id, 'minute': minute - timedelta(days=2), 'request_count': 1})
        fresh = Bucket.create({'intake_id': self.server.id, 'minute': minute, 'request_count': 1})
        Bucket._liwan_purge_old()
        self.assertEqual(Bucket.search([('intake_id', '=', self.server.id)]), fresh)

    # --- the machine identity ---

    def machine_leads(self):
        return self.env['crm.lead'].with_user(self.machine).with_company(self.company).with_context(
            allowed_company_ids=[self.company.id], mail_create_nolog=True, tracking_disable=True)

    def test_the_machine_identity_works_only_on_the_open_leads_of_its_company_and_cannot_delete(self):
        Lead = self.machine_leads()
        lead = Lead.create({
            'name': 'By machine', 'type': 'opportunity', 'company_id': self.company.id,
            'stage_id': self.env.ref('liwan_crm.stage_new').id, 'team_id': False, 'user_id': False,
        })
        mine = Lead.browse(self.make_lead(self.agent, name='Open').id)
        foreign = Lead.browse(self.make_lead(company=self.other_company, contact_name='Foreign').id)
        won = self.make_lead(self.agent2, contact_name='Won')
        won.action_set_won()
        won = Lead.browse(won.id)
        self.assertEqual(lead.read(['name'])[0]['name'], 'By machine')
        self.assertEqual(mine.read(['name'])[0]['name'], 'Open')
        mine.write({'description': 'merged'})
        self.assertEqual(Lead.search([('id', 'in', (lead.id, mine.id, foreign.id, won.id))]), lead | mine)
        for label, operation in {
            'read another company\'s lead': lambda: foreign.read(['name']),
            'write another company\'s lead': lambda: foreign.write({'description': 'x'}),
            'read a won lead': lambda: won.read(['name']),
            'write a won lead': lambda: won.write({'description': 'x'}),
            'unlink its own lead': lead.unlink,
            'unlink an open lead': mine.unlink,
        }.items():
            with self.subTest(label), self.assertRaises(AccessError):
                operation()
                self.env.flush_all()

    def posted_message(self):
        return self.make_lead(self.agent, name='Posted on').message_post(body='note', message_type='notification')

    def test_the_machine_identity_touches_nothing_outside_its_scope(self):
        as_machine = self.machine
        operations = {
            'read a customer': lambda: self.env['res.partner'].create({'name': 'A customer'}).with_user(as_machine).read(['name']),
            'read an internal user': lambda: self.agent.with_user(as_machine).read(['name']),
            'read the partner of an internal user': lambda: self.agent.partner_id.with_user(as_machine).read(['name']),
            'write a user': lambda: self.agent.with_user(as_machine).write({'name': 'renamed'}),
            'read the distribution rotation': lambda: self.env['liwan.crm.rotation'].with_user(as_machine).search([]),
            'create a notification': lambda: self.env['mail.notification'].with_user(as_machine).create({
                'mail_message_id': self.posted_message().id, 'res_partner_id': self.agent.partner_id.id}),
            'create a cron trigger': lambda: self.env['ir.cron.trigger'].with_user(as_machine).create({
                'cron_id': self.env.ref('liwan_crm.ir_cron_lead_distribution').id, 'call_at': fields.Datetime.now()}),
            'write its own partner': lambda: as_machine.partner_id.with_user(as_machine).write({'name': 'renamed'}),
            'delete a message': lambda: self.posted_message().with_user(as_machine).unlink(),
            'write CRM settings': lambda: self.env['liwan.crm.settings'].with_user(as_machine).search([]).write({'visibility': 'all'}),
            'write a stage': lambda: self.env['crm.stage'].with_user(as_machine).search([], limit=1).write({'name': 'x'}),
            'read another provider\'s connection': lambda: self.other_provider_connection().with_user(as_machine).read(['label']),
            'write the Turnstile connection': lambda: self.connection.with_user(as_machine).write({'label': 'x'}),
            'unlink the Turnstile connection': self.connection.with_user(as_machine).unlink,
            'create a secret': lambda: self.env['liwan.integration.secret'].with_user(as_machine).create({
                'connection_id': self.connection.id, 'name': 'x', 'value_enc': 'x'}),
            'read the secrets of another provider': lambda: self.other_provider_connection().with_user(as_machine).secret_ids.read(['name']),
            'write an intake': lambda: self.server.with_user(as_machine).write({'name': 'renamed'}),
            'create an intake': lambda: self.env['crm.lead.intake'].with_user(as_machine).create({
                'name': 'x', 'mode': 'server', 'source_id': self.source.id}),
        }
        for label, operation in operations.items():
            with self.subTest(label), self.assertRaises(AccessError):
                operation()
                self.env.flush_all()
        self.assertEqual(self.env['crm.lead.intake'].with_user(self.machine).search([('id', '=', self.server.id)]), self.server)

    def test_the_machine_identity_reads_the_turnstile_connection_of_its_company_only(self):
        self.other_provider_connection()
        foreign = self.connect_turnstile(self.other_company)
        Connection = self.env['liwan.integration.connection'].with_user(self.machine).with_company(self.company)
        Connection = Connection.with_context(allowed_company_ids=[self.company.id])
        self.assertEqual(Connection.search([]), self.connection)
        self.assertNotIn(foreign, Connection.search([]))
        self.assertEqual(Connection._liwan_for_use('crm.turnstile'), self.connection)
        self.connection.state = 'error'
        self.assertFalse(Connection.search([]))
        self.connection.state = 'connected'
        secrets = self.env['liwan.integration.secret'].with_user(self.machine).with_context(
            allowed_company_ids=[self.company.id]).search([])
        self.assertEqual(secrets.connection_id, self.connection)

    def test_a_key_of_another_company_finds_no_lead_to_match(self):
        foreign_intake = self.make_intake(self.other_company, name='Foreign')
        self.make_lead(self.agent, contact_name='Mine', email_from='shared@acme-corp.com', phone=PHONE_E164)
        intake = foreign_intake.with_user(self.machine).with_company(self.other_company).with_context(
            allowed_company_ids=[self.other_company.id])
        self.assertFalse(intake._liwan_find_open('shared@acme-corp.com', PHONE_E164))
        own = self.server.with_user(self.machine).with_context(allowed_company_ids=[self.company.id])
        self.assertTrue(own._liwan_find_open('shared@acme-corp.com', ''))

    def test_the_machine_identity_is_bound_to_the_key_company(self):
        foreign = self.make_intake(self.other_company, name='Foreign')
        found = self.env['crm.lead.intake'].with_user(self.machine).with_context(
            allowed_company_ids=[self.company.id]).search([('id', 'in', (self.server.id, foreign.id))])
        self.assertEqual(found, self.server)

    # --- settings routes ---

    def test_the_settings_routes_need_the_feature_and_the_capability(self):
        for method, path, body in (
            ('GET', INTAKES, None), ('GET', f'{INTAKES}/{self.server.id}', None),
            ('POST', INTAKES, self.intake_body()), ('PATCH', f'{INTAKES}/{self.server.id}', {'revision': 1, 'name': 'x'}),
        ):
            with self.subTest(method=method, path=path):
                self.assertEqual(self.as_agent().api(method, path, json=body).status_code, 403)
                self.assertEqual(self.as_user(self.outsider).api(method, path, json=body).status_code, 403)
        reader = self.custom_user('crm_intake_reader', ['crm.settings.read'])
        self.assertEqual(self.as_user(reader).api('GET', INTAKES).status_code, 200)
        self.assertEqual(self.as_user(reader).api('POST', INTAKES, json=self.intake_body()).status_code, 403)
        self.assertEqual(
            self.as_user(reader).api('PATCH', f'{INTAKES}/{self.server.id}', json={'revision': 1, 'name': 'x'}).status_code, 403)
        set_probe_feature(self, key='crm.enabled', enabled=False)
        response = self.as_manager().api('GET', INTAKES)
        self.assertEqual((response.status_code, response.json()['code']), (403, 'feature_not_included'))
        self.assertEqual(self.as_manager().api('POST', INTAKES, json=self.intake_body()).status_code, 403)
        self.assertFalse(self.env['crm.lead.intake'].search([('name', '=', 'Landing page')]))

    def test_there_is_no_delete_route(self):
        self.assertEqual(self.as_manager().api('DELETE', f'{INTAKES}/{self.server.id}').status_code, 405)

    def test_list_read_and_the_serialized_shape(self):
        team = self.env['crm.team'].create({'name': 'Team', 'company_id': self.company.id})
        tag = self.env['crm.tag'].create({'name': 'Tag'})
        self.server.write({'team_id': team.id, 'user_id': self.agent.id, 'tag_ids': [Command.set(tag.ids)]})
        listed = self.as_manager().api('GET', INTAKES).json()
        self.assertEqual(listed['total'], 2)
        item = next(row for row in listed['items'] if row['id'] == self.server.id)
        self.assertEqual(item, {
            'id': self.server.id, 'name': 'Server intake', 'active': True, 'mode': 'server',
            'source_id': self.source.id, 'source_name': self.source.name, 'source_code': 'website',
            'team_id': team.id, 'team_name': 'Team', 'user_id': self.agent.id, 'user_name': self.agent.name,
            'tag_ids': [tag.id], 'tags': [{'id': tag.id, 'name': 'Tag'}], 'dedup': 'email_or_phone',
            'business_email_only': False, 'allow_sales_requests': False, 'human_check': 'off', 'human_check_available': True,
            'turnstile_site_key': SITE_KEY, 'rate_limit_per_minute': 60, 'per_client_limit_per_minute': 5, 'revision': 1,
        })
        self.assertEqual(self.as_manager().api('GET', f'{INTAKES}/{self.server.id}').json(), item)
        self.server.active = False
        self.assertEqual(self.as_manager().api('GET', INTAKES).json()['total'], 1)
        self.assertEqual(self.as_manager().api('GET', f'{INTAKES}?active=all').json()['total'], 2)
        self.assertEqual(self.as_manager().api('GET', f'{INTAKES}?active=false').json()['total'], 1)

    def test_an_intake_of_another_company_is_not_found(self):
        foreign = self.make_intake(self.other_company, name='Foreign')
        self.assertEqual(self.as_manager().api('GET', f'{INTAKES}/{foreign.id}').status_code, 404)
        self.assertEqual(
            self.as_manager().api('PATCH', f'{INTAKES}/{foreign.id}', json={'revision': 1, 'name': 'x'}).status_code, 404)
        ids = [row['id'] for row in self.as_manager().api('GET', f'{INTAKES}?active=all').json()['items']]
        self.assertNotIn(foreign.id, ids)

    def test_create_makes_an_intake_with_the_defaults(self):
        response = self.as_manager().api('POST', INTAKES, json={'name': 'Landing page', 'source_id': self.source.id})
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertEqual(
            (body['mode'], body['dedup'], body['human_check'], body['rate_limit_per_minute'],
             body['per_client_limit_per_minute'], body['revision'], body['active'], body['business_email_only']),
            ('server', 'email_or_phone', 'off', 60, 5, 1, True, False),
        )
        self.assertEqual(self.env['crm.lead.intake'].browse(body['id']).company_id, self.company)

    def test_create_validates_every_field(self):
        team = self.env['crm.team'].create({'name': 'Other team', 'company_id': self.other_company.id})
        archived = self.env['utm.source'].create({'name': 'Gone source', 'active': False})
        cases = (
            ({'name': 'x', 'mode': 'server'}, 'source_id'),
            ({'mode': 'server', 'source_id': self.source.id}, 'name'),
            ({'name': '', 'mode': 'server', 'source_id': self.source.id}, 'name'),
            ({'name': 'x' * 201, 'mode': 'server', 'source_id': self.source.id}, 'name'),
            ({'name': 'x', 'mode': 'other', 'source_id': self.source.id}, 'mode'),
            ({'name': 'x', 'mode': 'server', 'source_id': 0}, 'source_id'),
            ({'name': 'x', 'mode': 'server', 'source_id': 999999}, 'source_id'),
            ({'name': 'x', 'mode': 'server', 'source_id': archived.id}, 'source_id'),
            ({'name': 'x', 'mode': 'server', 'source_id': self.source.id, 'team_id': team.id}, 'team_id'),
            ({'name': 'x', 'mode': 'server', 'source_id': self.source.id, 'user_id': self.outsider.id}, 'user_id'),
            ({'name': 'x', 'mode': 'server', 'source_id': self.source.id, 'tag_ids': [999999]}, 'tag_ids'),
            ({'name': 'x', 'mode': 'server', 'source_id': self.source.id, 'tag_ids': 'a'}, 'tag_ids'),
            ({'name': 'x', 'mode': 'server', 'source_id': self.source.id, 'dedup': 'any'}, 'dedup'),
            ({'name': 'x', 'mode': 'server', 'source_id': self.source.id, 'rate_limit_per_minute': 0}, 'rate_limit_per_minute'),
            ({'name': 'x', 'mode': 'server', 'source_id': self.source.id, 'rate_limit_per_minute': 601}, 'rate_limit_per_minute'),
            ({'name': 'x', 'mode': 'server', 'source_id': self.source.id, 'per_client_limit_per_minute': 61}, 'per_client_limit_per_minute'),
            ({'name': 'x', 'mode': 'server', 'source_id': self.source.id, 'business_email_only': 1}, 'business_email_only'),
            ({'name': 'x', 'mode': 'server', 'source_id': self.source.id, 'revision': 1}, 'revision'),
            ({'name': 'x', 'mode': 'server', 'source_id': self.source.id, 'company_id': 1}, 'company_id'),
        )
        before = self.env['crm.lead.intake'].search_count([])
        for body, field in cases:
            with self.subTest(field=field, body=body):
                response = self.as_manager().api('POST', INTAKES, json=body)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual((response.json()['code'], response.json()['field']), ('invalid', field))
        self.assertEqual(self.env['crm.lead.intake'].search_count([]), before)

    def test_a_web_form_needs_the_turnstile_check_and_turnstile_needs_a_connection(self):
        web = self.intake_body(mode='web_form')
        for body in (web, {**web, 'human_check': 'off'}):
            response = self.as_manager().api('POST', INTAKES, json=body)
            self.assertEqual((response.status_code, response.json()['field']), (422, 'human_check'))
        self.assertEqual(self.as_manager().api('POST', INTAKES, json={**web, 'human_check': 'turnstile'}).status_code, 201)
        self.connection.unlink()
        for body in ({**web, 'human_check': 'turnstile'}, self.intake_body(human_check='turnstile')):
            response = self.as_manager().api('POST', INTAKES, json=body)
            self.assertEqual((response.status_code, response.json()['field']), (422, 'human_check'))
        self.assertEqual(self.as_manager().api('POST', INTAKES, json=self.intake_body()).status_code, 201)
        listed = self.as_manager().api('GET', INTAKES).json()['items']
        self.assertTrue(all(not row['human_check_available'] and row['turnstile_site_key'] is None for row in listed))

    def test_a_server_intake_refuses_the_human_check(self):
        response = self.as_manager().api('POST', INTAKES, json=self.intake_body(human_check='turnstile'))
        self.assertEqual((response.status_code, response.json()['field']), (422, 'human_check'))
        response = self.as_manager().api(
            'PATCH', f'{INTAKES}/{self.server.id}', json={'revision': 1, 'human_check': 'turnstile'})
        self.assertEqual((response.status_code, response.json()['field']), (422, 'human_check'))
        with self.assertRaises(Exception), self.cr.savepoint():
            self.server.human_check = 'turnstile'
            self.env.flush_all()
        self.assertEqual((self.server.human_check, self.server.revision), ('off', 1))

    def test_a_disabled_or_unprobed_connection_is_not_available(self):
        self.connection.state = 'error'
        response = self.as_manager().api('POST', INTAKES, json=self.intake_body(human_check='turnstile'))
        self.assertEqual((response.status_code, response.json()['field']), (422, 'human_check'))
        item = self.as_manager().api('GET', f'{INTAKES}/{self.server.id}').json()
        self.assertEqual((item['human_check_available'], item['turnstile_site_key']), (False, None))

    def test_patch_changes_fields_and_bumps_the_revision(self):
        url = f'{INTAKES}/{self.server.id}'
        response = self.as_manager().api('PATCH', url, json={
            'revision': 1, 'name': 'Renamed', 'business_email_only': True, 'dedup': 'phone', 'active': False,
            'rate_limit_per_minute': 10, 'per_client_limit_per_minute': 2, 'user_id': self.agent.id,
        })
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(
            (body['name'], body['business_email_only'], body['dedup'], body['active'], body['revision'], body['user_id']),
            ('Renamed', True, 'phone', False, 2, self.agent.id),
        )
        cleared = self.as_manager().api('PATCH', url, json={'revision': 2, 'user_id': None, 'tag_ids': []}).json()
        self.assertEqual((cleared['user_id'], cleared['tag_ids'], cleared['revision']), (None, [], 3))

    def test_a_stale_revision_is_a_conflict(self):
        url = f'{INTAKES}/{self.server.id}'
        self.assertEqual(self.as_manager().api('PATCH', url, json={'revision': 1, 'name': 'First'}).status_code, 200)
        response = self.as_manager().api('PATCH', url, json={'revision': 1, 'name': 'Second'})
        self.assertEqual((response.status_code, response.json()['code']), (409, 'conflict'))
        self.assertEqual(self.server.name, 'First')

    def test_patch_refuses_the_mode_and_unknown_or_empty_bodies(self):
        url = f'{INTAKES}/{self.server.id}'
        for body, field in (
            ({'revision': 1, 'mode': 'web_form'}, 'mode'),
            ({'revision': 1, 'mode': 'server'}, 'mode'),
            ({'revision': 1}, 'revision'),
            ({'name': 'x'}, 'revision'),
            ({'revision': 0, 'name': 'x'}, 'revision'),
            ({'revision': 1, 'name': ''}, 'name'),
        ):
            with self.subTest(body=body):
                response = self.as_manager().api('PATCH', url, json=body)
                self.assertEqual((response.status_code, response.json()['field']), (422, field))
        self.assertEqual((self.server.revision, self.server.mode), (1, 'server'))

    def test_patch_keeps_the_web_form_rule_and_renames_a_form_without_a_connection(self):
        form_url = f'{INTAKES}/{self.form.id}'
        response = self.as_manager().api('PATCH', form_url, json={'revision': 1, 'human_check': 'off'})
        self.assertEqual((response.status_code, response.json()['field']), (422, 'human_check'))
        self.connection.unlink()
        # Without a connection the form can still be renamed: the check is only asked for when it is turned on.
        self.assertEqual(self.as_manager().api('PATCH', form_url, json={'revision': 1, 'name': 'Renamed'}).status_code, 200)
        response = self.as_manager().api(
            'PATCH', f'{INTAKES}/{self.server.id}', json={'revision': 1, 'human_check': 'turnstile'})
        self.assertEqual((response.status_code, response.json()['field']), (422, 'human_check'))

    def test_the_model_refuses_a_mode_or_company_change_and_a_web_form_without_turnstile(self):
        with self.assertRaises(UserError):
            self.server.mode = 'web_form'
        with self.assertRaises(UserError):
            self.server.company_id = self.other_company
        with self.assertRaises(Exception), self.cr.savepoint():
            self.form.human_check = 'off'
            self.env.flush_all()
        with self.assertRaises(ValidationError):
            self.server.user_id = self.env['res.users'].create({
                'name': 'Foreign user', 'login': 'foreign_intake_user', 'company_id': self.other_company.id,
                'company_ids': [Command.set([self.other_company.id])],
            })

    # --- key scope, bindings and the Turnstile provider ---

    def test_the_scope_and_its_binding_options_are_registered(self):
        registry = self.env['liwan.integration.registry']
        scope = registry._liwan_key_scope_map()['crm.leads.create']
        self.assertEqual(
            (scope['owner'], scope['feature'], scope['browser_safe'], scope['binding_model'], scope['needs_customer']),
            ('liwan_crm', 'crm.enabled', True, 'crm.lead.intake', False),
        )
        options = registry._liwan_key_binding_options('crm.leads.create')
        self.assertEqual({option['id'] for option in options}, {self.server.id, self.form.id})
        self.make_intake(self.other_company, name='Foreign')
        self.server.active = False
        self.assertEqual({option['id'] for option in registry._liwan_key_binding_options('crm.leads.create')}, {self.form.id})

    def test_turnstile_is_a_registered_provider_with_one_secret(self):
        provider = self.env['liwan.integration.registry']._liwan_provider_map()['turnstile']
        self.assertEqual((provider['auth'], provider['secrets'], provider['owner']), ('keys', ('secret_key',), 'liwan_crm'))
        use = self.env['liwan.integration.registry']._liwan_use_map()['crm.turnstile']
        self.assertEqual((use['provider'], use['feature_key']), ('turnstile', 'crm.enabled'))
        access = self.connection._liwan_access('crm.turnstile')
        self.assertEqual((access['external_id'], access['secret_key']), (SITE_KEY, SECRET_KEY))

    def test_the_connection_test_asks_cloudflare_whether_the_secret_is_accepted(self):
        accepted = {'success': False, 'hostname': '', 'error_codes': ('invalid-input-response',)}
        refused = {'success': False, 'hostname': '', 'error_codes': ('invalid-input-secret',)}
        self.connection.state = 'pending'
        with patch(VERIFY, return_value=accepted):
            self.assertTrue(self.connection._liwan_test())
        self.assertEqual((self.connection.state, self.connection.label), ('connected', 'Cloudflare Turnstile'))
        with patch(VERIFY, return_value=refused):
            self.assertFalse(self.connection._liwan_test())
        self.assertEqual(self.connection.state, 'error')
        with patch(VERIFY, side_effect=turnstile.ProviderError('down', retryable=True)):
            self.assertFalse(self.connection._liwan_test())

    def test_a_manager_of_integrations_connects_turnstile_through_the_connection_route(self):
        self.connection.unlink()
        admin = self.env['res.users'].create({
            'name': 'Integrations admin', 'login': 'crm_intake_integrations_admin', 'password': 'crm_intake_pass_123',
            'group_ids': [Command.link(self.env.ref('liwan_core.group_employee').id)],
        })
        self.env['liwan.access.service']._liwan_replace_assignments(admin, [{
            'role_id': self.env.ref('liwan_core.role_system_admin').id, 'company_id': self.company.id,
        }])
        self.authenticate(admin.login, 'crm_intake_pass_123')
        body = {'provider': 'turnstile', 'external_id': SITE_KEY, 'secrets': {'secret_key': SECRET_KEY}}
        with patch(VERIFY, return_value={'success': False, 'hostname': '', 'error_codes': ('invalid-input-response',)}):
            response = self.api('POST', '/api/v1/integrations/connections', body)
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()['state'], 'connected')
        self.assertNotIn(SECRET_KEY, response.text)
        keys = self.api('GET', '/api/v1/integrations/key-scopes').json()['items']
        self.assertIn('crm.leads.create', [scope['key'] for scope in keys])
        options = self.api('GET', '/api/v1/integrations/key-scopes/crm.leads.create/binding-options').json()
        self.assertEqual({option['id'] for option in options['items']}, {self.server.id, self.form.id})

    # --- source codes ---

    def test_the_starter_sources_carry_their_stable_codes(self):
        codes = {
            'source_whatsapp': 'whatsapp', 'source_phone': 'phone', 'source_website': 'website', 'source_walk_in': 'walk_in',
            'source_customer_referral': 'customer_referral', 'source_instagram': 'instagram', 'source_snapchat': 'snapchat',
        }
        for xmlid, code in codes.items():
            self.assertEqual(self.env.ref(f'liwan_crm.{xmlid}').code, code)
        self.env['utm.source']._liwan_seed_sources()
        self.assertEqual(self.env.ref('liwan_crm.source_website').code, 'website')

    def test_a_source_code_is_unique_and_well_formed(self):
        Source = self.env['utm.source']
        Source.create({'name': 'Coded one', 'code': 'coded_one'})
        Source.create({'name': 'No code one'})
        Source.create({'name': 'No code two'})
        with self.assertRaises(Exception), self.cr.savepoint():
            Source.create({'name': 'Coded dup', 'code': 'coded_one'})
        with self.assertRaises(ValidationError):
            Source.create({'name': 'Bad code', 'code': 'Bad Code!'})

    # --- both commercial modes ---

    def test_everything_works_in_both_commercial_modes(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                self.set_mode(mode)
                created = self.as_manager().api('POST', INTAKES, json=self.intake_body(name=f'Mode {mode}'))
                self.assertEqual(created.status_code, 201, created.text)
                intake = self.env['crm.lead.intake'].browse(created.json()['id'])
                self.assertEqual(self.as_manager().api('PATCH', f'{INTAKES}/{intake.id}', json={
                    'revision': 1, 'name': f'Renamed {mode}'}).status_code, 200)
                _key, value = self.make_key(intake)
                response = self.call(value, lead_body(email=f'{mode}@acme-corp.com'))
                self.assertEqual(response.status_code, 202, response.text)
                _pk, publishable = self.make_key(self.form)
                self.assertEqual(self.post_form(publishable, lead_body(email=f'{mode}-form@acme-corp.com')).status_code, 202)
