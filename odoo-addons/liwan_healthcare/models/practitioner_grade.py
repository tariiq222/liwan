# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models


class LiwanHealthcarePractitionerGrade(models.Model):
    """One level of the tenant's practitioner grades, shared by every branch and changed only by a settings manager of the
    root company; archived, never deleted. A practitioner without a grade has an empty ``grade_id``."""
    _name = 'liwan.healthcare.practitioner.grade'
    _description = 'LiwanOS healthcare practitioner grade'
    _order = 'sequence, id'
    _liwan_scope = 'tenant'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(required=True, default=10)
    active = fields.Boolean(default=True)

    @api.model
    def _liwan_require_writer(self, names):
        if not self.env.is_superuser():
            self.env['liwan.healthcare.tenant.settings']._liwan_require_root_manager(names)

    @api.model_create_multi
    def create(self, vals_list):
        self._liwan_require_writer([name for vals in vals_list for name in vals])
        return super().create(vals_list)

    def write(self, vals):
        self._liwan_require_writer(vals)
        return super().write(vals)

    def update_field_translations(self, field_name, translations, source_lang=''):
        # Odoo stores the translations with its own UPDATE, without calling ``write``.
        self._liwan_require_writer([field_name])
        return super().update_field_translations(field_name, translations, source_lang=source_lang)
