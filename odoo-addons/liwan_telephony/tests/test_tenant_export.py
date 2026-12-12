# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_api.tests.tenant_export_support import (
    assert_contribution,
    column,
    rows_of,
)

KEYS = (
    'telephony_lines',
    'telephony_line_numbers',
    'telephony_extensions',
    'telephony_queues',
    'telephony_queue_members',
    'telephony_break_reasons',
    'telephony_calls',
    'telephony_settings',
)


@tagged('post_install', '-at_install', 'liwan')
class TestTelephonyTenantExport(TransactionCase):

    def test_lines_extensions_and_calls_are_exported_across_companies(self):
        branch = self.env['res.company'].create({'name': 'Export Telephony branch'})
        extension = self.env['liwan.telephony.extension'].create({'number': '9901', 'company_id': branch.id})
        line = self.env['liwan.telephony.line'].create({
            'name': 'Export SIP Trunk',
            'kind': 'sip_trunk',
            'auth_method': 'credentials',
            'provider_host': 'sip.example.test',
            'auth_username': 'secret_sip_user',
            'company_id': branch.id,
        })
        line_number = self.env['liwan.telephony.line.number'].create({
            'line_id': line.id,
            'number': '+966112345678',
            'destination_type': 'extension',
            'extension_id': extension.id,
        })
        queue = self.env['liwan.telephony.queue'].create({
            'name': 'Export queue', 'number': '9902', 'company_id': branch.id,
            'member_ids': [(0, 0, {'extension_id': extension.id, 'position': 1})],
        })
        reason = self.env['liwan.telephony.break.reason'].create({'name': 'Export lunch'})
        call = self.env['liwan.telephony.call'].create({
            'linkedid': 'export-call-0001',
            'direction': 'in',
            'state': 'ended',
            'extension_id': extension.id,
            'extension_number': extension.number,
            'company_id': branch.id,
        })
        datasets = assert_contribution(self, KEYS, required={
            'telephony_lines': ('id', 'name', 'kind', 'mode', 'provider_host', 'company_id'),
            'telephony_line_numbers': (
                'id', 'line_id', 'number', 'destination_type', 'extension_id', 'queue_id', 'company_id',
            ),
            'telephony_extensions': (
                'id', 'number', 'user_id', 'active', 'agent_status', 'break_reason_id', 'agent_status_changed_at',
                'agent_auto_reason', 'routing_dnd', 'routing_ring_seconds', 'routing_dnd_extension_id',
                'routing_dnd_queue_id', 'routing_no_answer_extension_id', 'routing_no_answer_queue_id', 'company_id',
            ),
            'telephony_queues': ('id', 'name', 'number', 'strategy', 'no_answer_type', 'company_id'),
            'telephony_queue_members': ('id', 'queue_id', 'extension_id', 'position', 'company_id'),
            'telephony_break_reasons': ('id', 'name', 'active', 'sequence'),
            'telephony_calls': (
                'id', 'linkedid', 'direction', 'state', 'recording_state', 'line_id', 'queue_id', 'wait_seconds',
                'abandoned', 'company_id',
            ),
            'telephony_settings': (
                'id', 'recording_policy', 'recording_announcement', 'recording_retention_days',
                'queue_default_strategy', 'queue_default_max_waiting_callers', 'queue_default_hold_music',
                'queue_ring_seconds', 'queue_wrap_up_seconds', 'abandoned_threshold_seconds', 'agent_status_policy',
                'agent_auto_unavailable_missed_calls',
            ),
        })
        for key, record in (
            ('telephony_queues', queue), ('telephony_queue_members', queue.member_ids),
            ('telephony_break_reasons', reason),
        ):
            self.assertIn(record.id, column(datasets[key], rows_of(datasets[key]), 'id'))
        line_rows = rows_of(datasets['telephony_lines'])
        self.assertIn(line.id, column(datasets['telephony_lines'], line_rows, 'id'))
        self.assertIn(line_number.id, column(datasets['telephony_line_numbers'], rows_of(datasets['telephony_line_numbers']), 'id'))
        self.assertIn(extension.id, column(datasets['telephony_extensions'], rows_of(datasets['telephony_extensions']), 'id'))
        self.assertIn(call.id, column(datasets['telephony_calls'], rows_of(datasets['telephony_calls']), 'id'))
        # Ensure the trunk username value never appears anywhere in exported line cells.
        for row in line_rows:
            self.assertNotIn('secret_sip_user', row)

    def test_sip_credentials_and_secrets_are_strictly_excluded(self):
        datasets = assert_contribution(self, KEYS)
        line_header = set(datasets['telephony_lines']['header'])
        self.assertNotIn('auth_username', line_header)
        self.assertNotIn('state_detail', line_header)
        technical = self.env['liwan.tenant.export.hooks']._liwan_export_technical_models()
        self.assertEqual(technical['liwan.telephony.event'], 'runtime_state')
        self.assertEqual(technical['liwan.telephony.recording.access'], 'log')
