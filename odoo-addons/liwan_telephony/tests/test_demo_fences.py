# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A demo workspace places no call to the phone system, whatever agent its parameters name."""
from datetime import timedelta

from odoo import fields
from odoo.tests import tagged

from .common import (
    AGENT_KEY,
    AGENT_URL,
    MANAGER_PASSWORD,
    LiwanTelephonyCase,
    set_feature,
)
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_telephony.models.feature_registry import (
    EVENTS_FEATURE,
    IVR_FEATURE,
    QUEUES_FEATURE,
    RECORDING_FEATURE,
)
from odoo.addons.liwan_telephony.models.telephony_ivr import _IVR_TOKEN
from odoo.addons.liwan_telephony.models.telephony_settings import (
    QUEUE_CONFIG_PATH,
    RECORDING_CONFIG_PATH,
)

TELEPHONY = '/api/v1/telephony'


@tagged('post_install', '-at_install', 'liwan')
class TestDemoFences(LiwanTelephonyCase):

    def setUp(self):
        super().setUp()
        for feature in (EVENTS_FEATURE, QUEUES_FEATURE, RECORDING_FEATURE, IVR_FEATURE):
            set_feature(self, feature)
        self.sent = []
        self.patch_agent(lambda method, url, payload, headers: self.sent.append((method, url)) or {})

    def make_demo(self):
        # Fixture-only classification: the ORM refuses to change it, as it must in production.
        self.env.flush_all()
        self.env.cr.execute("""
            UPDATE liwan_tenant_profile SET commercial_mode='saas', entitlement_source='control_plane',
                valid_until=NULL, commercial_valid_until=NULL, is_demo=true WHERE id=%s
        """, [self.env.ref('liwan_platform.tenant_profile').id])
        self.env.invalidate_all()

    def agent(self):
        return self.env['liwan.telephony.agent']

    def recorded_call(self):
        stamp = fields.Datetime.now() - timedelta(days=400)
        return self.env['liwan.telephony.call'].create({
            'linkedid': '1764200000.1', 'direction': 'out', 'state': 'ended', 'recording_state': 'available',
            'started_at': stamp, 'ended_at': stamp,
        })

    def create_rows(self, suffix):
        """One row of every kind a demo is seeded with, then the agent pushes their controllers ask for."""
        company = self.env['res.company'].create({'name': f'Demo phones {suffix}'})
        extension = self.env['liwan.telephony.extension'].create({'number': f'20{suffix}'})
        line = self.env['liwan.telephony.line'].create({
            'name': f'Demo trunk {suffix}', 'kind': 'sip_trunk', 'auth_method': 'credentials',
            'provider_host': 'sip.provider.test', 'number_ids': [(0, 0, {'number': f'+96650000010{suffix}'})],
        })
        queue = self.env['liwan.telephony.queue'].create({'name': f'Demo queue {suffix}', 'number': f'80{suffix}'})
        self.env['liwan.telephony.ivr'].with_context(_liwan_ivr_mutation=_IVR_TOKEN).create({'company_id': company.id})
        hours = self.env['liwan.telephony.business.hours'].create({'company_id': company.id, 'closed_type': 'hangup'})
        self.env['liwan.telephony.call'].create({
            'linkedid': f'1764300000.{suffix}', 'direction': 'in', 'state': 'answered',
        })
        settings = self.env['liwan.telephony.settings']._liwan_current()
        settings.write({'recording_policy': 'always'})
        settings.write({'recording_policy': 'off'})
        for row in (extension, line, queue, hours, settings):
            row._liwan_queue_agent_push()
        settings._liwan_queue_agent_config_push()
        self.env.flush_all()
        self.env.cr.postcommit.run()
        return extension, line, queue, company

    def test_a_demo_reads_no_agent_configuration_and_refuses_a_passed_one(self):
        self.set_agent(AGENT_URL, AGENT_KEY)
        self.make_demo()
        self.assertEqual(self.agent()._liwan_config(), (None, None))
        self.assertFalse(self.agent()._liwan_is_configured())
        for config in (None, (AGENT_URL, AGENT_KEY)):
            with self.subTest(config=config), self.assertRaises(ApiError) as caught:
                self.agent()._liwan_request('GET', '/lines/info', config=config)
            self.assertEqual((caught.exception.status, caught.exception.code), (403, 'demo_external_disabled'))
        self.assertEqual(self.sent, [])

    def test_a_demo_sends_nothing_after_commit(self):
        self.set_agent(AGENT_URL, AGENT_KEY)
        self.agent()._liwan_request_after_commit('DELETE', '/lines/1')
        self.make_demo()
        self.agent()._liwan_request_after_commit('DELETE', '/lines/2')
        self.env.cr.postcommit.run()
        self.assertEqual(self.sent, [])

    def test_a_demo_creates_telephony_rows_with_and_without_an_agent(self):
        self.make_demo()
        self.create_rows('1')
        self.set_agent(AGENT_URL, AGENT_KEY)
        self.create_rows('2')
        self.assertEqual(self.sent, [])

    def test_a_paid_tenant_tells_the_agent_about_its_rows(self):
        self.set_agent(AGENT_URL, AGENT_KEY)
        extension, line, queue, company = self.create_rows('3')
        for path in (
            f'/extensions/{extension.number}', f'/lines/{line.id}', f'/queues/{queue.id}',
            f'/routing/hours/{company.id}', RECORDING_CONFIG_PATH, QUEUE_CONFIG_PATH,
        ):
            with self.subTest(path=path):
                self.assertIn(('PUT', f'{AGENT_URL}{path}'), self.sent)

    def test_a_demo_cron_does_no_work_and_expires_no_recording(self):
        self.set_agent(AGENT_URL, AGENT_KEY)
        call = self.recorded_call()
        self.make_demo()
        cron = self.env['liwan.telephony.cron']
        self.assertEqual(cron._liwan_expire_recordings(), 0)
        cron._liwan_resync_queues()
        self.env['liwan.telephony.queue']._liwan_sync_callbacks()
        self.env.cr.postcommit.run()
        self.assertEqual(call.recording_state, 'available')
        self.assertEqual(self.sent, [])

    def test_a_paid_tenant_cron_asks_the_agent(self):
        self.set_agent(AGENT_URL, AGENT_KEY)
        self.recorded_call()
        self.env['liwan.telephony.cron']._liwan_expire_recordings()
        self.assertIn(('POST', f'{AGENT_URL}/recordings/delete'), self.sent)

    def read_routes(self):
        self.env['liwan.telephony.queue'].create({'name': 'Support', 'number': '7001'})
        call = self.recorded_call()
        self.sign_in(self.manager, MANAGER_PASSWORD)
        return {
            path: self.api('GET', f'{TELEPHONY}/{path}')
            for path in ('supervision', 'lines/host-info', 'lines', 'agents', 'agent-status', f'calls/{call.id}/recording')
        }

    def test_a_demo_reads_its_rows_without_the_agent(self):
        self.set_agent(AGENT_URL, AGENT_KEY)
        self.make_demo()
        answers = self.read_routes()
        recording = answers.pop(next(path for path in answers if path.startswith('calls/')))
        self.assertEqual((recording.status_code, recording.json()['code']), (403, 'demo_external_disabled'), recording.text)
        for path, response in answers.items():
            with self.subTest(path=path):
                self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(answers['supervision'].json()['cellState'], 'unknown')
        self.assertFalse(answers['lines/host-info'].json()['agentConfigured'])
        self.assertEqual(self.sent, [])

    def test_a_paid_tenant_read_asks_the_agent(self):
        self.set_agent(AGENT_URL, AGENT_KEY)
        self.read_routes()
        asked = {url.removeprefix(AGENT_URL) for _method, url in self.sent}
        self.assertLessEqual({'/queues/status', '/lines/info', '/recordings/link'}, asked)
