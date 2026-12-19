# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import datetime, time

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

VALUATION_MODES = ('periodic', 'real_time')
COST_METHODS = ('standard', 'average', 'fifo')
# The wire key of each setting and the stock company field that stores it (and the category property that follows it).
COMPANY_FIELD = {'valuation': 'inventory_valuation', 'cost_method': 'cost_method'}
COMPANY_FIELDS = tuple(COMPANY_FIELD.values())
CATEGORY_PROPERTY = {'inventory_valuation': 'property_valuation', 'cost_method': 'property_cost_method'}


class ResCompany(models.Model):
    _inherit = 'res.company'

    def _get_company_root_delegated_field_names(self):
        """The establishment values its stock one way, so every branch keeps its root's valuation and cost method.

        Base copies a delegated field from the root on ``create`` and on a root ``write`` (to the active branches), and
        ``_check_root_delegated_fields`` refuses a branch that differs.
        """
        return super()._get_company_root_delegated_field_names() + list(COMPANY_FIELDS)

    @api.constrains('inventory_period')
    def _check_inventory_period_manual(self):
        """The stock closing is posted from LiwanOS's own route, never by stock's cron (``_cron_post_stock_valuation``
        acts only on a company that is not ``manual``)."""
        if self.filtered(lambda company: company.inventory_period != 'manual'):
            raise ValidationError(self.env._('The stock closing is posted from the closing page, never on a schedule.'))

    def write(self, vals):
        result = super().write(vals)
        if vals.get('active') is True:
            self._liwan_sync_valuation_from_parent()
        return result

    def _liwan_sync_valuation_from_parent(self):
        """Give a reactivated branch its parent's valuation and cost method, on the company and on every category again.

        Base's propagation on a root ``write`` reaches the active branches only, so an archived branch keeps what it had
        when it was archived. LiwanOS reactivates a branch as the trusted operator (``liwan.tenant.profile._liwan_restore_branch``).
        """
        branches = self.filtered('parent_id')
        for branch in branches:
            differing = {field: branch.parent_id[field] for field in COMPANY_FIELDS if branch[field] != branch.parent_id[field]}
            if differing:
                branch.write(differing)
        branches._liwan_align_categories()

    def _liwan_align_categories(self):
        """Store this company's valuation and cost method on every product category, in each company of ``self``: a
        category that holds another value (or none) is written, so a product's effective method is the setting's."""
        Category = self.env['product.category']
        for company in self:
            categories = Category.with_company(company).search([])
            for field, prop in CATEGORY_PROPERTY.items():
                stale = categories.browse([category.id for category in categories if category[prop] != company[field]])
                if stale:
                    stale.write({prop: company[field]})

    def _liwan_stock_accounts_missing(self):
        """Which of the three parts real-time valuation needs are not set on this company: the stock journal, the stock
        valuation account and that account's variation account (the Saudi chart sets all three).

        The elevated read (documented R7 case): the variation account lives on the root company while a branch's closing
        reader holds no ``account.account`` read there; only the three ids leave, never an account record.
        """
        self.ensure_one()
        elevated = self.sudo()
        valuation_account = elevated.account_stock_valuation_id
        parts = (
            ('stock_journal', elevated.account_stock_journal_id),
            ('stock_valuation_account', valuation_account),
            ('stock_variation_account', valuation_account.account_stock_variation_id),
        )
        return [name for name, part in parts if not part]

    def _liwan_write_valuation(self, values):
        """Write ``values`` (the stock company fields ``inventory_valuation`` and ``cost_method``) on this root company and
        make every active branch and every product category follow, for a holder of both settings capabilities.

        The elevated place of the valuation settings (documented R7 case): the base ``res.company`` write guard and the
        ``product.category`` write ACL block a settings manager. It checks the capabilities itself, acts on the root only,
        refuses ``real_time`` while the stock accounts are not set (422 ``stock_accounts_missing``) and logs the audit event
        in the caller's own environment.
        """
        self.ensure_one()
        if not values or set(values) - set(COMPANY_FIELDS):
            raise ValueError(f'_liwan_write_valuation writes only {COMPANY_FIELDS}, not {sorted(values)}')
        root = self.env['liwan.entitlement.service']._liwan_profile().root_company_id
        if self != root or not self.env['liwan.inventory.settings']._liwan_can_manage_valuation():
            raise AccessError(self.env._('Only a manager of the root company writes the stock valuation.'))
        elevated = self.sudo()
        missing = elevated._liwan_stock_accounts_missing() if values.get('inventory_valuation') == 'real_time' else []
        if missing:
            code = 'stock_accounts_missing'
            raise LiwanAccessRule(
                code, 'set the stock journal and accounts first', field='valuation', status=422, details={'missing': missing},
            )
        elevated.write(values)
        elevated.search([('id', 'child_of', self.id)])._liwan_align_categories()
        self.env['liwan.finance.audit.event']._liwan_log(
            'company_written', self, fields_written=sorted(values), company=self.env.company,
        )

    def _liwan_stock_closing_gaps(self, day):
        """``{company_id: lines}``: how many lines the stock closing of ``day`` would post, for this company and every
        active branch under it.

        The elevated read of the stock closing (documented R7 case): the company fence of ``liwan_core`` hides a branch's
        stock and entries from a manager of the root, who still needs to know the books are closed before a switch or a
        year-end lock. Only counts leave. The valuation is stock's own read-only ``_action_close_stock_valuation``.
        """
        self.ensure_one()
        until = None if day >= fields.Date.context_today(self) else datetime.combine(day, time.max)
        gaps = {}
        for company in self.sudo().search([('id', 'child_of', self.id)]):
            lines = company.with_context(allowed_company_ids=company.ids)._action_close_stock_valuation(until)
            gaps[company.id] = len(lines)
        return gaps
