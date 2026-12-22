# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command, api, fields, models
from odoo.exceptions import AccessError

from .approval_control import lock, lock_documents
from .credit_limit import (
    CREDIT_LIMIT_MODES,
    CREDIT_OPEN_CHEQUES,
    credit_limit_mode_for,
    default_credit_limit,
)
from .payment_reminder import (
    DEFAULT_OFFSETS,
    ENABLED_KEY,
    OFFSETS_KEY,
    reminder_changes,
    replace_steps,
    stored_offsets,
)
from .posting_policy import invalid, validate_patch
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_finance.models.posting_gate import locked_through

SETUP_READ = 'finance.setup.read'
SETUP_MANAGE = 'finance.setup.manage'
# The optional sections of Finance and whether each is open for a company that never chose: the sections that already
# existed stay open, the ones whose features do not exist yet stay closed. ZATCA has no switch.
MODULE_DEFAULTS = {
    'assets': True, 'budgets': True, 'analytic': True, 'multi_currency': True,
    'recurring': False, 'cheques': False, 'approvals': False,
}
MODULE_KEYS = tuple(MODULE_DEFAULTS)
# What a bank statement import does with lines dated inside a locked period: refuse the whole file, or import the
# lines of the open periods and skip the locked ones.
STATEMENT_LOCKED_LINES = (
    ('refuse_file', 'Refuse the whole file'), ('import_open_lines', 'Import the open lines'),
)
# What fixed-asset depreciation does when an ordinary asset starts in a locked period: carry the missed depreciation
# forward into the first open depreciation line, or refuse creating/editing/validating such assets.
LOCKED_DEPRECIATION = (
    ('carry_forward', 'Carry forward to first open period'), ('refuse', 'Refuse locked depreciation'),
)
# What posting a purchase document (in_invoice, in_refund, in_receipt) does when its invoice date lies in a locked
# period: keep invoice_date and post on the first open accounting date, or refuse it.
LOCKED_BILL_DATE = (
    ('first_open_period', 'Post on first open period'), ('refuse', 'Refuse locked bill date'),
)
# What the automatic matching of a bank statement does: only lines with exactly one certain open item are reconciled, or
# lines no open item settles are also matched against the reconciliation rules, each match proposed for a person to confirm.
RULES_WITH_REVIEW = 'rules_with_review'
AUTO_MATCH_SCOPE = (('certain_only', 'Certain matches only'), (RULES_WITH_REVIEW, 'Rules, each proposal reviewed'))
CHEQUES_POSTDATED = (('off', 'Current-dated cheques only'), ('on', 'Accept postdated cheques'))
# Vendor withholding on settlement of a non-resident vendor's service bill: no prompt (off), a prompt and a warning
# (suggest), or a refused settlement while a service line lacks its withholding tax (enforce).
VENDOR_WITHHOLDING = (('off', 'Off'), ('suggest', 'Suggest'), ('enforce', 'Enforce'))
PAYMENT_MODE = [('immediate', 'Immediate'), ('draft_then_post', 'Draft then post')]
BRANCH_POLICY = [('inherit_parent', 'Inherit parent'), ('own', 'Own policy')]
NO_AGE_LIMIT = -1
RECURRING_ON_LOCK = [('refuse_notify', 'Hold and notify'), ('next_open_day', 'Post on the first open date')]
AGE_KEY = 'approved_invoice_max_age_days'
CHOICES = {
    'fx_revaluation_method': ([('open_items', 'Open items'), ('account_balances', 'Account balances')], 'open_items'),
    'fx_reversal': ([('next_day', 'Reverse next day'), ('none', 'Carry forward')], 'next_day'),
    'payment_posting_mode': (PAYMENT_MODE, 'immediate'),
    'branch_policy': (BRANCH_POLICY, 'inherit_parent'),
    'statement_locked_lines': (STATEMENT_LOCKED_LINES, 'refuse_file'),
    'auto_match_scope': (AUTO_MATCH_SCOPE, 'certain_only'),
    'locked_depreciation': (LOCKED_DEPRECIATION, 'carry_forward'),
    'locked_bill_date': (LOCKED_BILL_DATE, 'first_open_period'),
    'recurring_on_lock': (RECURRING_ON_LOCK, 'refuse_notify'),
    'cheques_postdated': (CHEQUES_POSTDATED, 'off'),
    'credit_open_cheques': (CREDIT_OPEN_CHEQUES, 'count'),
    'vendor_withholding': (VENDOR_WITHHOLDING, 'suggest'),
}
CHOICE_KEYS = tuple(CHOICES)
CHOICE_DEFAULTS = {key: default for key, (_selection, default) in CHOICES.items()}
CHOICE_VALUES = {key: tuple(value for value, _label in selection) for key, (selection, _default) in CHOICES.items()}
MODULE_DISABLED = 'module_disabled'
AUDIT_ACTION = 'finance_settings_changed'


class LiwanFinanceSettings(models.Model):
    """The company's switches for the optional sections of Finance.

    One record per company, and a new branch starts with a copy of its parent's. The section is open for a company when its
    entitlement (``finance.enabled``) and its switch both hold. Switching a section off keeps its data and hides it; some
    sections refuse it while the data is still in use (``_liwan_switch_off_refusals``). The choice settings in
    ``CHOICES`` (``statement_locked_lines``, ``locked_depreciation``, ``locked_bill_date``, ``fx_revaluation_method``,
    ``fx_reversal``, ``auto_match_scope``, ``credit_open_cheques``, ``vendor_withholding``) govern future operations in locked
    periods, future revaluations, future vendor settlements and the matching of future bank statements; ``_liwan_choice_refusals`` guards disallowed transitions and
    ``_liwan_switch_auto_match_scope`` applies the one change that touches existing rules and proposals.
    ``revision`` refuses a write based on a stale read. Changed by a holder of ``finance.setup.manage`` in the working company and in its parent.
    """
    _name = 'liwan.finance.settings'
    _description = 'LiwanOS finance settings'
    _liwan_scope = 'company'
    _rec_name = 'company_id'

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade')
    revision = fields.Integer(required=True, default=1)
    fx_revaluation_method = fields.Selection(CHOICES['fx_revaluation_method'][0], required=True, default=CHOICE_DEFAULTS['fx_revaluation_method'])
    fx_reversal = fields.Selection(CHOICES['fx_reversal'][0], required=True, default=CHOICE_DEFAULTS['fx_reversal'])
    # Fixed assets and their depreciation.
    module_assets = fields.Boolean(default=MODULE_DEFAULTS['assets'])
    # Budgets and budget versus actual.
    module_budgets = fields.Boolean(default=MODULE_DEFAULTS['budgets'])
    # Analytic plans, analytic accounts and their reports.
    module_analytic = fields.Boolean(default=MODULE_DEFAULTS['analytic'])
    # Documents, accounts and journals in a currency other than the company's.
    module_multi_currency = fields.Boolean(default=MODULE_DEFAULTS['multi_currency'])
    module_recurring = fields.Boolean(default=MODULE_DEFAULTS['recurring'])
    recurring_on_lock = fields.Selection(RECURRING_ON_LOCK, required=True, default=CHOICE_DEFAULTS['recurring_on_lock'])
    module_cheques = fields.Boolean(default=MODULE_DEFAULTS['cheques'])
    # Local switch, independent of the inherited policy and accounting options.
    module_approvals = fields.Boolean(default=MODULE_DEFAULTS['approvals'])
    branch_policy = fields.Selection(BRANCH_POLICY, required=True, default='inherit_parent')
    payment_posting_mode = fields.Selection(PAYMENT_MODE, required=True, default='immediate')
    approved_invoice_max_age_days = fields.Integer(required=True, default=NO_AGE_LIMIT)
    policy_ids = fields.One2many('liwan.finance.posting.policy', 'settings_id', copy=False)
    approval_fence = fields.Integer(default=0, copy=False, readonly=True)
    fx_fence = fields.Integer(default=0, copy=False, readonly=True)
    _valid_age = models.Constraint('CHECK(approved_invoice_max_age_days >= -1)', 'Invalid age limit.')
    statement_locked_lines = fields.Selection(
        STATEMENT_LOCKED_LINES, required=True, default=CHOICE_DEFAULTS['statement_locked_lines'],
        help='What a bank statement import does with lines dated inside a locked period.',
    )
    auto_match_scope = fields.Selection(
        AUTO_MATCH_SCOPE, required=True, default=CHOICE_DEFAULTS['auto_match_scope'],
        help='Whether the automatic matching of a bank statement also proposes the reconciliation rules for review.',
    )
    locked_depreciation = fields.Selection(
        LOCKED_DEPRECIATION, required=True, default=CHOICE_DEFAULTS['locked_depreciation'],
        help='What fixed-asset depreciation does when an ordinary asset starts in a locked period.',
    )
    locked_bill_date = fields.Selection(
        LOCKED_BILL_DATE, required=True, default=CHOICE_DEFAULTS['locked_bill_date'],
        help='What posting a purchase document does when its invoice date lies in a locked period.',
    )
    cheques_postdated = fields.Selection(CHEQUES_POSTDATED, required=True, default=CHOICE_DEFAULTS['cheques_postdated'])
    # Whether a received customer cheque stays in the credit exposure until the bank collects it.
    credit_open_cheques = fields.Selection(CREDIT_OPEN_CHEQUES, required=True, default=CHOICE_DEFAULTS['credit_open_cheques'])
    vendor_withholding = fields.Selection(
        VENDOR_WITHHOLDING, required=True, default=CHOICE_DEFAULTS['vendor_withholding'],
        help='Whether settling a service bill of a non-resident vendor prompts for or requires its withholding tax.',
    )
    # Only new stored fact for customer credit limits: CE res.company.account_use_credit_limit is the switch.
    credit_limit_block = fields.Boolean(default=False, copy=False)
    credit_limit_mode = fields.Selection(CREDIT_LIMIT_MODES, compute='_compute_credit_limit_settings', store=False)
    account_default_credit_limit = fields.Float(compute='_compute_credit_limit_settings', store=False)
    # Payment reminders (models/payment_reminder.py): the switch and the reminder days relative to the due date.
    payment_reminders_enabled = fields.Boolean(default=False)
    payment_reminder_step_ids = fields.One2many('liwan.finance.payment.reminder.step', 'settings_id')

    _company_unique = models.Constraint('UNIQUE(company_id)', 'one finance settings record per company')
    _revision_positive = models.Constraint('CHECK(revision > 0)', 'the revision is a positive number')

    def _compute_credit_limit_settings(self):
        for row in self:
            company = row.company_id
            if not company:
                row.credit_limit_mode = 'off'
                row.account_default_credit_limit = 0.0
                continue
            row.credit_limit_mode = credit_limit_mode_for(company, row)
            row.account_default_credit_limit = default_credit_limit(self.env, company)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise AccessError(self.env._('Use Finance settings to change posting controls.'))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su or set(vals) & {'policy_ids', 'company_id', 'approval_fence', 'fx_fence'}:
            raise AccessError(self.env._('Use Finance settings to change posting controls.'))
        return super().write(vals)

    def _liwan_touch_approval_fence(self):
        super().write({'approval_fence': self.approval_fence + 1})

    def _liwan_touch_fx_fence(self):
        """A lock alone doesn't invalidate repeatable-read snapshots of an earlier FX run."""
        super().write({'fx_fence': self.fx_fence + 1})

    @api.model
    def _liwan_policy_chain(self, company):
        """Internal projection for a checked document or setup screen. Never return ancestor ORM data on the wire."""
        company.ensure_one()
        rows_sudo = self.sudo().with_context(active_test=False)
        chain = rows_sudo.browse()
        current = rows_sudo.env['res.company'].browse(company.id)
        while current:
            row = rows_sudo._liwan_row(current)
            if not row:
                invalid('policy')
            chain |= row
            if row.branch_policy == 'own':
                break
            current = current.parent_id
        return chain

    @api.model
    def _liwan_effective(self, company):
        return self._liwan_policy_chain(company)[-1]

    def _liwan_source_revision(self):
        # Include identity: equal revisions on different ancestors are not interchangeable.
        return (self.company_id.id << 31) + self.revision

    @api.model
    def _liwan_provision_all(self):
        if not self.env.su:
            raise AccessError(self.env._('Only the installer can provision all companies.'))
        self._liwan_provision(self.env['res.company'].with_context(active_test=False).search([], order='id'))

    @api.model
    def _liwan_row(self, company):
        return self.search([('company_id', '=', company.id)], limit=1)

    @api.model
    def _liwan_source_row(self, company):
        """The record that answers for ``company``: its own, else the closest ancestor's.

        ``res.company.create`` provisions every company (``_liwan_provision``), so the fallback answers only for a company
        whose record was removed or predates the application, and then it reads what that record would start with. A
        company the caller is not a member of is not read from its own session: it answers nothing, so the caller reads
        the defaults."""
        if not (self.env.su or company in self.env.user.company_ids):
            return self.browse()
        row = self.with_company(company)._liwan_row(company)
        if row or not company.parent_id:
            return row
        return self._liwan_source_row(company.parent_id)

    @api.model
    def _liwan_ensure(self, company):
        """The settings record of ``company``, created when missing with a copy of its parent's values (the defaults for a root).

        A missing record is the state of a company created before this application or whose record was removed; the creation
        is the caller's own, so only a manager (or the provisioning of a new company) reaches it. The parent is read from its
        own session; a caller who is not a member of it copies nothing.
        """
        row = self._liwan_row(company)
        if not row:
            row = self._liwan_create_row(company)
        self.env['liwan.finance.posting.policy']._liwan_ensure_policy_rows(row)
        return row

    @api.model
    def _liwan_create_row(self, company):
        source = self._liwan_source_row(company.parent_id) if company.parent_id else self.browse()
        values = {
            f'module_{key}': source[f'module_{key}'] if source else default for key, default in MODULE_DEFAULTS.items()
        }
        for key, default in CHOICE_DEFAULTS.items():
            values[key] = source[key] if source and key not in ('branch_policy', 'payment_posting_mode') else default
        # A new branch has no reviewer assignments yet. Validate its publication on opt-in.
        if company.parent_id:
            values['module_approvals'] = False
            if source and company.currency_id != source.company_id.currency_id:
                values['branch_policy'] = 'own'
        values[ENABLED_KEY] = bool(source and source[ENABLED_KEY])
        offsets = stored_offsets(source) if source else DEFAULT_OFFSETS
        values['payment_reminder_step_ids'] = [Command.create({'offset_days': offset}) for offset in offsets]
        return super().create([{'company_id': company.id, **values}])

    @staticmethod
    def _liwan_write_ce_credit_limit(local, *, use_credit_limit=None, default_limit=None):
        """Bounded elevated write of CE's credit-limit toggle and company default on verified ``local``."""
        local.ensure_one()
        if not local.env.su:
            raise AccessError(local.env._('Use Finance settings to change credit limit settings.'))
        company = local.company_id
        if use_credit_limit is not None:
            company.write({'account_use_credit_limit': bool(use_credit_limit)})
        if default_limit is not None:
            local.env['ir.default'].set('res.partner', 'credit_limit', float(default_limit), company_id=company.id)

    @api.model
    def _liwan_copy_parent_credit_limit(self, local, company, explicit_switch):
        """One-time copy of parent credit-limit mode and CE default onto a newly created branch."""
        parent = company.parent_id
        parent_row = self._liwan_row(parent)
        if not explicit_switch:
            parent_mode = credit_limit_mode_for(parent, parent_row)
            use_limit = parent_mode != 'off'
            block_limit = parent_mode == 'block'
            if bool(company.account_use_credit_limit) != use_limit:
                self._liwan_write_ce_credit_limit(local, use_credit_limit=use_limit)
            if bool(local.credit_limit_block) != block_limit:
                super(LiwanFinanceSettings, local).write({'credit_limit_block': block_limit})
        parent_default = default_credit_limit(self.env, parent)
        branch_default = default_credit_limit(self.env, company)
        if company.currency_id.compare_amounts(parent_default, branch_default) != 0:
            self._liwan_write_ce_credit_limit(local, default_limit=parent_default)

    @api.model
    def _liwan_provision(self, companies, *, copy_credit_limit=False, explicit_credit_company_ids=()):
        """Give every new company its record, a branch with a copy of its parent's values (the parent's own record is
        provisioned first when it is missing). ``res.company.create`` calls it for every company it creates; the
        companies of the product are created as the superuser (tenant provisioning and branch creation), so each one
        starts with its record and a branch never reads through an ancestor's record."""
        explicit = set(explicit_credit_company_ids)
        for company in companies:
            existed = bool(self._liwan_row(company))
            if company.parent_id:
                self._liwan_ensure(company.parent_id)
            local = self._liwan_ensure(company)
            if company.parent_id and copy_credit_limit and not existed:
                self._liwan_copy_parent_credit_limit(local, company, company.id in explicit)
            if company.parent_id:
                self._liwan_effective(company).policy_ids._liwan_validate_effective(local)
        if self.env.su:
            self.env['account.tax']._liwan_provision_withholding_sequences(companies)

    @api.model
    def _liwan_current(self):
        """The settings record of the working company, created when missing."""
        return self._liwan_row(self.env.company) or self._liwan_ensure(self.env.company)

    @api.model
    def _liwan_modules(self, company=None):
        """``{key: bool}`` of the switches of ``company`` (the working one by default): its own, else its parent's while it
        has no record of its own, else the defaults.

        Reads only, so a route that merely checks a section never writes."""
        row = self._liwan_source_row(company or self.env.company)
        return {key: row[f'module_{key}'] for key in MODULE_KEYS} if row else dict(MODULE_DEFAULTS)

    @api.model
    def _liwan_choice(self, key, company=None):
        """The value of choice setting ``key`` for ``company`` (the working one by default):
        its own, else its parent's while it has no record of its own, else the default. Reads only."""
        if key == 'payment_posting_mode':
            return self._liwan_effective(company or self.env.company)[key]
        row = self._liwan_source_row(company or self.env.company)
        return row[key] if row else CHOICE_DEFAULTS[key]

    @api.model
    def _liwan_choices(self, company=None):
        """``{key: value}`` of every choice setting for ``company`` (the working one by default). Reads only."""
        row = self._liwan_source_row(company or self.env.company)
        return {key: row[key] if row else default for key, default in CHOICE_DEFAULTS.items()}

    @api.model
    def _liwan_snapshot(self, company=None):
        """``(modules, choices, revision)`` as the settings screen reads them; the revision of a company
        without a record of its own is its first, the one its record is created with."""
        row = self._liwan_row(company or self.env.company)
        return self._liwan_modules(company), self._liwan_choices(company), row.revision if row else 1

    @api.model
    def _liwan_module_enabled(self, key, company=None):
        return self._liwan_modules(company)[key]

    @api.model
    def _liwan_require_module(self, key, company=None):
        """403 ``module_disabled`` unless the section ``key`` is switched on for ``company`` (the working one by default).

        A route that acts on a record passes the record's company: the working company can be a parent of a branch whose
        switch differs. The entitlement is checked by ``requires_feature``, which runs first, so a tenant without
        Finance still gets ``feature_not_included``."""
        if not self._liwan_module_enabled(key, company):
            raise LiwanAccessRule(MODULE_DISABLED, f'the {key} section is switched off', status=403, details={'module': key})

    @api.model
    def _liwan_require_currency(self, code, company=None):
        """A currency typed into an account, journal or document of ``company`` (the working one by default): a foreign
        one needs the multi-currency section of that company.

        ``None`` clears the currency and the company's own currency is not foreign, so both pass."""
        company = company or self.env.company
        if code is not None and code != company.currency_id.name:
            self._liwan_require_module('multi_currency', company)

    @api.model
    def _liwan_holds(self, capability):
        """Whether the caller holds ``capability`` in the working company itself (a grant in a branch below it is not enough)."""
        return self.env['liwan.access.service']._liwan_has_capability(self.env.user, capability, company=self.env.company)

    @api.model
    def _liwan_can_manage(self):
        """Whether the caller holds ``finance.setup.manage`` in the working company and in its parent: a branch binds
        itself to the settings of the company it belongs to, so the manager of a branch alone only reads them.

        The access service sees the working company and the companies below it, so the parent's grant is read from the
        parent's own session (``with_company``); a caller who is not a member of the parent holds nothing there."""
        company = self.env.company
        parent = company.parent_id or company
        if parent not in self.env.user.company_ids:
            return False
        access = self.env['liwan.access.service']
        return all(
            access.with_company(holder)._liwan_has_capability(self.env.user, SETUP_MANAGE, company=holder)
            for holder in (company, parent)
        )

    def _liwan_switch_off_refusals(self):
        """``{key: (code, message)}`` of the sections that cannot be switched off while their data is in use.

        Switching off keeps the data, so most sections never refuse. A running asset keeps depreciating and a foreign
        currency item keeps its currency, and a draft that already carries an asset profile or a foreign currency could
        not be saved or posted by the routes once the section is closed. An active journal or account in a foreign
        currency would stay open to new entries, so those cases refuse too."""
        self.ensure_one()
        company = self.company_id
        refusals = {}
        if self.env['account.asset'].search_count([('company_id', '=', company.id), ('state', '=', 'open')], limit=1):
            refusals['assets'] = ('assets_running', 'running assets must be closed or removed before switching assets off')
        elif self.env['account.move.line'].search_count([
            ('company_id', '=', company.id), ('parent_state', '=', 'draft'),
            ('move_id.move_type', 'in', ('in_invoice', 'in_refund')), ('asset_profile_id', '!=', False),
        ], limit=1):
            refusals['assets'] = (
                'assets_in_draft_bills', 'draft vendor bills with an asset profile must be posted or removed before switching assets off',
            )
        if self.env['account.move.line'].search_count([
            ('company_id', '=', company.id), ('parent_state', '=', 'posted'), ('reconciled', '=', False),
            ('account_id.reconcile', '=', True), ('currency_id', '!=', company.currency_id.id),
            ('amount_residual_currency', '!=', 0),
        ], limit=1):
            refusals['multi_currency'] = (
                'foreign_currency_items_open', 'open foreign currency items must be settled before switching it off',
            )
        elif self.env['account.move'].search_count([
            ('company_id', '=', company.id), ('state', '=', 'draft'), ('currency_id', '!=', company.currency_id.id),
        ], limit=1):
            refusals['multi_currency'] = (
                'foreign_currency_drafts', 'draft documents in a foreign currency must be posted or removed before switching it off',
            )
        elif self.env['account.journal'].search_count(self._liwan_foreign_currency_domain(company, 'company_id'), limit=1):
            refusals['multi_currency'] = (
                'foreign_currency_journals', 'active journals in a foreign currency must be archived or changed before switching it off',
            )
        elif self.env['account.account'].search_count(self._liwan_foreign_currency_domain(company, 'company_ids'), limit=1):
            refusals['multi_currency'] = (
                'foreign_currency_accounts', 'active accounts in a foreign currency must be archived or changed before switching it off',
            )
        deposits = self.env['account.check.deposit'].search([('company_id', '=', company.id)])
        if self.env['account.payment']._liwan_has_open_cheques(company) or any(not deposit._liwan_cleared() for deposit in deposits):
            refusals['cheques'] = ('cheques_unsettled', 'settle open cheques and deposit batches before switching cheques off')
        return refusals

    @api.model
    def _liwan_foreign_currency_domain(self, company, company_field):
        """The active records of ``company`` (through ``company_field``) that carry a currency other than the company's."""
        return [
            (company_field, 'in', [company.id]),
            ('active', '=', True), ('currency_id', '!=', False), ('currency_id', '!=', company.currency_id.id),
        ]

    def _liwan_choice_refusals(self, choices):
        """``{key: (code, message)}`` of the choice changes in ``choices`` that cannot be applied now."""
        self.ensure_one()
        company = self.company_id
        refusals = {}
        if choices.get('locked_depreciation') == 'refuse':
            drafts = self.env['account.asset'].search([
                ('company_id', '=', company.id), ('state', '=', 'draft'), ('liwan_opening_date', '=', False),
            ])

            def _locked(asset):
                day = locked_through(company, asset.profile_id.journal_id)
                return bool(day and asset.date_start and asset.date_start <= day)

            if any(_locked(asset) for asset in drafts):
                refusals['locked_depreciation'] = (
                    'assets_draft_in_locked_period',
                    'draft assets starting in a locked period must be validated, moved or deleted before switching to refuse',
                )
        if choices.get('cheques_postdated') == 'off' and self.env['account.payment']._liwan_has_open_cheques(company, postdated=True):
            refusals['cheques_postdated'] = ('postdated_cheques_open', 'settle open postdated cheques before switching postdating off')
        return refusals

    def _liwan_apply(self, revision, modules=None, choices=None, policy=None, effective_source_revision=None, confirm_own=False, credit_limit=None, reminders=None):
        self.ensure_one()
        if self.company_id != self.env.company or not self._liwan_can_manage():
            code = 'forbidden'
            raise LiwanAccessRule(code, 'Company and parent setup rights are required.', status=403)
        with self.env.cr.savepoint():
            return self._liwan_apply_locked(
                revision, modules or {}, choices or {}, policy, effective_source_revision, confirm_own, credit_limit or {},
                reminders or {},
            )

    def _liwan_apply_locked(self, revision, modules, choices, policy, effective_source_revision, confirm_own, credit_limit=None, reminders=None):
        """Write the switches ``modules`` (``{key: bool}``) and/or the choice values ``choices`` (``{key: str}``) read at
        ``revision``; the record after the write is ``self``.

        403 ``forbidden`` unless ``_liwan_can_manage``; 409 ``conflict`` on a stale read; 422 on a section that cannot be
        switched off or a choice transition refused by existing data. A refusal changes nothing and leaves no audit
        event; a write that changes nothing leaves the revision as it was.
        """
        credit_limit = credit_limit or {}
        chain = self._liwan_policy_chain(self.company_id)
        local = chain[0]
        if local.id != self.id or local.company_id != self.company_id:
            invalid('company_id')
        descendants = local.search([('company_id', 'child_of', self.company_id.id)])
        affected = descendants.filtered(lambda row: local in row._liwan_policy_chain(row.company_id))
        # Lock the incoming policy too, but compare the client's revision to the source it read.
        locked = chain | affected
        if choices.get('branch_policy') == 'inherit_parent' and self.company_id.parent_id:
            locked |= self._liwan_policy_chain(self.company_id.parent_id)
        lock(locked)
        lock(locked.policy_ids)
        lock(locked.policy_ids.process_id)
        local.company_id.invalidate_recordset(['account_use_credit_limit'])
        local.invalidate_recordset(['credit_limit_block'])
        if self.revision != revision or (effective_source_revision is not None and effective_source_revision != chain[-1]._liwan_source_revision()):
            code = 'conflict'
            raise LiwanAccessRule(code, 'the finance settings changed since they were read', status=409)
        mode = choices.get('branch_policy', self.branch_policy)
        if self.company_id.parent_id and mode == 'inherit_parent' and (policy or {'payment_posting_mode', AGE_KEY} & choices.keys()):
            invalid('branch_policy')
        if len(chain) > 1 and mode == 'own' and not confirm_own:
            invalid('confirm_own')
        if policy is not None:
            validate_patch(self.env, policy, modules.get('approvals', self.module_approvals))
        changed = {key: value for key, value in modules.items() if self[f'module_{key}'] != value}
        if choices.get('cheques_postdated') == 'on' and not modules.get('cheques', self.module_cheques):
            code = 'module_disabled'
            raise LiwanAccessRule(code, 'enable cheques before accepting postdated cheques', field='cheques_postdated', status=422)
        if changed.get('cheques') is False:
            choices = {**choices, 'cheques_postdated': 'off'}
        choices_changed = {key: value for key, value in choices.items() if self[key] != value}
        refusals = self._liwan_switch_off_refusals() if any(not value for value in changed.values()) else {}
        for key, value in changed.items():
            if not value and key in refusals:
                code, message = refusals[key]
                raise LiwanAccessRule(code, message, field=f'modules.{key}', status=422)
        choice_refusals = self._liwan_choice_refusals(choices_changed) if choices_changed else {}
        for key in choices_changed:
            if key in choice_refusals:
                code, message = choice_refusals[key]
                raise LiwanAccessRule(code, message, field=key, status=422)
        changes = {f'modules.{key}': (self[f'module_{key}'], value) for key, value in changed.items()}
        changes.update({key: (self[key], value) for key, value in choices_changed.items()})
        written = {f'module_{key}': value for key, value in changed.items()}
        ce_use = None
        ce_default = None
        if 'credit_limit_mode' in credit_limit:
            before_mode = credit_limit_mode_for(local.company_id, local)
            after_mode = credit_limit['credit_limit_mode']
            if after_mode != before_mode:
                changes['credit_limit_mode'] = (before_mode, after_mode)
                written['credit_limit_block'] = after_mode == 'block'
                if bool(local.company_id.account_use_credit_limit) != (after_mode != 'off'):
                    ce_use = after_mode != 'off'
        if 'account_default_credit_limit' in credit_limit:
            before_default = default_credit_limit(local.env, local.company_id)
            after_default = credit_limit['account_default_credit_limit']
            if local.company_id.currency_id.compare_amounts(after_default, before_default) != 0:
                changes['account_default_credit_limit'] = (before_default, after_default)
                ce_default = after_default
        reminders_changed = reminder_changes(local, reminders or {})
        changes.update(reminders_changed)
        if ENABLED_KEY in reminders_changed:
            written[ENABLED_KEY] = reminders_changed[ENABLED_KEY][1]
        if policy:
            local.policy_ids._liwan_update_policy(policy, changes)
        if not changes:
            return self
        super().write({**written, **choices_changed, 'revision': revision + 1})
        if OFFSETS_KEY in reminders_changed:
            replace_steps(local, reminders_changed[OFFSETS_KEY][1])
        if changed.get('recurring') is False:
            # The checked, locked local policy row provides access even to a setup-only manager.
            drafts = local.env['account.move'].search(local._liwan_periodic_domain(), order='id')
            lock_documents(drafts)
            for draft in drafts:
                draft._liwan_stop_schedule('section_off')
        if ce_use is not None or ce_default is not None:
            self._liwan_write_ce_credit_limit(local, use_credit_limit=ce_use, default_limit=ce_default)
            self.company_id.invalidate_recordset(['account_use_credit_limit'])
            self.invalidate_recordset(['credit_limit_block', 'credit_limit_mode', 'account_default_credit_limit'])
        if policy or 'approvals' in changed or {'payment_posting_mode', 'branch_policy'} & choices_changed.keys():
            affected._liwan_sync_controls()
        consequences = [self._liwan_switch_auto_match_scope()] if 'auto_match_scope' in choices_changed else []

        def display(key, value):
            return 'null' if value is None or (key == AGE_KEY and value == NO_AGE_LIMIT) else str(value).lower()

        outcome = [f'{key.removeprefix("modules.")}: {display(key, before)}>{display(key, after)}'
                   for key, (before, after) in changes.items()]
        self.env['liwan.finance.audit.event']._liwan_log(
            AUDIT_ACTION, self, fields_written=tuple(changes), outcome='; '.join([*outcome, *consequences]),
        )
        return self

    def _liwan_switch_auto_match_scope(self):
        """What moving ``auto_match_scope`` does to what already exists; the sentence the audit event adds.

        Towards ``rules_with_review`` every rule of the company, archived ones too, that would reconcile by itself becomes
        manual: a rule is only ever proposed for review there. Towards ``certain_only`` the rules stay (dormant) and the
        proposals still waiting for a person are removed; reconciled lines and posted entries are never touched.
        """
        self.ensure_one()
        company = self.company_id
        if self.auto_match_scope == RULES_WITH_REVIEW:
            rules = self.env['account.reconcile.model'].with_context(active_test=False).search([
                ('company_id', '=', company.id), ('trigger', '=', 'auto_reconcile'),
            ])
            rules.write({'trigger': 'manual'})
            return f'{len(rules)} reconcile rules set to manual'
        proposals = self.env['liwan.finance.bank.proposal'].search([('company_id', '=', company.id), ('state', '=', 'pending')])
        count = len(proposals)
        proposals.unlink()
        return f'{count} pending proposals removed'

    def _liwan_periodic_domain(self):
        self.ensure_one()
        return [('company_id', '=', self.company_id.id), ('state', '=', 'draft'), ('auto_post', 'not in', ('no', 'at_date'))]

    def _liwan_bound_documents(self):
        self.ensure_one()
        domain = [('company_id', '=', self.company_id.id), ('state', '=', 'draft'), ('liwan_approval_request_id', '!=', False)]
        for model in ('account.payment', 'account.move'):
            yield self.env[model].search(domain, order='id')

    def _liwan_sync_controls(self):
        for local in self:
            policies = self._liwan_effective(local.company_id).policy_ids
            policies._liwan_validate_effective(local)
            active = set(policies.filtered(lambda row: row.approval != 'off').mapped('kind')) if local.module_approvals else set()
            for documents in local._liwan_bound_documents():
                release = documents.filtered(lambda doc: doc._liwan_posting_kind().policy not in active)
                if release:
                    lock_documents(release)
                    for approval in release.liwan_approval_request_id:
                        approval._liwan_release_disabled('Approval disabled in Finance settings')
