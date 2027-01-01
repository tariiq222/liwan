# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import LiwanTelephonyCase, set_feature
from odoo.addons.liwan_api.tests.support_settings import SupportSettingsMixin
from odoo.addons.liwan_telephony.models.feature_registry import (
    EVENTS_FEATURE,
    MONITORING_FEATURE,
    QUEUES_FEATURE,
)

WIRE = {
    'agent_status_policy': 'agentStatusPolicy', 'recording_policy': 'recordingPolicy',
    'recording_announcement': 'recordingAnnouncement', 'recording_retention_days': 'recordingRetentionDays',
    'queue_ring_seconds': 'queueRingSeconds', 'abandoned_threshold_seconds': 'abandonedThresholdSeconds',
    'report_export_policy': 'reportExportPolicy', 'monitor_agent_notice': 'monitorAgentNotice',
}


@tagged('post_install', '-at_install', 'liwan')
class TestTelephonyApprovalSettings(SupportSettingsMixin, LiwanTelephonyCase):
    """Whether an agent or a supervisor changes a status belongs to the customer: it says how far each role reaches. So do
    whether calls are recorded, whether the other party hears it, how long a recording is kept, who exports the report, and
    whether an agent is told a supervisor is listening."""

    settings_path = '/api/v1/telephony/settings'
    settings_model = 'liwan.telephony.settings'
    manage_capability = 'telephony.manage'
    protected_settings = {
        'agent_status_policy': 'supervisor', 'recording_policy': 'always', 'recording_announcement': False,
        'recording_retention_days': 30, 'report_export_policy': 'supervisor', 'monitor_agent_notice': 'indicator',
    }
    open_settings = {'queue_ring_seconds': 30, 'abandoned_threshold_seconds': 8}

    def setUp(self):
        super().setUp()
        for key in (EVENTS_FEATURE, QUEUES_FEATURE, MONITORING_FEATURE):
            set_feature(self, key)

    def assert_setting_closed(self, name):
        record = self.stored_settings()
        before = record[name]
        value = self.protected_settings[name]
        self.assert_approval_refused(self.save_settings(self.settings_support, {name: value}))
        self.assert_approval_refused_in_orm(lambda: record.with_user(self.settings_support).sudo().write({name: value}))
        self.env.invalidate_all()
        self.assertEqual(record[name], before)

    def test_support_moves_no_agent_status_policy(self):
        self.assert_setting_closed('agent_status_policy')

    def test_support_moves_no_recording_policy(self):
        self.assert_setting_closed('recording_policy')

    def test_support_moves_no_recording_announcement(self):
        self.assert_setting_closed('recording_announcement')

    def test_support_moves_no_recording_retention(self):
        self.assert_setting_closed('recording_retention_days')

    def test_support_moves_no_report_export_policy(self):
        self.assert_setting_closed('report_export_policy')

    def test_support_moves_no_monitor_agent_notice(self):
        self.assert_setting_closed('monitor_agent_notice')

    def test_support_takes_no_queue_off_the_recording(self):
        queue = self.env['liwan.telephony.queue'].create({'name': 'Recorded', 'number': '7102'})
        self.assert_approval_refused_in_orm(lambda: queue.with_user(self.settings_support).sudo().write({'recording': 'never'}))
        queue.with_user(self.settings_support).write({'name': 'Renamed'})
        self.env.invalidate_all()
        self.assertEqual((queue.recording, queue.name), ('policy', 'Renamed'))

    def test_support_deletes_a_queue_that_follows_the_policy_alone(self):
        Queue = self.env['liwan.telephony.queue']
        own_rule = Queue.create({'name': 'Never recorded', 'number': '7103', 'recording': 'never'})
        self.assert_approval_refused_in_orm(own_rule.with_user(self.settings_support).unlink)
        plain = Queue.create({'name': 'Plain', 'number': '7104'})
        plain.with_user(self.settings_support).unlink()
        self.assertEqual((own_rule | plain).exists(), own_rule)

    def settings_body(self, values, state):
        """The route takes the API names and no revision."""
        return {WIRE[name]: value for name, value in values.items()}
