# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.fields import Domain

from .access_service import BOOKINGS_MANAGE, BOOKINGS_WRITE

BOOKINGS_READ = 'appointments.bookings.read'


class LiwanAppointmentsIrRule(models.Model):
    _inherit = 'ir.rule'

    @api.model
    def _liwan_fresh_company_domain(self, model_name, mode):
        domain = super()._liwan_fresh_company_domain(model_name, mode)
        if model_name != 'resource.booking' or self.env.su or self.env.user.has_group('base.group_system'):
            return domain
        # ``resource.booking`` owns no ``company_id`` column (its company lives on ``type_id.company_id``), so the
        # generic fence in ``liwan_core`` skips it and the global capability-group union would let a user who holds
        # ``appointments.bookings.write`` in Company A read/write Company B's bookings when B is in allowed_company_ids.
        service = self.env['liwan.access.service']
        if mode == 'read':
            read_companies = service._liwan_operation_capability_company_ids(BOOKINGS_READ)
            write_companies = service._liwan_operation_capability_company_ids(BOOKINGS_WRITE)
            own = (
                Domain('partner_ids', 'child_of', self.env.user.partner_id.ids)
                | Domain('message_partner_ids', 'child_of', self.env.user.partner_id.ids)
                | Domain('combination_id.resource_ids.user_id', 'in', self.env.user.ids)
            )
            return domain & (
                Domain('type_id.company_id', 'in', write_companies)
                | (Domain('type_id.company_id', 'in', read_companies) & own)
            )
        if mode in ('write', 'create'):
            write_companies = service._liwan_operation_capability_company_ids(BOOKINGS_WRITE)
            return domain & Domain('type_id.company_id', 'in', write_companies)
        if mode == 'unlink':
            manage_companies = service._liwan_operation_capability_company_ids(BOOKINGS_MANAGE)
            return domain & Domain('type_id.company_id', 'in', manage_companies)
        return domain
