# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models

from .access_service import (
    LINE_WRITE_PERMISSIONS,
    ORDERS_MANAGE,
    READ,
    WRITE_PERMISSIONS,
)


class ResUsers(models.Model):
    _inherit = 'res.users'

    # Read by the record rules of security/purchase_rules.xml. Capability groups are the union over all the user's
    # companies, so each rule scopes every company by one of these instead. Not stored: the rule domain is cached, and
    # a capability change clears that cache, so the next request computes them afresh.
    # The companies where this user reads purchase orders.
    liwan_purchase_read_company_ids = fields.Many2many('res.company', compute='_compute_liwan_purchase_company_ids')
    # The companies where this user acts on an order (buys, receives or approves), so writes it.
    liwan_purchase_write_company_ids = fields.Many2many('res.company', compute='_compute_liwan_purchase_company_ids')
    # The companies where this user buys or receives, so writes the lines of an order (an approver does not).
    liwan_purchase_line_write_company_ids = fields.Many2many('res.company', compute='_compute_liwan_purchase_company_ids')
    # The companies where this user buys, so creates and deletes an order.
    liwan_purchase_manage_company_ids = fields.Many2many('res.company', compute='_compute_liwan_purchase_company_ids')

    def _compute_liwan_purchase_company_ids(self):
        service = self.env['liwan.access.service']
        for user in self:
            keys = {company: service._liwan_capability_keys(user, company=company) for company in user.company_ids}
            user.liwan_purchase_read_company_ids = user.company_ids.filtered(lambda company, keys=keys: READ in keys[company])
            user.liwan_purchase_write_company_ids = user.company_ids.filtered(
                lambda company, keys=keys: keys[company] & WRITE_PERMISSIONS,
            )
            user.liwan_purchase_line_write_company_ids = user.company_ids.filtered(
                lambda company, keys=keys: keys[company] & LINE_WRITE_PERMISSIONS,
            )
            user.liwan_purchase_manage_company_ids = user.company_ids.filtered(
                lambda company, keys=keys: ORDERS_MANAGE in keys[company],
            )
