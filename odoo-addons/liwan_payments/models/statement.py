# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import ValidationError

SECRET_PURPOSE = 'liwan_payments.statement'


class LiwanPaymentsStatement(models.Model):
    """The secret link of one customer's statement portal in one root company.

    A row is the link: issuing creates it, rotating replaces its token and revoking deletes it. The token is stored
    encrypted, because staff copy the link again later; ``liwan.payments.service`` reads and compares it. Whoever holds the
    link sees the invoices, payments and saved cards of ``partner_id`` in the company and its active branches, nothing else.
    """

    _name = 'liwan.payments.statement'
    _description = 'LiwanOS customer statement link'
    _inherit = 'liwan.sealed.mixin'
    _liwan_scope = 'company'
    _liwan_sealed_fields = {'token_enc': SECRET_PURPOSE}

    partner_id = fields.Many2one('res.partner', required=True, ondelete='cascade')
    company_id = fields.Many2one('res.company', required=True, ondelete='cascade', index=True)
    token_enc = fields.Char(required=True, copy=False)
    issued_at = fields.Datetime(required=True)

    _customer_unique = models.Constraint('UNIQUE(partner_id, company_id)', 'a customer has one statement link per company')

    @api.constrains('partner_id', 'company_id')
    def _check_owner(self):
        """A statement belongs to a customer itself, not to a contact of it, and to a root company, not to a branch."""
        for statement in self:
            if statement.partner_id != statement.partner_id.commercial_partner_id:
                raise ValidationError(self.env._("A contact of a customer has no statement of its own."))
            if statement.company_id != statement.company_id.root_id:
                raise ValidationError(self.env._("A statement belongs to the root company."))
