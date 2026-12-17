# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import ValidationError

from .finance_settings import RULES_WITH_REVIEW
from .safe_regex import MAX_REGEX_LINES, check


class AccountReconcileModel(models.Model):
    """The reconciliation rules of LiwanOS: a rule is only ever proposed for a person to confirm.

    Stock lets a rule reconcile a statement line by itself (``trigger='auto_reconcile'``). A company that matches with
    review (``auto_match_scope``) never holds such a rule: it is refused here whichever way it is written, and the switch
    of the setting turns the existing ones into manual rules.
    """
    _inherit = 'account.reconcile.model'

    def _liwan_refuse_automatic(self, companies):
        """Refuse an automatic trigger in a company that matches with review."""
        settings = self.env['liwan.finance.settings']
        for company in companies:
            if settings._liwan_choice('auto_match_scope', company) == RULES_WITH_REVIEW:
                raise ValidationError(self.env._('Reconciliation rules require manual review in this company.'))

    @api.model_create_multi
    def create(self, vals_list):
        automatic = [vals for vals in vals_list if vals.get('trigger') == 'auto_reconcile']
        if automatic:
            self._liwan_refuse_automatic(
                self.env['res.company'].browse({vals.get('company_id') or self.env.company.id for vals in automatic}),
            )
        return super().create(vals_list)

    def write(self, vals):
        if vals.get('trigger') == 'auto_reconcile':
            self._liwan_refuse_automatic(self.company_id)
        return super().write(vals)

    def action_set_auto_reconcile(self):
        self._liwan_refuse_automatic(self.company_id)
        return super().action_set_auto_reconcile()

    def _liwan_is_configured(self):
        """Whether the rule can propose: every counterpart line names its account (the rules stock seeds name none), at most
        ``MAX_REGEX_LINES`` of them read an amount from the label, and every pattern it holds is inside the bounded subset
        of ``safe_regex``, so a stored pattern that is not is never run."""
        self.ensure_one()
        if not (self.line_ids and all(line.account_id for line in self.line_ids)):
            return False
        patterns = [line.amount_string for line in self.line_ids if line.amount_type == 'regex']
        if len(patterns) > MAX_REGEX_LINES:
            return False
        if self.match_label == 'match_regex':
            patterns.append(self.match_label_param or '')
        return not any(check(pattern) for pattern in patterns)
