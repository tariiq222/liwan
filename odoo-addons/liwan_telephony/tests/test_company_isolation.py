# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Company isolation of the call, line and queue routes: each record belongs to one company and is not-found in every other."""
from odoo.tests import tagged

from .common import AGENT_KEY, AGENT_URL, EVENTS_FEATURE, set_feature, wav_content
from odoo.addons.liwan_api.tests.common import (
    CompanyIsolationCase,
    assert_isolation_discovery,
    cover_isolation_routes,
)
from odoo.addons.liwan_telephony.models.feature_registry import (
    QUEUES_FEATURE,
    RECORDING_FEATURE,
)

CALL = '/api/v1/telephony/calls/{}'
CALLS = '/api/v1/telephony/calls'
LINE = '/api/v1/telephony/lines/{}'
LINES = '/api/v1/telephony/lines'
QUEUE = '/api/v1/telephony/queues/{}'
QUEUES = '/api/v1/telephony/queues'
SWITCH_COMPANY = '/api/v1/me/company'
EXPECTED_GET_RECORD_ROUTES = 5


@tagged('post_install', '-at_install', 'liwan')
class TestTelephonyCompanyIsolation(CompanyIsolationCase):
    """The company matrix, a telephony manager's grant in each company and one recorded call, line and queue in each."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        set_feature(cls, EVENTS_FEATURE)
        set_feature(cls, 'telephony.ivr')
        set_feature(cls, RECORDING_FEATURE)
        set_feature(cls, QUEUES_FEATURE)
        role = cls.env.ref('liwan_telephony.role_telephony_manager')
        Assignment = cls.env['liwan.access.assignment'].sudo()
        cls.by_tag = {'p': cls.company_p, 'p1': cls.company_p1, 'p2': cls.company_p2, 'c': cls.company_c}
        for company in cls.by_tag.values():
            Assignment.create({'user_id': cls.iso_user.id, 'role_id': role.id, 'company_id': company.id})
        cls.calls = {
            tag: cls.env['liwan.telephony.call'].with_company(company).create({
                'linkedid': f'1764100000.{index}', 'direction': 'in', 'state': 'ended',
                'remote_number': '+966500000000', 'user_id': cls.iso_user.id,
                'company_id': company.id, 'recording_state': 'available',
                'started_at': '2026-11-25 09:00:00', 'ended_at': '2026-11-25 09:01:00',
            })
            for index, (tag, company) in enumerate(cls.by_tag.items())
        }
        cls.lines = {
            tag: cls.env['liwan.telephony.line'].with_company(company).create({
                'name': f'Line {tag}',
                'kind': 'sip_trunk',
                'company_id': company.id,
            })
            for tag, company in cls.by_tag.items()
        }
        cls.queues = {
            tag: cls.env['liwan.telephony.queue'].with_company(company).create({
                'name': f'Queue {tag}', 'number': f'78{index:02}', 'company_id': company.id,
            })
            for index, (tag, company) in enumerate(cls.by_tag.items())
        }

        cls.prompts = {tag: cls.env['liwan.telephony.prompt'].with_company(company)._liwan_upload(f'Welcome {tag}', 'welcome.wav', wav_content()) for tag, company in cls.by_tag.items()}

    def setUp(self):
        super().setUp()
        agent = type(self.env['liwan.telephony.agent'])
        self.patch(
            agent,
            '_liwan_send',
            lambda model, method, url, payload, headers, timeout: {
                'url': 'https://recordings.test/x.wav', 'expiresInSeconds': 60,
            },
        )
        params = self.env['ir.config_parameter'].sudo()
        params.set_param('liwan.telephony.agent_url', AGENT_URL)
        params.set_param('liwan.telephony.reverse_key', AGENT_KEY)

    def test_a_call_and_its_recording_belong_to_one_company(self):
        for current, company in self.by_tag.items():
            self.env_in(company)
            listed = self.api('GET', '/api/v1/telephony/calls').json()
            self.assertEqual([item['companyId'] for item in listed['items']], [company.id])
            self.assertIs(self.assertVisible(CALL.format(self.calls[current].id)).json()['canListen'], True)
            self.assertEqual(self.api('GET', f'{CALL.format(self.calls[current].id)}/recording').status_code, 200)
            for tag, call in self.calls.items():
                if tag != current:
                    self.assertHiddenEveryWay('GET', CALL.format(call.id), self.by_tag[tag].id)
                    self.assertHidden(f'{CALL.format(call.id)}/recording')
        # Only the four calls of the four sessions were listened to: a hidden call never reached the agent.
        self.assertEqual(self.env['liwan.telephony.recording.access'].search_count([]), 4)

    def test_switching_the_working_company_never_combines_logs(self):
        """The fixture grants the whole-log capability in every company; each switch lists only that company's log."""
        self.env_in(self.company_p)
        for tag, company in self.by_tag.items():
            switched = self.api('POST', SWITCH_COMPANY, json={'company_id': company.id})
            self.assertEqual(switched.status_code, 200, switched.text)
            listed = self.api('GET', CALLS).json()
            self.assertEqual([item['id'] for item in listed['items']], [self.calls[tag].id])
            self.assertEqual({item['companyId'] for item in listed['items']}, {company.id})

    def test_a_line_belongs_to_one_company(self):
        for current, company in self.by_tag.items():
            self.env_in(company)
            listed = self.api('GET', LINES).json()
            self.assertEqual([item['id'] for item in listed['items']], [self.lines[current].id])
            self.assertEqual(self.assertVisible(LINE.format(self.lines[current].id)).json()['id'], self.lines[current].id)
            for tag, line in self.lines.items():
                if tag != current:
                    self.assertHiddenEveryWay('GET', LINE.format(line.id), self.by_tag[tag].id)

    def test_a_queue_belongs_to_one_company(self):
        for current, company in self.by_tag.items():
            self.env_in(company)
            listed = self.api('GET', QUEUES).json()
            self.assertEqual([item['id'] for item in listed['items']], [self.queues[current].id])
            self.assertEqual(
                self.assertVisible(QUEUE.format(self.queues[current].id)).json()['id'], self.queues[current].id,
            )
            for tag, queue in self.queues.items():
                if tag != current:
                    self.assertHiddenEveryWay('GET', QUEUE.format(queue.id), self.by_tag[tag].id)

    def test_ranges_offers_and_the_monitor_trail_belong_to_one_company(self):
        rows = {tag: self.wave_one_rows(company, tag) for tag, company in self.by_tag.items()}
        for name in ('liwan.telephony.line.remote.range', 'liwan.telephony.queue.offer', 'liwan.telephony.call.monitor'):
            everything = [rows[tag][name].id for tag in self.by_tag]
            for current, company in self.by_tag.items():
                with self.subTest(model=name, company=current):
                    model = self.env[name].with_user(self.iso_user).with_company(company)
                    self.assertEqual(model.search([('id', 'in', everything)]).ids, rows[current][name].ids)

    def wave_one_rows(self, company, tag):
        """One remote range, missed offer and monitor entry of ``company``, by model name."""
        env = self.env['res.company'].with_company(company).env
        extension = env['liwan.telephony.extension'].create({
            'number': f'10{list(self.by_tag).index(tag):02}', 'company_id': company.id, 'user_id': self.iso_user.id,
        })
        return {
            'liwan.telephony.line.remote.range': env['liwan.telephony.line.remote.range'].create({
                'line_id': self.lines[tag].id, 'first': '101', 'last': '154',
            }),
            'liwan.telephony.queue.offer': env['liwan.telephony.queue.offer'].create({
                'queue_id': self.queues[tag].id, 'extension_id': extension.id, 'user_id': self.iso_user.id,
                'occurred_at': '2026-12-31 09:00:00', 'company_id': company.id,
            }),
            'liwan.telephony.call.monitor': env['liwan.telephony.call.monitor']._liwan_record_monitor(
                self.calls[tag], extension,
            ),
        }

    def test_prompt_preview_and_list_belong_to_one_company(self):
        for current, company in self.by_tag.items():
            self.env_in(company)
            listed = self.api('GET', '/api/v1/telephony/prompts').json()
            self.assertEqual([item['id'] for item in listed['items']], [self.prompts[current].id])
            self.assertVisible(f'/api/v1/telephony/prompts/{self.prompts[current].id}/preview')
            for tag, prompt in self.prompts.items():
                if tag != current:
                    self.assertHiddenEveryWay('GET', f'/api/v1/telephony/prompts/{prompt.id}/preview', self.by_tag[tag].id)

    def test_discovery_covers_every_get_record_route(self):
        assert_isolation_discovery(self, 'liwan_telephony', EXPECTED_GET_RECORD_ROUTES)


cover_isolation_routes((
    '/api/v1/telephony/calls/<int:call_id>',
    '/api/v1/telephony/calls/<int:call_id>/recording',
    '/api/v1/telephony/lines/<int:line_id>',
    '/api/v1/telephony/queues/<int:queue_id>',
    '/api/v1/telephony/prompts/<int:prompt_id>/preview',
), 'liwan_telephony/tests/test_company_isolation.py')
