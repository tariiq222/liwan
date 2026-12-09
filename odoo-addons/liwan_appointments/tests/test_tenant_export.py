# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_api.tests.tenant_export_support import (
    assert_contribution,
    column,
    rows_of,
)

KEYS = (
    'appointment_types',
    'appointment_combinations',
    'appointment_type_combinations',
    'appointment_schedules',
    'appointment_schedule_slots',
    'appointment_bookings',
    'appointment_reasons',
    'appointment_settings',
)


@tagged('post_install', '-at_install', 'liwan')
class TestAppointmentsTenantExport(TransactionCase):

    def test_appointment_types_schedules_and_bookings_are_exported(self):
        branch = self.env['res.company'].create({'name': 'Export Appointments branch'})
        calendar = self.env['resource.calendar'].create({'name': 'Export Schedule', 'company_id': branch.id})
        booking_type = self.env['resource.booking.type'].with_company(branch).create({
            'name': 'Export Consultation',
            'company_id': branch.id,
            'duration': 0.5,
            'slot_duration': 0.5,
            'resource_calendar_id': calendar.id,
        })
        resource = self.env['resource.resource'].create({'name': 'Export Room', 'company_id': branch.id})
        combination = self.env['resource.booking.combination'].with_company(branch).create({
            'company_id': branch.id,
            'resource_ids': [(6, 0, [resource.id])],
        })
        type_combination = self.env['resource.booking.type.combination.rel'].create({
            'type_id': booking_type.id,
            'combination_id': combination.id,
            'sequence': 1,
        })
        reason = self.env['liwan.appointment.reason'].create({
            'company_id': branch.id,
            'kind': 'visit',
            'name': 'Export Visit Reason',
        })
        booking = self.env['resource.booking'].with_company(branch).create({
            'type_id': booking_type.id,
            'liwan_visit_reason_id': reason.id,
        })
        datasets = assert_contribution(self, KEYS, required={
            'appointment_types': ('id', 'name', 'company_id', 'duration', 'slot_duration'),
            'appointment_combinations': ('id', 'name', 'company_id', 'resource_ids'),
            'appointment_type_combinations': ('id', 'type_id', 'combination_id', 'sequence'),
            'appointment_schedules': ('id', 'name', 'company_id', 'tz'),
            'appointment_schedule_slots': ('id', 'calendar_id', 'dayofweek', 'hour_from', 'hour_to'),
            'appointment_bookings': ('id', 'liwan_reference', 'type_id', 'state', 'start', 'stop'),
            'appointment_reasons': ('id', 'company_id', 'kind', 'name'),
            'appointment_settings': ('id', 'company_id', 'sector_preset', 'reference_prefix'),
        })
        self.assertIn(booking_type.id, column(datasets['appointment_types'], rows_of(datasets['appointment_types']), 'id'))
        self.assertIn(
            combination.id,
            column(datasets['appointment_combinations'], rows_of(datasets['appointment_combinations']), 'id'),
        )
        self.assertIn(
            type_combination.id,
            column(datasets['appointment_type_combinations'], rows_of(datasets['appointment_type_combinations']), 'id'),
        )
        self.assertIn(calendar.id, column(datasets['appointment_schedules'], rows_of(datasets['appointment_schedules']), 'id'))
        self.assertIn(reason.id, column(datasets['appointment_reasons'], rows_of(datasets['appointment_reasons']), 'id'))
        self.assertIn(booking.id, column(datasets['appointment_bookings'], rows_of(datasets['appointment_bookings']), 'id'))
        self.assertTrue(datasets['appointment_bookings']['files'])

    def test_booking_tokens_and_national_ids_are_never_exported(self):
        datasets = assert_contribution(self, KEYS)
        booking_header = set(datasets['appointment_bookings']['header'])
        self.assertNotIn('access_token', booking_header)
        self.assertNotIn('liwan_requester_national_id', booking_header)
        technical = self.env['liwan.tenant.export.hooks']._liwan_export_technical_models()
        self.assertEqual(technical['liwan.appointment.resource.guard'], 'runtime_state')
