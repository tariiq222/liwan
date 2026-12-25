# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import datetime
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessDenied
from odoo.tests import new_test_user, tagged

from .common import (
    MANAGER_PASSWORD,
    OPERATOR_CONTEXT,
    LiwanTelephonyCase,
    set_feature,
)
from odoo.addons.liwan_telephony.models.access_service import SUPPORT_PERMISSIONS
from odoo.addons.liwan_telephony.models.feature_registry import (
    EVENTS_FEATURE,
    QUEUES_FEATURE,
    RECORDING_FEATURE,
)

SUPPORT_PASSWORD = 'telephony_support_pass_123'
EXTENSIONS = '/api/v1/telephony/extensions'
SCHEDULES = '/api/v1/telephony/report-schedules'
SUPPORT_GROUPS = {
    'liwan_telephony.group_cap_telephony_use',
    'liwan_telephony.group_cap_telephony_calls_read_all',
    'liwan_telephony.group_cap_telephony_supervise',
    'liwan_telephony.group_cap_telephony_manage',
}


@tagged('post_install', '-at_install', 'liwan')
class TestTelephonyVendorSupport(LiwanTelephonyCase):
    """Vendor support administers telephony while the tenant keeps support access on: it answers no phone, listens to
    no recording and receives no report."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.set_support_access(True)
        cls.support = new_test_user(
            cls.env, login='telephony_support_live', password=SUPPORT_PASSWORD, email='support@example.test',
            groups='liwan_core.group_vendor_support', company_id=cls.company.id,
            company_ids=[Command.set(cls.company.ids)],
        )
        cls.manager.email = 'supervisor@example.test'

    def setUp(self):
        super().setUp()
        for key in (EVENTS_FEATURE, QUEUES_FEATURE, RECORDING_FEATURE):
            set_feature(self, key)
        self.queue = self.env['liwan.telephony.queue'].create({'name': 'Front desk', 'number': '7101'})

    @classmethod
    def set_support_access(cls, enabled):
        cls.env['liwan.entitlement.service']._liwan_profile().with_context(
            **{OPERATOR_CONTEXT: True},
        ).write({'support_access_enabled': enabled})

    def as_support(self):
        self.sign_in(self.support, SUPPORT_PASSWORD)

    def refused(self, response, field):
        self.assertEqual((response.status_code, response.json().get('field')), (422, field), response.text)

    def schedule_body(self, recipients):
        return {
            'name': 'Daily', 'frequency': 'daily', 'time': '08:00', 'timezone': 'Asia/Riyadh', 'queueId': self.queue.id,
            'recipientIds': recipients.ids, 'active': True,
        }

    def test_the_role_holds_exactly_the_support_keys(self):
        service = self.env['liwan.access.service']
        owned = {key for key, item in service._liwan_capability_map().items() if item['owner'] == 'liwan_telephony'}
        expected = {'telephony.use', 'telephony.calls.read_all', 'telephony.supervise', 'telephony.manage'}
        self.assertEqual(set(SUPPORT_PERMISSIONS), expected)
        self.assertEqual(service._liwan_capability_keys(self.support) & owned, expected)

    def test_the_group_implies_exactly_the_matching_capability_groups(self):
        implied = self.env.ref('liwan_core.group_vendor_support').implied_ids.get_external_id().values()
        self.assertEqual({xmlid for xmlid in implied if xmlid.startswith('liwan_telephony.')}, SUPPORT_GROUPS)
        for xmlid in ('group_telephony_manager', 'group_cap_telephony_recordings_listen', 'group_telephony_events'):
            self.assertFalse(self.support.has_group(f'liwan_telephony.{xmlid}'), xmlid)

    def test_support_reads_the_call_log_and_gives_an_extension_to_an_employee(self):
        self.as_support()
        calls = self.api('GET', '/api/v1/telephony/calls')
        self.assertIn(self.call.id, [item['id'] for item in calls.json()['items']], calls.text)
        given = self.api('PATCH', f'{EXTENSIONS}/{self.spare_extension.id}', {'userId': self.phone_user.id})
        self.assertEqual(given.status_code, 200, given.text)
        self.assertEqual(self.spare_extension.user_id, self.phone_user)

    def test_support_does_not_listen_to_a_recording(self):
        self.call.recording_state = 'available'
        self.as_support()
        refused = self.api('GET', f'/api/v1/telephony/calls/{self.call.id}/recording')
        self.assertEqual((refused.status_code, refused.json()['code']), (403, 'forbidden'), refused.text)

    def test_support_holds_no_extension(self):
        for user, password in ((self.manager, MANAGER_PASSWORD), (self.support, SUPPORT_PASSWORD)):
            with self.subTest(user=user.login):
                self.sign_in(user, password)
                self.refused(self.api('POST', EXTENSIONS, {'number': '1003', 'userId': self.support.id}), 'userId')
                self.refused(
                    self.api('PATCH', f'{EXTENSIONS}/{self.spare_extension.id}', {'userId': self.support.id}), 'userId',
                )
        self.assertFalse(self.env['liwan.telephony.extension'].search([('user_id', '=', self.support.id)]))

    def test_support_is_no_report_recipient(self):
        for user, password in ((self.manager, MANAGER_PASSWORD), (self.support, SUPPORT_PASSWORD)):
            with self.subTest(user=user.login):
                self.sign_in(user, password)
                offered = [item['id'] for item in self.api('GET', f'{SCHEDULES}/recipients').json()['items']]
                self.assertIn(self.manager.id, offered)
                self.assertNotIn(self.support.id, offered)
                self.refused(self.api('POST', SCHEDULES, self.schedule_body(self.manager | self.support)), 'recipientIds')
        self.assertFalse(self.env['liwan.telephony.report.schedule'].search([]))

    def test_a_schedule_support_keeps_still_delivers_to_the_customers_people(self):
        self.startPatcher(patch.object(type(self.env['mail.mail']), 'send_after_commit', autospec=True))
        self.startPatcher(patch.object(type(self.env['liwan.mail.send']), '_liwan_sender', return_value='reports@liwanos.example'))
        self.startPatcher(patch.object(type(self.env['liwan.mail.domain']), '_liwan_provider_configured', return_value=False))
        self.as_support()
        created = self.api('POST', SCHEDULES, self.schedule_body(self.manager))
        self.assertEqual(created.status_code, 200, created.text)
        edited = self.api('PATCH', f"{SCHEDULES}/{created.json()['id']}", {**self.schedule_body(self.manager), 'name': 'Edited'})
        self.assertEqual((edited.status_code, edited.json()['name']), (200, 'Edited'), edited.text)
        schedule = self.env['liwan.telephony.report.schedule'].browse(created.json()['id'])
        self.assertEqual(schedule.owner_id, self.support)
        due = datetime(2026, 11, 26, 5)
        schedule.write({'next_run_at': due})
        self.env['liwan.telephony.report.schedule']._liwan_process_due(now=due)
        attempt = self.env['liwan.telephony.report.attempt'].search([('schedule_id', '=', schedule.id)])
        self.assertEqual((attempt.recipient_id, schedule.last_status), (self.manager, 'queued'))
        self.assertTrue(attempt.mail_id._liwan_prepare_report())

    def test_support_creates_a_branch_and_the_events_account_joins_it(self):
        set_feature(self, 'branches.extra_limit', 1)
        # Fixture-only conversion; production ORM conversion is deliberately forbidden.
        profile = self.env.ref('liwan_platform.tenant_profile')
        self.env.cr.execute(
            "UPDATE liwan_tenant_profile SET commercial_mode='non_saas', entitlement_source='local_policy', valid_until=NULL WHERE id=%s",
            [profile.id],
        )
        profile.invalidate_recordset()
        self.as_support()
        created = self.api('POST', '/api/v1/admin/branches', {'name': 'Support branch'})
        self.assertEqual(created.status_code, 200, created.text)
        self.events_user.invalidate_recordset()
        self.assertIn(created.json()['id'], self.events_user.company_ids.ids)

    def test_without_support_access_the_login_is_refused(self):
        self.set_support_access(False)
        with self.assertRaises(AccessDenied):
            self.as_support()

    def test_every_approval_field_is_a_field(self):
        model = self.env['liwan.telephony.settings']
        self.assertTrue(model._liwan_approval_fields)
        self.assertLessEqual(model._liwan_approval_fields, set(model._fields))
