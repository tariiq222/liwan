# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Appointments datasets of the tenant export: booking types, schedules, combinations, bookings, reasons and settings.

Every dataset uses an explicit column allowlist so public booking access tokens and requester national IDs are never
exported.
"""
from odoo import api, models

from odoo.addons.liwan_api.models.tenant_export_hooks import (
    REASON_RUNTIME,
    model_dataset,
)

APP = 'appointments'

TYPE_FIELDS = (
    'id',
    'name',
    'company_id',
    'active',
    'duration',
    'slot_duration',
    'combination_assignment',
    'resource_calendar_id',
    'inherits_company_deadline',
    'own_deadline_hours',
    'location',
    'videocall_location',
    'requester_advice',
    'liwan_online_payment',
    'liwan_deposit_percent',
    'create_date',
    'write_date',
)
COMBINATION_FIELDS = (
    'id',
    'name',
    'company_id',
    'active',
    'forced_calendar_id',
    'resource_ids',
    'create_date',
    'write_date',
)
TYPE_COMBINATION_FIELDS = (
    'id',
    'type_id',
    'combination_id',
    'sequence',
    'create_date',
    'write_date',
)
SCHEDULE_FIELDS = (
    'id',
    'name',
    'company_id',
    'active',
    'tz',
    'schedule_type',
    'hours_per_day',
    'hours_per_week',
    'two_weeks_calendar',
    'create_date',
    'write_date',
)
SCHEDULE_SLOT_FIELDS = (
    'id',
    'calendar_id',
    'name',
    'dayofweek',
    'hour_from',
    'hour_to',
    'duration_hours',
    'day_period',
    'week_type',
    'sequence',
    'create_date',
    'write_date',
)
BOOKING_FIELDS = (
    'id',
    'liwan_reference',
    'name',
    'type_id',
    'state',
    'start',
    'stop',
    'duration',
    'combination_id',
    'combination_auto_assign',
    'user_id',
    'partner_ids',
    'location',
    'videocall_location',
    'liwan_attendance',
    'liwan_walk_in',
    'liwan_visit_reason_id',
    'liwan_cancel_reason_id',
    'description',
    'active',
    'create_date',
    'write_date',
)
REASON_FIELDS = (
    'id',
    'company_id',
    'kind',
    'name',
    'sequence',
    'active',
    'create_date',
    'write_date',
)
SETTINGS_FIELDS = (
    'id',
    'company_id',
    'sector_preset',
    'reference_prefix',
    'default_slot_minutes',
    'min_notice_hours',
    'horizon_days',
    'modification_deadline_hours',
    'requester_confirmation',
    'phone_field',
    'email_field',
    'national_id_field',
    'notes_field',
    'attendance_tracking',
    'auto_no_show',
    'no_show_grace_minutes',
    'walk_in_allowed',
    'visit_reason_field',
    'cancel_reason_required',
    'link_valid_days_after_end',
    'revision',
    'create_date',
    'write_date',
)


class LiwanAppointmentsTenantExport(models.AbstractModel):
    _inherit = 'liwan.tenant.export.hooks'

    @api.model
    def _liwan_export_datasets(self):
        return [
            *super()._liwan_export_datasets(),
            model_dataset(
                self.env, APP, 'appointment_types', 'Appointment types', 'resource.booking.type',
                fields=TYPE_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'appointment_combinations', 'Resource combinations', 'resource.booking.combination',
                fields=COMBINATION_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'appointment_type_combinations', 'Type combinations', 'resource.booking.type.combination.rel',
                fields=TYPE_COMBINATION_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'appointment_schedules', 'Availability schedules', 'resource.calendar',
                fields=SCHEDULE_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'appointment_schedule_slots', 'Schedule slots', 'resource.calendar.attendance',
                fields=SCHEDULE_SLOT_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'appointment_bookings', 'Bookings', 'resource.booking',
                fields=BOOKING_FIELDS, attachments=True,
            ),
            model_dataset(
                self.env, APP, 'appointment_reasons', 'Visit & cancel reasons', 'liwan.appointment.reason',
                fields=REASON_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'appointment_settings', 'Settings', 'liwan.appointment.settings',
                fields=SETTINGS_FIELDS,
            ),
        ]

    @api.model
    def _liwan_export_technical_models(self):
        return {
            **super()._liwan_export_technical_models(),
            'liwan.appointment.resource.guard': REASON_RUNTIME,
        }
