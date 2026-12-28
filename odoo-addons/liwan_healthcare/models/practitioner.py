# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models

from .access_service import SETTINGS_MANAGE
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

KINDS = (
    'physician', 'dentist', 'psychologist', 'social_worker', 'nurse', 'therapist', 'pharmacist', 'technician',
)


class LiwanHealthcarePractitioner(models.Model):
    """A person who treats the patients of one company, with an account or, for a visitor, with a name only. Every clinical
    reference points here; archived, never deleted."""
    _name = 'liwan.healthcare.practitioner'
    _description = 'LiwanOS healthcare practitioner'
    _rec_names_search = ('account_name', 'name')
    _liwan_scope = 'company'

    company_id = fields.Many2one(
        'res.company', required=True, index=True, ondelete='restrict', default=lambda self: self.env.company,
    )
    user_id = fields.Many2one('res.users', index='btree_not_null', ondelete='restrict')
    # What a search by name matches. A non-stored related field is read and searched elevated (``related_sudo``), on the
    # practitioners the caller sees: through ``user_id`` the search would miss those whose account the record rules hide from
    # the caller (``rule_access_users_company``), although their names are shown.
    account_name = fields.Char(string='Account name', related='user_id.name')
    # Only for a practitioner without an account: the account carries the name of the others.
    name = fields.Char()
    kind = fields.Selection([(kind, kind) for kind in KINDS], required=True)
    specialty_id = fields.Many2one('liwan.healthcare.specialty', index='btree_not_null', ondelete='restrict')
    license_number = fields.Char()
    license_expires_on = fields.Date()
    supervisor_id = fields.Many2one('liwan.healthcare.practitioner', index='btree_not_null', ondelete='restrict')
    grade_id = fields.Many2one('liwan.healthcare.practitioner.grade', index='btree_not_null', ondelete='restrict')
    active = fields.Boolean(default=True)

    _account_or_name = models.Constraint(
        "CHECK(num_nonnulls(user_id, name) = 1 AND btrim(name) IS DISTINCT FROM '')",
        'a practitioner has either an account or a name of its own',
    )
    # Archived practitioners included: an account comes back through its archived record.
    _account_unique = models.UniqueIndex(
        '(company_id, user_id) WHERE user_id IS NOT NULL', 'an account has one practitioner in a company',
    )

    @api.depends('user_id.name', 'name')
    def _compute_display_name(self):
        for practitioner in self:
            practitioner.display_name = practitioner.user_id.name or practitioner.name

    # Apart from the other links: an account that left the company since does not stop a change of the specialty.
    @api.constrains('company_id', 'user_id')
    def _check_account(self):
        for practitioner in self:
            if practitioner.user_id and practitioner.company_id not in practitioner.user_id.company_ids:
                code = 'invalid'
                raise LiwanAccessRule(code, 'the account is not a member of this company', field='user_id')

    @api.constrains('company_id', 'specialty_id', 'supervisor_id')
    def _check_links(self):
        code = 'invalid'
        for practitioner in self:
            for name in ('specialty_id', 'supervisor_id'):
                linked = practitioner[name]
                if linked and linked.company_id != practitioner.company_id:
                    raise LiwanAccessRule(code, 'the record belongs to another company', field=name)
        if self._has_cycle('supervisor_id'):
            raise LiwanAccessRule(code, 'a practitioner does not supervise itself, directly or not', field='supervisor_id')

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.is_superuser():
            self.env['liwan.access.service']._liwan_require_capability(SETTINGS_MANAGE)
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.is_superuser():
            self.env['liwan.access.service']._liwan_require_capability(SETTINGS_MANAGE)
            # The record rule is checked before the write only, so it does not stop a move into another company.
            if 'company_id' in vals:
                code = 'forbidden'
                raise LiwanAccessRule(code, 'a practitioner stays in its company', field='company_id', status=403)
        return super().write(vals)
