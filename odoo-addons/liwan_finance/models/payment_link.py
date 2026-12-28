# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .posting_gate import attempt
from odoo.addons.liwan_payments.models.access_service import SYSTEM_ADMIN


class LiwanPaymentsService(models.AbstractModel):
    _inherit = 'liwan.payments.service'

    @api.model
    def _liwan_payment_path(self, document):
        """A pay link collects an invoice, so staff who cannot pay a branch invoice in a closed parent journal cannot make its
        link either (422 ``parent_journal``). The payer's own page and the links already sent are not asked."""
        if document._name == 'account.move':
            attempt(lambda: self._liwan_require_open_link(document))
        return super()._liwan_payment_path(document)

    @api.model
    def _liwan_require_open_link(self, invoice):
        """Refuse ``invoice`` in a parent journal closed to the caller, asked in the caller's own environment.

        A system administrator who makes links without invoice access gets the invoice elevated and reads no journal at all:
        the journal is open to one who is a system administrator of its company and works with it in this session.
        """
        own = invoice.with_env(self.env)
        own._liwan_require_open_journal()
        owner = invoice.company_id if own.has_access('read') else invoice.journal_id.company_id
        if owner != invoice.company_id and not (
            owner in self.env.companies
            and self.env['liwan.access.service']._liwan_has_capability(self.env.user, SYSTEM_ADMIN, company=owner)
        ):
            raise own._liwan_parent_journal_refusal(invoice.company_id)
