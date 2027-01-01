# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_api.models.tenant_export_archive import uncovered_models
from odoo.addons.liwan_api.models.tenant_export_hooks import REASON_NOT_COVERED
from odoo.addons.liwan_api.tests.tenant_export_support import (
    assert_contribution,
    column,
    datasets_by_key,
    rows_of,
)
from odoo.addons.liwan_telephony.models.telephony_ivr import _IVR_TOKEN
from odoo.addons.liwan_telephony.models.telephony_prompt import _PROMPT_UPLOAD_TOKEN

KEYS = (
    'telephony_lines',
    'telephony_line_numbers',
    'telephony_line_remote_ranges',
    'telephony_extensions',
    'telephony_queues',
    'telephony_queue_members',
    'telephony_queue_offers',
    'telephony_break_reasons',
    'telephony_calls',
    'telephony_settings',
    'telephony_report_schedules',
)
IVR_KEYS = (
    'telephony_prompts',
    'telephony_ivrs',
    'telephony_ivr_snapshots',
    'telephony_ivr_menus',
    'telephony_ivr_options',
    'telephony_ivr_bindings',
)
# Business hours predate the IVR models and are still without a dataset on main.
BUSINESS_HOURS_MODELS = {
    'liwan.telephony.business.hours',
    'liwan.telephony.hours.weekly',
    'liwan.telephony.hours.exception',
    'liwan.telephony.hours.exception.window',
}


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
        remote_range = self.env['liwan.telephony.line.remote.range'].create({
            'line_id': line.id, 'first': '101', 'last': '154',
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
        offer = self.env['liwan.telephony.queue.offer'].create({
            'queue_id': queue.id, 'extension_id': extension.id, 'user_id': self.env.uid,
            'occurred_at': '2026-12-31 09:00:00', 'company_id': branch.id,
        })
        datasets = assert_contribution(self, KEYS, required={
            'telephony_lines': ('id', 'name', 'kind', 'mode', 'provider_host', 'company_id'),
            'telephony_line_numbers': (
                'id', 'line_id', 'number', 'destination_type', 'extension_id', 'queue_id', 'company_id',
            ),
            'telephony_line_remote_ranges': ('id', 'line_id', 'first', 'last', 'company_id'),
            'telephony_extensions': (
                'id', 'number', 'user_id', 'active', 'agent_status', 'break_reason_id', 'agent_status_changed_at',
                'agent_auto_reason', 'routing_dnd', 'routing_ring_seconds', 'routing_dnd_extension_id',
                'routing_dnd_queue_id', 'routing_no_answer_extension_id', 'routing_no_answer_queue_id', 'company_id',
            ),
            'telephony_queues': (
                'id', 'name', 'number', 'strategy', 'no_answer_type', 'callback_enabled', 'callback_delay_seconds',
                'callback_prompt_id', 'company_id',
            ),
            'telephony_queue_members': ('id', 'queue_id', 'extension_id', 'position', 'company_id'),
            'telephony_queue_offers': ('id', 'queue_id', 'extension_id', 'user_id', 'occurred_at', 'company_id'),
            'telephony_break_reasons': ('id', 'name', 'active', 'sequence'),
            'telephony_calls': (
                'id', 'linkedid', 'direction', 'state', 'recording_state', 'line_id', 'queue_id', 'wait_seconds',
                'abandoned', 'company_id',
            ),
            'telephony_settings': (
                'id', 'recording_policy', 'recording_announcement', 'recording_retention_days',
                'queue_default_strategy', 'queue_default_max_waiting_callers', 'queue_default_hold_music',
                'queue_ring_seconds', 'queue_wrap_up_seconds', 'abandoned_threshold_seconds', 'agent_status_policy',
                'agent_auto_unavailable_missed_calls', 'report_handle_time_mode', 'report_export_policy',
                'monitor_agent_notice',
            ),
        })
        for key, record in (
            ('telephony_queues', queue), ('telephony_queue_members', queue.member_ids),
            ('telephony_break_reasons', reason), ('telephony_line_remote_ranges', remote_range),
            ('telephony_queue_offers', offer),
        ):
            self.assertIn(record.id, column(datasets[key], rows_of(datasets[key]), 'id'))
        self.assertFalse(set(datasets['telephony_queues']['header']) & {
            'callback_revision', 'callback_sync_pending', 'callback_sync_enabled', 'callback_expires_at',
        })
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
        self.assertEqual(technical['liwan.telephony.report.attempt'], 'log')
        self.assertEqual(technical['liwan.telephony.event'], 'runtime_state')
        self.assertEqual(technical['liwan.telephony.recording.access'], 'log')
        self.assertNotIn('liwan.telephony.queue.offer', technical)
        self.assertEqual(technical['liwan.telephony.call.monitor'], 'log')

    def _ivr_rows(self, company, label):
        ivr_mutation = {'_liwan_ivr_mutation': _IVR_TOKEN}
        extension = self.env['liwan.telephony.extension'].create({'number': f'98{label}1', 'company_id': company.id})
        queue = self.env['liwan.telephony.queue'].create({'name': f'IVR queue {label}', 'number': f'98{label}2', 'company_id': company.id})
        line = self.env['liwan.telephony.line'].create({
            'name': f'IVR trunk {label}', 'kind': 'sip_trunk', 'auth_method': 'credentials',
            'provider_host': 'sip.example.test', 'company_id': company.id,
        })
        number = self.env['liwan.telephony.line.number'].create({
            'line_id': line.id, 'number': f'+96611999{label}', 'destination_type': 'extension', 'extension_id': extension.id,
        })
        prompt = self.env['liwan.telephony.prompt'].with_context(_liwan_prompt_upload=_PROMPT_UPLOAD_TOKEN).create({
            'name': f'Prompt {label}', 'content': 'UklGRg==', 'duration_ms': 1000, 'company_id': company.id,
        })

        def write(name):
            return self.env[name].with_context(**ivr_mutation)

        publication = write('liwan.telephony.ivr').create({'company_id': company.id, 'revision': 7, 'repair_dependencies': True})
        snapshot = write('liwan.telephony.ivr.snapshot').create({
            'ivr_id': publication.id, 'company_id': company.id, 'closed_prompt_id': prompt.id,
        })
        publication.write({'draft_id': snapshot.id})
        menu = write('liwan.telephony.ivr.menu').create({
            'snapshot_id': snapshot.id, 'key': 'main', 'name': f'Main {label}', 'prompt_id': prompt.id,
            'timeout_seconds': 5, 'attempts': 2, 'destination_type': 'hangup',
        })
        option = write('liwan.telephony.ivr.option').create({
            'menu_id': menu.id, 'digit': '1', 'destination_type': 'queue', 'queue_id': queue.id,
        })
        sub_menu = write('liwan.telephony.ivr.menu').create({
            'snapshot_id': snapshot.id, 'key': 'sub', 'name': f'Sub {label}', 'prompt_id': prompt.id,
            'timeout_seconds': 5, 'attempts': 2, 'destination_type': 'hangup',
        })
        menu_option = write('liwan.telephony.ivr.option').create({
            'menu_id': menu.id, 'digit': '2', 'destination_type': 'menu', 'target_menu_id': sub_menu.id,
        })
        binding = write('liwan.telephony.ivr.binding').create({'snapshot_id': snapshot.id, 'number_id': number.id, 'menu_key': 'main'})
        return {
            'telephony_prompts': prompt, 'telephony_ivrs': publication, 'telephony_ivr_snapshots': snapshot,
            'telephony_ivr_menus': menu, 'telephony_ivr_options': option, 'telephony_ivr_bindings': binding,
            'menu_option': menu_option, 'sub_menu': sub_menu,
        }

    def test_ivr_menus_and_prompt_metadata_are_exported_without_audio_or_bookkeeping(self):
        branch = self.env['res.company'].create({'name': 'Export IVR branch'})
        mine, other = self._ivr_rows(self.env.company, '1'), self._ivr_rows(branch, '2')
        datasets = assert_contribution(self, IVR_KEYS, required={
            'telephony_prompts': ('id', 'name', 'duration_ms', 'company_id'),
            'telephony_ivrs': ('id', 'company_id', 'draft_id', 'active_id', 'pending_id'),
            'telephony_ivr_snapshots': ('id', 'ivr_id', 'company_id', 'closed_prompt_id', 'unconfirmed'),
            'telephony_ivr_menus': (
                'id', 'snapshot_id', 'key', 'name', 'prompt_id', 'timeout_seconds', 'attempts', 'destination_type',
                'extension_id', 'queue_id',
            ),
            'telephony_ivr_options': ('id', 'menu_id', 'digit', 'destination_type', 'extension_id', 'queue_id', 'target_menu_id'),
            'telephony_ivr_bindings': ('id', 'snapshot_id', 'number_id', 'menu_key'),
        })
        options = datasets['telephony_ivr_options']
        option_ids = column(options, rows_of(options), 'id')
        targets = column(options, rows_of(options), 'target_menu_id')
        for rows in (mine, other):
            self.assertEqual(targets[option_ids.index(rows['menu_option'].id)], rows['sub_menu'].id)
        for key in IVR_KEYS:
            ids = column(datasets[key], rows_of(datasets[key]), 'id')
            # The export covers every company of the tenant, like the other telephony datasets.
            self.assertIn(mine[key].id, ids, key)
            self.assertIn(other[key].id, ids, key)
        header = set(datasets['telephony_prompts']['header'])
        self.assertNotIn('content', header)
        self.assertFalse(header & {'revision', 'cell_revision', 'dependency_cursor', 'dependency_fingerprint', 'repair_dependencies'})
        self.assertFalse(set(datasets['telephony_ivrs']['header']) & {'revision', 'cell_revision', 'dependency_cursor', 'repair_dependencies'})
        for key in IVR_KEYS:
            for row in rows_of(datasets[key]):
                self.assertNotIn('UklGRg==', row)

    def test_no_telephony_model_is_left_not_covered_beyond_business_hours(self):
        hooks = self.env['liwan.tenant.export.hooks']
        covered = {model for dataset in datasets_by_key(self.env).values() for model in dataset['models']}
        groups = uncovered_models(self.env, covered, hooks._liwan_export_technical_models())
        not_covered = {
            item['model'] for group in groups if group['owner'] == 'liwan_telephony'
            for item in group['models'] if item['reason'] == REASON_NOT_COVERED
        }
        self.assertEqual(not_covered, BUSINESS_HOURS_MODELS)
