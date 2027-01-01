# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models

from .presets import PRESETS


class LiwanInboxAppliedPreset(models.Model):
    """A sector preset whose items were created for a company: applying it again never re-creates them."""
    _name = 'liwan.inbox.applied.preset'
    _description = 'Customer Messages applied sector preset'
    _order = 'key'
    _liwan_scope = 'company'

    settings_id = fields.Many2one('liwan.inbox.settings', required=True, index=True, ondelete='cascade')
    company_id = fields.Many2one(related='settings_id.company_id', store=True, index=True)
    key = fields.Selection([(key, key.replace('_', ' ').title()) for key in PRESETS], required=True)
    # The automatic messages and the menu rules too: false while every application lacked the automation module or right.
    # Null only in a row older than the column, which is how the 19.0.1.38.0 migration tells it from a new one.
    automation_created = fields.Boolean(readonly=True, default=False)

    _settings_key_unique = models.Constraint('UNIQUE(settings_id, key)', 'A preset is applied once.')
