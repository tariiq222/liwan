# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Which company may book to an account."""
from odoo import models


class AccountAccount(models.Model):
    _inherit = 'account.account'

    def _liwan_usable_by(self, company):
        """Whether ``company`` may book to every account of ``self``: its own accounts and those of the chart it shares with
        its ancestors. Decided by a search, because a branch user reads no ancestor in ``company_ids``."""
        usable = self.with_context(active_test=False).search_count([('id', 'in', self.ids), *self._check_company_domain(company)])
        return usable == len(self)
