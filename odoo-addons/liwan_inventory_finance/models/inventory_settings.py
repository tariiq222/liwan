# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import datetime, time, timedelta

from odoo import api, fields, models

from .res_company import COMPANY_FIELD, COST_METHODS, VALUATION_MODES
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_finance.models.finance_settings import SETUP_MANAGE
from odoo.addons.liwan_finance.models.posting_gate import locked_through
from odoo.addons.liwan_inventory.serializers.settings import choice_parser

FINANCE = 'finance.enabled'
INVENTORY = 'inventory.enabled'
# The stock a switch of valuation or cost method puts at stake: quantity held, and valued moves still inside an open period.
ON_HAND = [('quantity', '!=', 0), ('product_id.is_storable', '=', True), ('location_id.usage', '=', 'internal')]
VALUED_MOVE = ['|', ('is_in', '=', True), ('is_out', '=', True), ('product_id.is_storable', '=', True)]


class LiwanInventorySettings(models.Model):
    """What the finance bridge adds to the tenant's Inventory policy: how stock is valued and costed.

    Not stored here: the root company's ``inventory_valuation`` and ``cost_method`` are the one source of truth, copied to
    every branch and every product category (``res.company._liwan_write_valuation``).
    """
    _inherit = 'liwan.inventory.settings'

    @api.model
    def _liwan_can_manage_valuation(self):
        """Whether the caller holds ``inventory.settings.manage`` and ``finance.setup.manage`` in the working company and in
        the root company: the valuation binds every branch and the books."""
        root = self.env['liwan.entitlement.service']._liwan_profile().root_company_id
        access = self.env['liwan.access.service']
        return self._liwan_can_manage() and all(
            access._liwan_has_capability(self.env.user, SETUP_MANAGE, company=company) for company in (self.env.company, root)
        )

    @api.model
    def _liwan_patch_parsers(self):
        parsers = {'valuation': choice_parser('valuation', VALUATION_MODES), 'cost_method': choice_parser('cost_method', COST_METHODS)}
        return {**super()._liwan_patch_parsers(), **{key: self._liwan_require_finance(parse) for key, parse in parsers.items()}}

    @api.model
    def _liwan_require_finance(self, parse):
        """``parse`` as a settings parser: the value is checked, and a tenant without Finance cannot set it."""
        def parser(value):
            checked = parse(value)
            self.env['liwan.entitlement.service'].require(FINANCE)
            return checked
        return parser

    def _liwan_wire_extras(self):
        extras = super()._liwan_wire_extras()
        service = self.env['liwan.entitlement.service']
        if not (service._liwan_feature_read(FINANCE) and service._liwan_feature_read(INVENTORY)):
            return extras
        company = self.env.company
        return {
            **extras, 'valuation': company.inventory_valuation, 'cost_method': company.cost_method,
            'can_manage_valuation': self._liwan_can_manage_valuation(),
        }

    def _liwan_preset_extras(self):
        """Services and contracting count and value at the standard cost at the closing; trading books real-time at the average
        cost; import and distribution books real-time at the first-in cost. A caller who may not write the valuation gets
        presets without these keys, so every preset they read is one they can apply."""
        presets = super()._liwan_preset_extras()
        if not self._liwan_can_manage_valuation():
            return presets
        choices = {
            'services': ('periodic', 'standard'), 'trading': ('real_time', 'average'),
            'contracting': ('periodic', 'standard'), 'import_distribution': ('real_time', 'fifo'),
        }
        return {
            **presets,
            **{sector: {**presets.get(sector, {}), 'valuation': valuation, 'cost_method': method}
               for sector, (valuation, method) in choices.items()},
        }

    def _liwan_apply(self, values, revision):
        """The valuation keys are written with the rest, in one transaction, after Inventory's own checks.

        403 ``forbidden`` unless ``_liwan_can_manage_valuation``; 422 ``valuation_in_use`` and 422 ``stock_accounts_missing``
        (see ``_liwan_refuse_switch_in_use`` and ``res.company._liwan_write_valuation``). A refusal changes nothing.
        """
        own = {COMPANY_FIELD[key]: value for key, value in values.items() if key in COMPANY_FIELD}
        rest = {key: value for key, value in values.items() if key not in COMPANY_FIELD}
        if own and not self._liwan_can_manage_valuation():
            code = 'forbidden'
            raise LiwanAccessRule(code, 'the valuation belongs to the managers of the root company', status=403)
        super()._liwan_apply(rest, revision)
        root = self.env['liwan.entitlement.service']._liwan_profile().root_company_id
        changed = {field: value for field, value in own.items() if root[field] != value}
        if changed:
            self._liwan_refuse_switch_in_use(root, self._liwan_valuation_in_use_counts(root), next(key for key, field in COMPANY_FIELD.items() if field in changed))
            # The profile answers in an elevated environment; the write runs on the caller's own record of the root.
            self.env['res.company'].browse(root.id)._liwan_write_valuation(changed)

    def _liwan_valuation_in_use_counts(self, root):
        """``{stock_on_hand, open_period_moves}`` over the whole tenant: what a switch of valuation or cost method puts
        at stake. Counts only, so a branch the caller cannot read is never named. The valuation state route reads the
        same numbers."""
        on_hand = self._liwan_count_everywhere('stock.quant', ON_HAND)
        domain = list(VALUED_MOVE)
        locked = locked_through(root, self.env['account.journal'])
        if locked:
            domain.append(('date', '>=', datetime.combine(locked + timedelta(days=1), time.min)))
        return {'stock_on_hand': on_hand, 'open_period_moves': self._liwan_count_everywhere('stock.move', domain)}

    def _liwan_refuse_switch_in_use(self, root, counts, key):
        """422 ``valuation_in_use`` on ``key`` while stock is held or valued moves sit in an open period and a company's
        books are not closed to today (the closing preview of some company still has lines). ``details`` are counts only,
        over every company of the tenant, so a branch the caller cannot read is never named."""
        if not (counts['stock_on_hand'] or counts['open_period_moves']):
            return
        unclosed = sum(1 for lines in root._liwan_stock_closing_gaps(fields.Date.context_today(self)).values() if lines)
        if unclosed:
            code = 'valuation_in_use'
            raise LiwanAccessRule(
                code, 'post the stock closing before changing how stock is valued', field=key, status=422,
                details={
                    'stock_on_hand': counts['stock_on_hand'], 'open_period_moves': counts['open_period_moves'],
                    'unclosed_companies': unclosed, 'next_step': 'stock_closing',
                },
            )
