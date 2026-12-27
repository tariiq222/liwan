# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Single-customer authority of an authenticated helpdesk key.

R9: ir.rule's extension hooks are required because stock evaluates user with an empty context and caches domains
by company only (odoo/addons/base/models/ir_rule.py:38,76,141). Reading the immutable authentication decision here
keeps JSON-supplied context from granting access, and adding only the derived non-secret company/customer pair to
the cache separates keys without caching key values or key state. Revoked/rotated keys never receive an OK decision.
Covered by IntakeSharedCustomerTest, including forged contexts and two bindings in one company.
"""
from odoo import models

from .key_scopes import SCOPE
from odoo.addons.liwan_integrations_sa.models.constants import INTEGRATION_USER
from odoo.addons.liwan_integrations_sa.models.ir_http import (
    AUTH_CONTEXT,
    OK,
    IntegrationAuth,
)


def customer_binding(auth, *, uid, machine_uid, company_ids):
    """A genuine authenticated decision grants one customer in one working company; other input grants nothing."""
    if (
        isinstance(auth, IntegrationAuth) and auth.outcome == OK and auth.scope == SCOPE
        and uid == machine_uid and tuple(company_ids) == (auth.company_id,) and auth.customer_id > 0
    ):
        return auth.company_id, auth.customer_id
    return 0, 0


class LiwanHelpdeskIntegrationRule(models.Model):
    _inherit = 'ir.rule'

    def _liwan_helpdesk_customer_binding(self):
        auth = self.env.context.get(AUTH_CONTEXT)
        if not isinstance(auth, IntegrationAuth) or auth.outcome != OK or auth.scope != SCOPE:
            return 0, 0
        return customer_binding(
            auth, uid=self.env.uid,
            machine_uid=self.env['ir.model.data']._xmlid_to_res_id(INTEGRATION_USER),
            company_ids=self.env.companies.ids,
        )

    def _eval_context(self):
        context = super()._eval_context()
        _company, customer = self._liwan_helpdesk_customer_binding()
        return {**context, 'liwan_helpdesk_key_customer_id': customer}

    def _compute_domain_context_values(self):
        yield from super()._compute_domain_context_values()
        yield self._liwan_helpdesk_customer_binding()
