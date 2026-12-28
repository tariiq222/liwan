# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_api.tests.tenant_export_support import (
    assert_contribution,
    column,
    rows_of,
)

KEYS = (
    'queue_services',
    'queue_points',
    'queue_priorities',
    'queue_hours',
    'queue_settings',
    'queue_tickets',
    'queue_ticket_steps',
)


@tagged('post_install', '-at_install', 'liwan')
class TestQueueTenantExport(TransactionCase):

    def test_export_lists_services_points_priorities_hours_settings_tickets_and_steps(self):
        queue = self.env['liwan.queue.queue'].create({
            'name_ar': 'خدمة', 'name_en': 'Export service', 'public_label': 'خدمة', 'prefix': 'X',
        })
        point = self.env['liwan.queue.point'].create({'label': '7', 'queue_ids': [(6, 0, queue.ids)]})
        priority = self.env['liwan.queue.priority'].create({'name_ar': 'أولوية', 'name_en': 'Priority'})
        hours = self.env['liwan.queue.hours'].create({'weekday': 0, 'from_minute': 0, 'to_minute': 1440})
        settings = self.env['liwan.queue.settings'].create({})
        ticket = self.env['liwan.queue.service']._liwan_issue(queue, source='reception')
        datasets = assert_contribution(self, KEYS, required={
            'queue_services': ('id', 'company_id', 'name_ar', 'name_en', 'prefix'),
            'queue_points': ('id', 'company_id', 'label', 'queue_ids'),
            'queue_priorities': ('id', 'company_id', 'name_ar', 'weight'),
            'queue_hours': ('id', 'company_id', 'weekday', 'from_minute', 'to_minute'),
            'queue_settings': ('id', 'company_id', 'timezone', 'recall_limit'),
            'queue_tickets': ('id', 'company_id', 'number', 'day', 'state'),
            'queue_ticket_steps': ('id', 'ticket_id', 'queue_id', 'state', 'outcome', 'entered_at'),
        })
        for key, record in (
            ('queue_services', queue), ('queue_points', point), ('queue_priorities', priority), ('queue_hours', hours),
            ('queue_settings', settings), ('queue_tickets', ticket), ('queue_ticket_steps', ticket.step_ids),
        ):
            self.assertIn(record.id, column(datasets[key], rows_of(datasets[key]), 'id'), key)

    def test_export_never_carries_a_token_or_a_display_label(self):
        datasets = assert_contribution(self, KEYS)
        for key in KEYS:
            header = set(datasets[key]['header'])
            self.assertFalse(
                header & {'public_token', 'access_token', 'token_hash', 'pairing_code', 'pairing_secret_hash', 'display_label'},
                key,
            )

    def test_counter_link_and_device_are_technical_models(self):
        technical = self.env['liwan.tenant.export.hooks']._liwan_export_technical_models()
        self.assertEqual(technical['liwan.queue.counter'], 'runtime_state')
        self.assertEqual(technical['liwan.queue.ticket.link'], 'runtime_state')
        self.assertEqual(technical['liwan.queue.device'], 'credentials')

    def test_request_key_is_never_exported(self):
        datasets = assert_contribution(self, KEYS)
        for key in KEYS:
            self.assertNotIn('request_key', datasets[key]['header'], key)
