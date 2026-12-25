# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError
from odoo.tools import str2bool

from .access_service import SETTINGS_MANAGE
from .refund_policy import (
    COMPANY_POLICIES,
    DEFAULT_AMOUNTS,
    DEFAULT_POLICY,
    REFUND_AMOUNTS,
)
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

# Inclusive (min, max) minutes an unpaid online order may hold what it sells; the CHECK and the API parser read it.
EXPIRY_RANGE = (5, 1440)
DEFAULT_EXPIRY_MINUTES = 60
# What a customer finds behind a statement link, and the values of a root company without a settings row.
DEFAULT_STATEMENT_OPTIONS = {'statement_portal': True, 'statement_cards': False}
# Stock parameters, one value per database. Invoicing a paid order is a tenant setting (D4, on by default);
# asynchronous customer emails are fixed: the confirmation email renders a PDF, which must never run inside
# payment post-processing (spike F7).
AUTOMATIC_INVOICE = 'sale.automatic_invoice'
ASYNC_EMAILS = 'sale.async_emails'


def set_sale_parameters(env):
    """Install defaults of the stock sale parameters the orders section relies on (the stock records are noupdate).

    ``env`` is the superuser's: the install hook's or a migration's.
    """
    parameters = env['ir.config_parameter']
    parameters.set_param(ASYNC_EMAILS, 'True')
    parameters.set_param(AUTOMATIC_INVOICE, 'True')


class LiwanPaymentsSettings(models.Model):
    """The payments settings of one company. Without a row the declared defaults apply (revision 0)."""

    _name = 'liwan.payments.settings'
    _description = 'LiwanOS payments settings'
    _liwan_scope = 'company'

    company_id = fields.Many2one('res.company', required=True, ondelete='cascade', index=True)
    unpaid_order_expiry_minutes = fields.Integer(required=True, default=DEFAULT_EXPIRY_MINUTES)
    # The refund rules of the company's products that keep the company default (refund_policy.py).
    refund_policy = fields.Selection(COMPANY_POLICIES, required=True, default=DEFAULT_POLICY)
    refund_amounts = fields.Selection(REFUND_AMOUNTS, required=True, default=DEFAULT_AMOUNTS)
    # Whether a system administrator without access to the company's invoices may still create their payment links.
    system_admin_links = fields.Boolean(required=True, default=False)
    # The statement portal of the customers (root company row only, ``_liwan_statement_options``): whether the links open,
    # and whether a customer may save a new card there.
    statement_portal = fields.Boolean(required=True, default=DEFAULT_STATEMENT_OPTIONS['statement_portal'])
    statement_cards = fields.Boolean(required=True, default=DEFAULT_STATEMENT_OPTIONS['statement_cards'])
    revision = fields.Integer(required=True, default=1)

    _company_unique = models.Constraint('UNIQUE(company_id)', 'a company has one payments settings record')
    _revision_positive = models.Constraint('CHECK(revision > 0)', 'a saved revision must be positive')
    _expiry_range = models.Constraint(
        'CHECK(unpaid_order_expiry_minutes BETWEEN %d AND %d)' % EXPIRY_RANGE,
        'unpaid_order_expiry_minutes must be between %d and %d' % EXPIRY_RANGE,
    )

    @api.model
    def _liwan_for(self, company):
        return self.search([('company_id', '=', company.id)], limit=1)

    @api.model
    def _liwan_expiry(self, company):
        """How long an unpaid online order of ``company`` holds what it sells."""
        row = self._liwan_for(company)
        return timedelta(minutes=row.unpaid_order_expiry_minutes if row else DEFAULT_EXPIRY_MINUTES)

    @api.model
    def _liwan_system_admin_links(self, company):
        """Whether a system administrator may create pay links for the invoices of ``company`` without invoice access."""
        row = self._liwan_for(company)
        return row.system_admin_links if row else False

    @api.model
    def _liwan_statement_options(self, company):
        """``{'statement_portal': bool, 'statement_cards': bool}`` of the root company of ``company``.

        Read by the server when it decides, and shown in the settings of every branch; no capability is needed to know
        them. A visitor, a links manager and the settings manager of a branch cannot read the root's row, so these two
        booleans of this addon's own table are read directly.
        """
        names = tuple(DEFAULT_STATEMENT_OPTIONS)
        self.flush_model(['company_id', *names])
        self.env.cr.execute(
            'SELECT statement_portal, statement_cards FROM liwan_payments_settings WHERE company_id = %s', [company.root_id.id],
        )
        row = self.env.cr.fetchone()
        return dict(zip(names, row, strict=True)) if row else dict(DEFAULT_STATEMENT_OPTIONS)

    @api.model
    def _liwan_refund_defaults(self, company):
        """The refund rules of ``company``'s products that keep the company default."""
        row = self._liwan_for(company)
        return {
            'refund_policy': row.refund_policy if row else DEFAULT_POLICY,
            'refund_amounts': row.refund_amounts if row else DEFAULT_AMOUNTS,
        }

    @api.model
    def _liwan_require_tenant_manager(self):
        """Invoicing a paid order is one value for the whole tenant: only a settings manager of its root company sets it."""
        root = self.env['liwan.entitlement.service']._liwan_profile().root_company_id
        if not self.env['liwan.access.service']._liwan_has_capability(self.env.user, SETTINGS_MANAGE, company=root):
            raise AccessError(self.env._('forbidden'))

    @api.model
    def _liwan_tenant_env(self):
        """The elevated environment of what is one for the whole tenant: the one whitelisted stock parameter, which is
        system-only, and whether any company is registered for VAT."""
        return self.sudo().env

    @api.model
    def _liwan_invoices_when_paid(self):
        """Whether stock invoices and posts a paid online order at once (one value for the whole tenant).

        Read by the server when it decides; no capability is needed to know it.
        """
        return str2bool(self._liwan_tenant_env()['ir.config_parameter'].get_param(AUTOMATIC_INVOICE, 'False'))

    @api.model
    def _liwan_set_invoice_when_paid(self, value):
        """Set the tenant's choice, after the capability check. It cannot be switched off while a company is registered for VAT:
        an advance the company received owes a tax invoice."""
        self._liwan_require_tenant_manager()
        if not value and self._liwan_tenant_env()['res.company'].search_count([('liwan_vat_registered', '=', True)], limit=1):
            code = 'invoice_when_paid_required'
            raise LiwanAccessRule(
                code, self.env._("A company registered for VAT invoices every online payment it receives."), field='invoice_when_paid',
            )
        self._liwan_write_invoice_when_paid(value)

    @api.model
    def _liwan_write_invoice_when_paid(self, value):
        self._liwan_tenant_env()['ir.config_parameter'].set_param(AUTOMATIC_INVOICE, 'True' if value else 'False')
