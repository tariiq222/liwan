# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models

from .access_service import SETTINGS_MANAGE
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

# When a purchase order needs approval before the buyer may confirm it: never, always, or above ``order_threshold``.
ORDER_APPROVAL_MODES = ('off', 'always', 'above_threshold')
# How goods are received. The one-step receipt on the order is the only mode; receiving into stock adds its own value.
RECEIPT_MODES = ('manual',)
MAX_THRESHOLD = 1_000_000_000_000


class LiwanPurchaseSettings(models.Model):
    """The tenant's Purchasing policy: when an order needs approval and how goods are received.

    One record per tenant database, changed only by a holder of ``purchase.settings.manage`` in the working company and
    in the root company. ``revision`` refuses a write based on a stale read, and a write that changes nothing keeps it.
    """
    _name = 'liwan.purchase.settings'
    _description = 'LiwanOS Purchasing settings'
    # Every branch reads the same policy.
    _liwan_scope = 'tenant'
    _liwan_approval_fields = frozenset({'order_approval', 'order_threshold'})

    # Read when the buyer confirms: a request already pending stays decidable after the mode is switched off.
    order_approval = fields.Selection([(mode, mode) for mode in ORDER_APPROVAL_MODES], required=True, default='off')
    # In the root company currency: under ``above_threshold`` an order whose total (converted) exceeds it needs approval.
    order_threshold = fields.Float(required=True, default=0.0)
    receipt_mode = fields.Selection([(mode, mode) for mode in RECEIPT_MODES], required=True, default='manual')
    revision = fields.Integer(required=True, default=1)

    _revision_positive = models.Constraint('CHECK(revision > 0)', 'the revision is a positive number')
    _order_threshold_range = models.Constraint('CHECK(order_threshold >= 0)', 'the approval threshold is zero or more')

    @api.model
    def _liwan_current(self):
        """The tenant's settings record, installed with the defaults by ``data/purchase_settings.xml``."""
        return self.env.ref('liwan_purchase.purchase_settings')

    @api.model
    def _liwan_can_manage(self):
        """Whether the caller holds ``purchase.settings.manage`` in the working company and in the root company: the
        settings bind every branch, so the manager of one branch only reads them.

        Each grant is read in the company's own session: a branch's session knows nothing of the root."""
        root = self.env['liwan.entitlement.service']._liwan_profile().root_company_id
        access = self.env['liwan.access.service']
        if root.id not in access._liwan_membership_company_ids():
            return False
        return all(
            access.with_company(company)._liwan_has_capability(self.env.user, SETTINGS_MANAGE, company=company)
            for company in (self.env.company, root)
        )

    def _liwan_currency(self):
        """The currency of ``order_threshold``: the root company's."""
        self.ensure_one()
        return self.env['liwan.entitlement.service']._liwan_profile().root_company_id.currency_id

    def _liwan_effective_receipt_mode(self):
        """The receipt mode in force. The chosen mode is always in force here; the application that adds a mode whose
        engine can be missing overrides this with ``super()``."""
        self.ensure_one()
        return self.receipt_mode

    def _liwan_approval_wire(self):
        """``{process: {id, name} | None, ready, blocked_companies}``: the approval process the gate uses in the working
        company, whether it can decide now, and the companies whose orders it cannot (None for a caller who does not manage
        them all). None here: ``models/purchase_settings_approval.py`` overrides this."""
        self.ensure_one()
        return {'process': None, 'ready': False, 'blocked_companies': None}

    @api.model
    def _liwan_patch_parsers(self):
        """The keys a settings write accepts beyond Purchasing's own, as ``{key: parser}``: none here; the bridges that
        follow (bills, matching) add theirs with ``super()``. A parser takes the raw value and returns the checked one
        or raises ``LiwanAccessRule``."""
        return {}

    def _liwan_wire_extras(self):
        """The settings the wire shape carries beyond Purchasing's own, as ``{key: value}``: none here; a bridge adds
        its own with ``super()``."""
        self.ensure_one()
        return {}

    def _liwan_preset_extras(self):
        """The values the sector presets (``models/purchase_presets.py``) hold beyond Purchasing's own, as
        ``{preset: {key: value}}``: none here; a bridge adds its own with ``super()``. Each key is one the settings may
        not carry, so a tenant that does not carry it never sees the value."""
        self.ensure_one()
        return {}

    def _liwan_validate_changes(self, changes):
        """Refuse a write of ``changes`` (``{key: value}``, only what differs from the stored values) before it is
        made: nothing here; the approval process refuses an approval mode while a company has no published process, and a
        bridge refuses what its own keys need, with ``super()``."""
        self.ensure_one()

    def _liwan_apply(self, values, revision):
        """Write ``values`` read at ``revision``.

        403 ``forbidden`` unless ``_liwan_can_manage``; 409 ``conflict`` on a stale read; whatever
        ``_liwan_validate_changes`` refuses. A refusal changes nothing. A write whose values are all the stored ones
        changes nothing, the revision included.
        """
        self.ensure_one()
        if not self._liwan_can_manage():
            code = 'forbidden'
            raise LiwanAccessRule(code, 'the Purchasing settings belong to the managers of the root company', status=403)
        if self.revision != revision:
            code = 'conflict'
            raise LiwanAccessRule(code, 'the Purchasing settings changed since they were read', status=409)
        changes = {key: value for key, value in values.items() if self[key] != value}
        if not changes:
            return
        self._liwan_validate_changes(changes)
        self.write({**changes, 'revision': revision + 1})
