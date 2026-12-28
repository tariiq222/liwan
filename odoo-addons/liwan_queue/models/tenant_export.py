# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Queue datasets of the tenant export: services, service points, priority categories, hours, settings, tickets and steps.

Every dataset uses an explicit column allowlist, so the branch's public token, a ticket's access token, request key and
display label (which may name a visitor) are never exported. Devices hold only credentials; counters and ticket links
are operating state.
"""
from odoo import api, models

from odoo.addons.liwan_api.models.tenant_export_hooks import (
    REASON_CREDENTIALS,
    REASON_RUNTIME,
    model_dataset,
)

APP = 'queue'

SERVICE_FIELDS = (
    'id',
    'company_id',
    'name_ar',
    'name_en',
    'public_label',
    'prefix',
    'sequence',
    'active',
    'point_word',
    'point_word_custom_ar',
    'point_word_custom_en',
    'call_order',
    'booked_ratio',
    'window_before_minutes',
    'window_after_minutes',
    'no_show_action',
    'long_wait_minutes',
    'create_date',
    'write_date',
)
POINT_FIELDS = (
    'id',
    'company_id',
    'label',
    'queue_ids',
    'operator_id',
    'opened_at',
    'active',
    'create_date',
    'write_date',
)
PRIORITY_FIELDS = (
    'id',
    'company_id',
    'name_ar',
    'name_en',
    'weight',
    'kiosk_selectable',
    'active',
    'create_date',
    'write_date',
)
HOURS_FIELDS = (
    'id',
    'company_id',
    'queue_id',
    'weekday',
    'from_minute',
    'to_minute',
    'create_date',
    'write_date',
)
SETTINGS_FIELDS = (
    'id',
    'company_id',
    'revision',
    'timezone',
    'default_point_word',
    'point_word_custom_ar',
    'point_word_custom_en',
    'recall_limit',
    'transfer_position',
    'closing_policy',
    'numbering_reset',
    'numbering_reset_from',
    'display_identity',
    'show_estimated_wait',
    'kiosk_walk_in',
    'mobile_issuing',
    'announcement_language',
    'ticket_heading_ar',
    'ticket_heading_en',
    'ticket_footer_ar',
    'ticket_footer_en',
    'ticket_paper',
    'ticket_output',
    'create_date',
    'write_date',
)
TICKET_FIELDS = (
    'id',
    'company_id',
    'number',
    'day',
    'priority_class',
    'priority_id',
    'source',
    'state',
    'create_date',
    'write_date',
)
STEP_FIELDS = (
    'id',
    'ticket_id',
    'company_id',
    'queue_id',
    'state',
    'outcome',
    'entered_at',
    'queued_at',
    'sent_back',
    'called_at',
    'call_count',
    'called_by_id',
    'point_id',
    'destination_label',
    'started_at',
    'left_at',
    'auto_closed',
    'create_date',
    'write_date',
)


class LiwanQueueTenantExport(models.AbstractModel):
    _inherit = 'liwan.tenant.export.hooks'

    @api.model
    def _liwan_export_datasets(self):
        return [
            *super()._liwan_export_datasets(),
            model_dataset(self.env, APP, 'queue_services', 'Queue services', 'liwan.queue.queue', fields=SERVICE_FIELDS),
            model_dataset(self.env, APP, 'queue_points', 'Service points', 'liwan.queue.point', fields=POINT_FIELDS),
            model_dataset(
                self.env, APP, 'queue_priorities', 'Priority categories', 'liwan.queue.priority', fields=PRIORITY_FIELDS,
            ),
            model_dataset(self.env, APP, 'queue_hours', 'Issuing hours', 'liwan.queue.hours', fields=HOURS_FIELDS),
            model_dataset(self.env, APP, 'queue_settings', 'Settings', 'liwan.queue.settings', fields=SETTINGS_FIELDS),
            model_dataset(self.env, APP, 'queue_tickets', 'Tickets', 'liwan.queue.ticket', fields=TICKET_FIELDS),
            model_dataset(
                self.env, APP, 'queue_ticket_steps', 'Ticket steps', 'liwan.queue.ticket.step', fields=STEP_FIELDS,
            ),
        ]

    @api.model
    def _liwan_export_technical_models(self):
        return {
            **super()._liwan_export_technical_models(),
            'liwan.queue.counter': REASON_RUNTIME,
            'liwan.queue.ticket.link': REASON_RUNTIME,
            'liwan.queue.device': REASON_CREDENTIALS,
        }
