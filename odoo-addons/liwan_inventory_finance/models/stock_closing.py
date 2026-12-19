# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The periodic stock closing of the books: the preview the route shows, its digest and the post.

The preview calls stock's own read-only ``res.company._action_close_stock_valuation`` — a private CE
method that the bridge calls and never overrides (R9). The test that the preview lines equal the posted
lines (``tests/test_closing.py``) is the alarm if that method drifts.
"""
import hashlib
import json

from odoo import fields, models

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_finance.models.posting_gate import (
    attempt,
    is_period_locked,
    require_open_period,
)


def closing_digest(lines):
    """The sha256 of the preview lines ``[(account, debit, credit)]``, so the post proves the caller reviewed
    exactly what is about to be booked."""
    payload = [[account.id, debit, credit] for account, debit, credit in lines]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


class ResCompany(models.Model):
    _inherit = 'res.company'

    def _liwan_closing_lines(self, day=None):
        """``[(account, debit, credit)]`` the closing of ``day`` (default today) would post, one row per account,
        sorted by account code. Read-only: no entry is created and nothing is written."""
        self.ensure_one()
        vals_list = self.with_context(allowed_company_ids=self.ids)._action_close_stock_valuation(at_date=day)
        balances = {}
        for vals in vals_list:
            balance = balances.setdefault(self.env['account.account'].browse(vals['account_id']), [0.0, 0.0])
            balance[0] += vals.get('debit') or 0.0
            balance[1] += vals.get('credit') or 0.0
        currency = self.currency_id
        return sorted(
            ((account, currency.round(debit), currency.round(credit)) for account, (debit, credit) in balances.items()),
            key=lambda line: line[0].code or '',
        )

    def _liwan_closing_blockers(self, day):
        """Why the closing of ``day`` cannot be posted yet; an empty list means the post may run."""
        self.ensure_one()
        last = self._get_last_closing_date()
        blockers = []
        if day > fields.Date.context_today(self):
            blockers.append('date_in_future')
        if last and day < fields.Date.to_date(last):
            blockers.append('date_before_last_closing')
        if self._liwan_stock_accounts_missing():
            blockers.append('stock_accounts_missing')
        # The elevated journal read (documented R7 case): a company's stock-journal field can name the parent's journal,
        # which the company-scoped journal rules of a branch reader hide; only the lock verdict (a boolean) leaves.
        elevated = self.sudo()
        if is_period_locked(day, elevated.account_stock_journal_id, company=elevated):
            blockers.append('period_locked')
        if not self._liwan_closing_lines(day):
            blockers.append('nothing_to_close')
        return blockers

    def _liwan_post_closing(self, day, digest):
        """Post the closing of ``day`` after ``digest`` proves the preview the caller reviewed is still the current
        one, and return ``(entry, lines)``.

        409 ``closing_changed`` when the preview moved since it was shown; 422 ``period_locked`` on ``date``; every
        other stock refusal becomes the stable 422 of finance's ``attempt``. The entry is posted inside stock's own
        action (``auto_post=True``), so a closing never leaves a draft behind.
        """
        self.ensure_one()
        self.env['liwan.access.service']._liwan_lock_company(self)
        lines = self._liwan_closing_lines(day)
        code = 'closing_changed'
        if digest != closing_digest(lines):
            raise LiwanAccessRule(
                code, 'the closing preview changed; review it and post again', field='digest', status=409,
            )
        code = 'nothing_to_close'
        if not lines:
            raise LiwanAccessRule(code, 'everything is already closed for this date', field='date', status=422)
        # The elevated journal read (documented R7 case, as in ``_liwan_closing_blockers``): the lock verdict needs the
        # stock journal, whose record a branch's closing manager may not read even in its own company's field.
        elevated = self.sudo()
        require_open_period(day, journal=elevated.account_stock_journal_id, company=elevated, field='date')
        marked = self.env['account.move']._liwan_as_posting_kind('stock_closing')
        action = attempt(
            lambda: self.with_env(marked.env).action_close_stock_valuation(at_date=day, auto_post=True),
            day=day, journal=elevated.account_stock_journal_id, company=elevated,
        )
        entry = self.env['account.move'].browse(action['res_id'])
        self.env['liwan.finance.audit.event']._liwan_log('entry_posted', entry, outcome='stock_closing', company=self)
        return entry, lines
