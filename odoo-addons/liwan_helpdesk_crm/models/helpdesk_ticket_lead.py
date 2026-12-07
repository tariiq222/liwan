# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class HelpdeskTicketLead(models.Model):
    _inherit = 'helpdesk.ticket'

    # The engine holds no ``check_company`` field of its own, so the flag is switched on here for the one field below:
    # Odoo enforces ``check_company`` on create and write only under ``_check_company_auto``.
    _check_company_auto = True

    # The opportunity a ticket belongs to (an after-sales issue of a sold deal). Archiving the opportunity keeps
    # the link; deleting it clears the field rather than the ticket. Only the bridge's route writes it, and
    # ``check_company`` refuses an opportunity of another company, so the link never crosses companies.
    liwan_lead_id = fields.Many2one(
        'crm.lead', string='Opportunity', ondelete='set null', index='btree_not_null', copy=False,
        check_company=True,
    )
