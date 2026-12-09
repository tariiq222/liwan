# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.fields import Domain

from .sale_order import ERASE_GROUP, PRIVACY_ORDER_MARKER
from odoo.addons.liwan_customers.models.access_service import CUSTOMERS_ERASE


class LiwanPaymentsCustomersIrRule(models.Model):
    _inherit = 'ir.rule'

    @api.model
    def _liwan_non_erase_sale_write_companies(self):
        """Company IDs where the current user holds ``sale.order`` write ACL independent of ``customers.erase``."""
        service = self.env['liwan.access.service']
        candidates = service._liwan_scoped_company_ids()
        if not candidates:
            return []
        access = self.env['ir.model.access']._get_access_groups('sale.order', 'write')
        definitions = self.env['res.groups']._get_group_definitions()
        erase_group = self.env.ref(ERASE_GROUP, raise_if_not_found=False)
        erase_id = erase_group.id if erase_group else None
        self.env.cr.execute('SELECT key, group_xmlid FROM liwan_access_permission')
        group_by_key = {
            key: self.env.ref(xmlid, raise_if_not_found=False).id
            for key, xmlid in self.env.cr.fetchall()
            if self.env.ref(xmlid, raise_if_not_found=False)
        }
        internal = self.env.ref('base.group_user').id
        managed, main_company_id = service._liwan_identity_management_state(self.env.user)
        allowed = []
        for company in self.env['res.company'].browse(candidates):
            groups = [
                group_by_key[key]
                for key in (service._liwan_capability_keys(company=company) - {CUSTOMERS_ERASE})
                if group_by_key.get(key)
            ]
            projected = set(definitions.get_superset_ids(groups)) | set(groups)
            if company == self.env.company:
                projected.add(internal)
                if not managed and company.id == main_company_id:
                    projected.update(self.env.user._get_group_ids())
            if erase_id is not None:
                projected.discard(erase_id)
            if access.matches(projected):
                allowed.append(company.id)
        return allowed

    @api.model
    def _liwan_non_erase_sale_order_write_domains(self):
        """Active non-privacy-erase group-rule write domains on ``sale.order`` for the current user.

        Returns a list of ``Domain`` objects matching Odoo's OR-ed group-rule semantics: an empty list means no
        group-level write rule restricts this user (for example ``account.group_account_invoice`` without a salesman
        group), so the caller keeps ``Domain.TRUE`` within their non-erase write companies. Applications that add
        their own ``sale.order`` write rules extend this hook through ``super()``.
        """
        parent = getattr(super(), '_liwan_non_erase_sale_order_write_domains', None)
        domains = list(parent()) if parent else []
        user = self.env.user
        if user.has_group('sales_team.group_sale_salesman_all_leads'):
            domains.append(Domain.TRUE)
        elif user.has_group('sales_team.group_sale_salesman'):
            domains.append(Domain('user_id', '=', user.id) | Domain('user_id', '=', False))
        if user.has_group('base.group_portal'):
            domains.append(Domain('partner_id', 'child_of', [user.commercial_partner_id.id]))
        return domains

    @api.model
    def _liwan_fresh_company_domain(self, model_name, mode):
        domain = super()._liwan_fresh_company_domain(model_name, mode)
        if (
            model_name != 'sale.order'
            or mode != 'write'
            or self.env.su
            or self.env.user.has_group('base.group_system')
            or not self.env.user.has_group(ERASE_GROUP)
        ):
            return domain
        # Inside a marked PDPL erase, restrict write access strictly to the marked order IDs in companies where the
        # caller actually holds ``customers.erase``. Outside a marked erase, strip the widening from
        # ``rule_sale_order_privacy_erase`` and ``access_sale_order_customers_erase`` completely.
        marked_ids = self.env.cr.precommit.data.get(PRIVACY_ORDER_MARKER)
        if marked_ids:
            erase_companies = self.env['liwan.access.service']._liwan_operation_capability_company_ids(CUSTOMERS_ERASE)
            return domain & Domain('id', 'in', list(marked_ids)) & Domain('company_id', 'in', erase_companies)
        companies = self._liwan_non_erase_sale_write_companies()
        if not companies:
            return Domain.FALSE
        domains = self._liwan_non_erase_sale_order_write_domains()
        rule_domain = Domain.OR(domains) if domains else Domain.TRUE
        return domain & Domain('company_id', 'in', companies) & rule_domain
