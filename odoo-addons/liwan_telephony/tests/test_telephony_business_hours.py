# Part of Odoo. See LICENSE file for full copyright and licensing details.
import json
from types import SimpleNamespace

from odoo.tests import tagged

from .common import AGENT_KEY, LINE_NUMBERS, PHONE_USER_PASSWORD, set_feature
from .test_telephony_calls import assert_refused
from .test_telephony_queue_api import LiwanTelephonyQueueApiCase
from odoo.addons.liwan_telephony.models.agent_client import _liwan_sign_reverse
from odoo.addons.liwan_telephony.models.telephony_business_hours import default_timezone

HOURS = '/api/v1/telephony/business-hours'
SCHEDULE = {'timezone': 'Asia/Riyadh', 'weekly': [{'day': 0, 'startMinute': 480, 'endMinute': 1020}],
            'exceptions': [{'date': '2026-12-25', 'windows': []}], 'closedDestination': {'type': 'hangup'}}


@tagged('post_install', '-at_install', 'liwan')
class TestTelephonyBusinessHours(LiwanTelephonyQueueApiCase):
    def setUp(self):
        super().setUp()
        set_feature(self, 'telephony.ivr')

    def test_default_roundtrip_and_existing_did(self):
        default = self.ok('GET', HOURS)
        self.assertEqual(default['weekly'], [])
        self.assertEqual(default['exceptions'], [])
        self.assertIsNone(default['closedDestination'])
        self.assertFalse(self.line.number_ids[0].follow_business_hours)
        self.assertEqual(self.line._liwan_agent_payload()['company_id'], self.company.id)
        self.assertFalse(self.line._liwan_agent_payload()['routes'][0]['follow_business_hours'])
        saved = self.ok('PUT', HOURS, SCHEDULE)
        self.assertEqual(saved['weekly'], SCHEDULE['weekly'])
        self.assertEqual(self.ok('GET', HOURS), saved)
        self.assertEqual(saved['closedDestination']['type'], 'hangup')

    def test_invalid_windows_dates_timezone_and_foreign_target(self):
        branch = self.env['res.company'].create({'name': 'Other hours company'})
        foreign = self.env['liwan.telephony.extension'].create({'number': '8312', 'company_id': branch.id})
        for change, field in (
            ({'timezone': 'No/Such'}, 'timezone'),
            ({'exceptions': [{'date': '2026-12-25', 'windows': [{'startMinute': i * 2, 'endMinute': i * 2 + 1} for i in range(49)]}]}, 'exceptions'),
            ({'weekly': [{'day': True, 'startMinute': 0, 'endMinute': 60}]}, 'weekly'),
            ({'weekly': [{'day': 0, 'startMinute': 30, 'endMinute': 30}]}, 'weekly'),
            ({'weekly': [{'day': 0, 'startMinute': 0, 'endMinute': 60}, {'day': 0, 'startMinute': 59, 'endMinute': 90}]}, 'weekly'),
            ({'exceptions': [{'date': '2026-02-30', 'windows': []}]}, 'exceptions'),
            ({'exceptions': [{'date': '2026-12-25', 'windows': []}] * 2}, 'exceptions'),
            ({'closedDestination': {'type': 'extension', 'extensionId': foreign.id}}, 'closedDestination'),
            ({'closedDestination': {'type': 'external', 'number': '+966500000000'}}, 'closedDestination'),
        ):
            with self.subTest(change=change):
                assert_refused(self, self.api('PUT', HOURS, json={**SCHEDULE, **change}), 422, 'invalid', field)

    def test_opt_in_requires_configured_hours_and_cannot_clear_used_destination(self):
        path = f'/api/v1/telephony/lines/{self.line.id}'
        body = {'numbers': [{'number': LINE_NUMBERS[0], 'destination': {'type': 'extension', 'extensionId': self.extension.id}, 'followBusinessHours': True}]}
        assert_refused(self, self.api('PATCH', path, json=body), 422, 'invalid', 'numbers')
        self.ok('PUT', HOURS, SCHEDULE)
        self.assertTrue(self.ok('PATCH', path, body)['numbers'][0]['followBusinessHours'])
        assert_refused(self, self.api('PUT', HOURS, json={**SCHEDULE, 'closedDestination': None}), 422, 'invalid', 'closedDestination')

    def test_permissions_feature_and_company_scope(self):
        self.sign_in(self.phone_user, PHONE_USER_PASSWORD)
        assert_refused(self, self.api('GET', HOURS), 403, 'forbidden')
        assert_refused(self, self.api('PUT', HOURS, json=SCHEDULE), 403, 'forbidden')
        self.sign_in_branch_manager()
        self.ok('PUT', HOURS, {**SCHEDULE, 'timezone': 'Europe/London'})
        self.assertEqual(self.ok('GET', HOURS)['timezone'], 'Europe/London')
        set_feature(self, 'telephony.ivr', False)
        self.assertEqual(self.api('GET', HOURS).status_code, 403)

    def test_hours_snapshot_and_signed_after_commit_request(self):
        self.ok('PUT', HOURS, SCHEDULE)
        hours = self.env['liwan.telephony.business.hours'].search([('company_id', '=', self.company.id)])
        self.set_agent()
        sent = []
        self.patch_agent(lambda method, url, payload, headers: sent.append((method, url, json.loads(payload), headers)) or {'ok': True})
        hours._liwan_queue_agent_push()
        self.assertEqual(sent, [])
        self.env.cr.postcommit.run()
        method, url, body, headers = sent[0]
        self.assertEqual(method, 'PUT')
        self.assertTrue(url.endswith(f'/routing/hours/{self.company.id}'))
        self.assertEqual(body, {'database': self.env.cr.dbname, 'revision': 1, 'timezone': 'Asia/Riyadh', 'weekly': [{'day': 0, 'start_minute': 480, 'end_minute': 1020}], 'exceptions': [{'date': '2026-12-25', 'windows': []}], 'closed_destination': {'type': 'hangup', 'target': None}})
        canonical = json.dumps(body, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()
        self.assertEqual(headers['X-Liwan-Telephony-Signature'], _liwan_sign_reverse(AGENT_KEY, headers['X-Liwan-Telephony-Timestamp'], method, f'/routing/hours/{self.company.id}', canonical))

    def test_archiving_a_configured_closed_target_is_refused(self):
        self.ok('PUT', HOURS, {**SCHEDULE, 'closedDestination': {'type': 'extension', 'extensionId': self.extension.id}})
        response = self.api('PATCH', f'/api/v1/telephony/extensions/{self.extension.id}', json={'active': False})
        assert_refused(self, response, 422, 'invalid')

    def test_revision_advances_and_dependencies_precede_opted_in_line(self):
        self.ok('PUT', HOURS, SCHEDULE)
        hours = self.env['liwan.telephony.business.hours'].search([('company_id', '=', self.company.id)])
        self.assertEqual(hours.revision, 1)
        self.ok('PUT', HOURS, {**SCHEDULE, 'timezone': 'Europe/London'})
        self.assertEqual(hours.revision, 2)
        self.line.number_ids[0].follow_business_hours = True
        self.set_agent()
        sent = []
        self.patch_agent(lambda method, url, payload, headers: sent.append((url, json.loads(payload))) or {'ok': True})
        self.line._liwan_queue_agent_push()
        self.assertEqual(sent, [])
        self.env.cr.postcommit.run()
        self.assertTrue(sent[0][0].endswith('/extensions/1001'))
        self.assertEqual(sent[0][1]['company_id'], self.company.id)
        self.assertTrue(sent[1][0].endswith(f'/routing/hours/{self.company.id}'))
        self.assertEqual(sent[1][1]['revision'], 2)
        self.assertTrue(sent[2][0].endswith(f'/lines/{self.line.id}'))
        self.assertTrue(sent[2][1]['routes'][0]['follow_business_hours'])

    def test_customer_timezone_policy_and_company_default(self):
        for timezone in ('UTC', 'GMT', 'CET', 'US/Eastern', 'Asia/Riyadh'):
            with self.subTest(timezone=timezone):
                self.assertEqual(self.ok('PUT', HOURS, {**SCHEDULE, 'timezone': timezone})['timezone'], timezone)
                company_env = SimpleNamespace(company=SimpleNamespace(partner_id=SimpleNamespace(tz=timezone)))
                self.assertEqual(default_timezone(company_env), timezone)
        for timezone in ('Factory', 'localtime', 'posixrules', 'Nowhere/LooksValid', '../../etc/passwd'):
            with self.subTest(timezone=timezone):
                assert_refused(self, self.api('PUT', HOURS, json={**SCHEDULE, 'timezone': timezone}), 422, 'invalid', 'timezone')
                company_env = SimpleNamespace(company=SimpleNamespace(partner_id=SimpleNamespace(tz=timezone)))
                self.assertEqual(default_timezone(company_env), 'Asia/Riyadh')

    def test_mode_b_create_and_rotation_seed_owned_targets_before_credentials(self):
        self.ok('PUT', HOURS, SCHEDULE)
        self.set_agent()
        sent = []

        def provision(method, url, payload, headers):
            sent.append((url, json.loads(payload)))
            return {'device_username': 'gateway_owned', 'device_password': 'secret_once', 'sip_host': 'sip.test', 'sip_port': 5060}

        self.patch_agent(provision)
        created = self.ok('POST', '/api/v1/telephony/lines', {
            'name': 'Owned gateway', 'kind': 'mobile_gateway',
            'numbers': [{'number': '+966500000099', 'destination': {'type': 'extension', 'extensionId': self.extension.id}, 'followBusinessHours': True}],
        })
        self.assertEqual(created['provisioning']['deviceUsername'], 'gateway_owned')
        self.assertTrue(sent[0][0].endswith('/extensions/1001'))
        self.assertEqual(sent[0][1]['company_id'], self.company.id)
        self.assertTrue(sent[1][0].endswith(f"/lines/{created['id']}"))
        self.assertTrue(sent[1][1]['generate_credentials'])
        sent.clear()
        rotated = self.ok('POST', f"/api/v1/telephony/lines/{created['id']}/rotate-credentials")
        self.assertEqual(rotated['provisioning']['deviceUsername'], 'gateway_owned')
        self.assertTrue(sent[0][0].endswith('/extensions/1001'))
        self.assertEqual(sent[0][1]['company_id'], self.company.id)
        self.assertTrue(sent[1][0].endswith(f"/lines/{created['id']}"))
        self.assertTrue(sent[1][1]['generate_credentials'])
