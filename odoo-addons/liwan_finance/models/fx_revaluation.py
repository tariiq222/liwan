# Part of Odoo. See LICENSE file for full copyright and licensing details.
from collections import defaultdict
from datetime import timedelta

from psycopg2.errors import UniqueViolation

from odoo import Command, api, fields, models
from odoo.exceptions import AccessError

from . import fx_basis as basis
from .approval_control import lock
from .finance_settings import CHOICES
from .posting_gate import is_period_locked, locked_through, require_open_period
from .setup_service import exchange_record
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_core.models.protected_write import marked

FX = 'liwan.finance.fx.revaluation'
LINE = FX + '.line'
MANAGE = ('finance.currency.manage', 'finance.entries.post')


def authorized(env):
    return env.uid in env.cr.precommit.data.get(FX, ())


def operation(env):
    return marked(env, {FX: [env.uid]})


def can_manage(company):
    env = company.env
    return all(env['liwan.access.service']._liwan_has_capability(env.user, key, company=company) for key in MANAGE)


def fence(companies):
    """A1's order: company settings before documents. Touch only the record company's own row."""
    settings = companies.env['liwan.finance.settings']
    rows = [settings._liwan_policy_chain(company)[0] for company in companies.sorted('id')]
    for row in sorted(rows, key=lambda record: record.id):
        lock(row)
        row._liwan_touch_fx_fence()


def require_manage(company):
    if not can_manage(company):
        raise AccessError(company.env._('Managing revaluations requires currency management and entry posting rights.'))
    settings = company.env['liwan.finance.settings']
    fence(company)
    settings._liwan_require_module('multi_currency', company)


class FxRevaluation(models.Model):
    _name = FX
    _description = 'Currency revaluation'
    _order = 'date desc, id desc'
    _rec_name = 'date'
    _liwan_scope = 'company'

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='restrict')
    date = fields.Date(required=True)
    state = fields.Selection([('posted', 'Posted'), ('cancelled', 'Cancelled')], required=True, default='posted')
    method = fields.Selection(CHOICES['fx_revaluation_method'][0], required=True)
    reversal = fields.Selection(CHOICES['fx_reversal'][0], required=True)
    move_id = fields.Many2one('account.move', ondelete='restrict')
    reversal_move_id = fields.Many2one('account.move', ondelete='set null')
    cancel_move_ids = fields.One2many('account.move', 'liwan_fx_revaluation_id', domain=[('liwan_fx_role', '=', 'cancellation')])
    basis_digest = fields.Char(required=True, size=64)
    rate_digest = fields.Char(required=True, size=64)
    line_ids = fields.One2many(LINE, 'run_id')
    cancelled_by_id = fields.Many2one('res.users', ondelete='restrict')
    cancel_reason = fields.Text()
    revision = fields.Integer(required=True, default=1)

    _posted_unique = models.UniqueIndex("(company_id, date) WHERE state = 'posted'", 'Only one revaluation per company and date.')

    @api.model_create_multi
    def create(self, vals_list):
        if not authorized(self.env):
            raise AccessError(self.env._('Use the revaluation action.'))
        return super().create(vals_list)

    def write(self, vals):
        if not authorized(self.env):
            raise AccessError(self.env._('Use the revaluation action.'))
        return super().write(vals)

    @api.model
    def _liwan_latest(self, company):
        return self.search([('company_id', '=', company.id), ('state', '=', 'posted')], limit=1)

    def _liwan_stale(self):
        self.ensure_one()
        if self.state != 'posted':
            return False
        data = basis.snapshot(self.company_id, self.date, self.method, self.reversal, run=self)
        return data['basis_digest'] != self.basis_digest or data['rate_digest'] != self.rate_digest

    @api.model
    def _liwan_lock_blockers(self, company, day):
        # Locks are inherited even by branches outside the setup manager's record rules.
        # Return only counts, never those branches' runs, rates, or accounting lines.
        runs = self.sudo().with_context(active_test=False).search([
            ('company_id', 'child_of', company.ids), ('state', '=', 'posted'), ('date', '<=', day),
        ])
        pending = runs.filtered(lambda r: r.reversal_move_id.state == 'draft' and r.reversal_move_id.date <= day)
        if pending:
            return [('fx_reversal_pending', 'Post pending currency reversals first.', {'count': len(pending)})]
        stale = 0
        for owner, owned in runs.grouped('company_id').items():
            floor = locked_through(owner, exchange_record(owner, 'currency_exchange_journal_id'))
            stale += sum(run._liwan_stale() for run in owned if not floor or run.date > floor)
        return [('fx_revaluation_stale', 'Recalculate stale currency revaluations first.', {'count': stale})] if stale else []

    @api.model
    def _liwan_run(self, company, day, digest):
        require_manage(company)
        method = self.env['liwan.finance.settings']._liwan_choice('fx_revaluation_method', company)
        sources = basis.source_lines(company, day, method)
        lock(sources)
        lock(self._liwan_latest(company))
        data = basis.preview(company, day, sources=sources)
        if data['blockers']:
            code, details = data['blockers'][0]
            raise ApiError(409 if code == 'fx_revaluation_exists' else 422, code, 'Revaluation cannot be posted.',
                           field=details.get('field'), details=details)
        if digest != data['basis_digest']:
            raise ApiError(409, 'fx_revaluation_changed', 'Revaluation inputs changed. Preview the date again.')
        values = {key: data[key] for key in ('date', 'method', 'reversal', 'basis_digest', 'rate_digest')}
        with operation(self.env):
            try:
                with self.env.cr.savepoint():
                    run = self.create({**values, 'company_id': company.id,
                                       'line_ids': [Command.create(row) for row in data['lines']]})
            except UniqueViolation as exc:
                raise ApiError(409, 'fx_revaluation_exists', 'The date was already revalued.') from exc
            move = run._liwan_book('revaluation', day, [(line, line.adjustment) for line in run.line_ids])
            run.move_id = move
            if run.reversal == 'next_day':
                run.reversal_move_id = run._liwan_book('reversal', day + timedelta(days=1), [
                    (line, -line.target) for line in run.line_ids
                ])
            else:
                run.line_ids.item_id._liwan_replay_releases()
            gain, loss = run.line_ids._liwan_totals()
            self.env['liwan.finance.audit.event']._liwan_log(
                'fx_revaluation_posted', run, outcome=f'{day} gain={gain} loss={loss} move={move.id or 0}',
            )
        return run

    def _liwan_can_cancel(self):
        self.ensure_one()
        company = self.company_id
        return (self.state == 'posted' and can_manage(company) and self == self._liwan_latest(company)
                and not is_period_locked(self.date, exchange_record(company, 'currency_exchange_journal_id'), company=company))

    def _liwan_cancel(self, revision, reason):
        self.ensure_one()
        company = self.company_id
        require_manage(company)
        lock(self.line_ids.item_id)
        lock(self)
        if self.revision != revision or self.state != 'posted':
            raise ApiError(409, 'conflict', 'Revaluation already changed.')
        require_open_period(self.date, exchange_record(company, 'currency_exchange_journal_id'), company=company)
        if self != self._liwan_latest(company):
            raise ApiError(422, 'fx_revaluation_later_exists', 'Cancel the latest revaluation first.')
        with operation(self.env):
            drafts = self.reversal_move_id.filtered(lambda move: move.state == 'draft')
            if drafts:
                self.reversal_move_id = False
                drafts.unlink()
            moves = self.env['account.move'].search([('liwan_fx_revaluation_id', '=', self.id), ('state', '=', 'posted')])
            for move in moves:
                self._liwan_offset(move, move.date)
            self.write({'state': 'cancelled', 'cancelled_by_id': self.env.uid, 'cancel_reason': reason, 'revision': revision + 1})
            self.line_ids.item_id._liwan_replay_releases()
            self.env['liwan.finance.audit.event']._liwan_log('fx_revaluation_cancelled', self, outcome=reason)
        return self

    def _liwan_book(self, role, day, pairs, partial=None):
        """Pair each position with its exchange result; aggregate only the gain and loss sides."""
        company = self.company_id
        amounts = defaultdict(float)
        lines = []
        for line, amount in pairs:
            if company.currency_id.is_zero(amount):
                continue
            lines.append({
                'account_id': line.account_id.id, 'partner_id': line.partner_id.id, 'date_maturity': line.date_maturity,
                'currency_id': line.currency_id.id, 'balance': amount, 'liwan_fx_line_id': line.id,
            })
            gain = amount > 0 if role == 'revaluation' else amount < 0
            account = exchange_record(
                company,
                'income_currency_exchange_account_id' if gain else 'expense_currency_exchange_account_id',
            )
            amounts[line.currency_id.id, account.id] -= amount
        for (currency_id, account_id), amount in amounts.items():
            lines.append({'account_id': account_id, 'currency_id': currency_id, 'balance': basis.money(company.currency_id, amount)})
        return self._liwan_post_lines(role, day, lines, partial)

    def _liwan_offset(self, move, day):
        # Mirror the original accounts even when setup has since changed. No reversed_entry_id:
        # CE would match by account/currency alone, including across different partners.
        lines = [{
            'account_id': aml.account_id.id, 'currency_id': aml.currency_id.id, 'partner_id': aml.partner_id.id,
            'date_maturity': aml.date_maturity, 'balance': -aml.balance, 'liwan_fx_line_id': aml.liwan_fx_line_id.id,
        } for aml in move.line_ids]
        return self._liwan_post_lines('cancellation', day, lines)

    def _liwan_post_lines(self, role, day, lines, partial=None):
        self.ensure_one()
        model = self.env['account.move'].with_company(self.company_id).with_context(liwan_posting_kind=None)
        if not lines:
            return model
        label = self.env._('Currency revaluation %(date)s', date=self.date)
        move = model.create({
            'date': day, 'ref': label, 'company_id': self.company_id.id,
            'journal_id': exchange_record(self.company_id, 'currency_exchange_journal_id').id, 'move_type': 'entry',
            'liwan_fx_role': role, 'liwan_fx_revaluation_id': self.id, 'liwan_fx_partial_id': partial.id if partial else False,
            'line_ids': [Command.create({**line, 'amount_currency': 0.0, 'analytic_distribution': False, 'name': label}) for line in lines],
        })
        move._post(soft=role == 'reversal')
        return move


class FxRevaluationLine(models.Model):
    _name = LINE
    _description = 'Currency revaluation basis'
    _liwan_scope = 'company'

    run_id = fields.Many2one(FX, required=True, index=True, ondelete='restrict')
    company_id = fields.Many2one(related='run_id.company_id', store=True, index=True)
    currency_id = fields.Many2one('res.currency', required=True, ondelete='restrict')
    account_id = fields.Many2one('account.account', required=True, ondelete='restrict')
    partner_id = fields.Many2one('res.partner', ondelete='restrict')
    item_id = fields.Many2one('account.move.line', ondelete='restrict', index='btree_not_null')
    date_maturity = fields.Date()
    residual_currency = fields.Monetary(required=True)
    company_currency_id = fields.Many2one(related='company_id.currency_id', string='Company currency')
    residual_company = fields.Monetary(currency_field='company_currency_id', required=True)
    rate = fields.Float(digits=0, required=True)
    target = fields.Monetary(currency_field='company_currency_id', required=True)
    previous = fields.Monetary(currency_field='company_currency_id', required=True)
    adjustment = fields.Monetary(currency_field='company_currency_id', required=True)

    @api.model_create_multi
    def create(self, vals_list):
        if not authorized(self.env):
            raise AccessError(self.env._('Revaluation evidence cannot be supplied.'))
        return super().create(vals_list)

    def write(self, vals):
        if not authorized(self.env):
            raise AccessError(self.env._('Revaluation evidence cannot be edited.'))
        return super().write(vals)

    def _liwan_totals(self):
        if not self:
            return 0.0, 0.0
        currency = self.company_id.currency_id
        return tuple(basis.money(currency, sum(max(0, sign * line.adjustment) for line in self)) for sign in (1, -1))
