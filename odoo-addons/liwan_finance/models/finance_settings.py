# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models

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
CHOICES = {
    'statement_locked_lines': (STATEMENT_LOCKED_LINES, 'refuse_file'),
    'locked_depreciation': (LOCKED_DEPRECIATION, 'carry_forward'),
    'locked_bill_date': (LOCKED_BILL_DATE, 'first_open_period'),
}
CHOICE_KEYS = tuple(CHOICES)
CHOICE_DEFAULTS = {key: default for key, (_selection, default) in CHOICES.items()}
CHOICE_VALUES = {key: tuple(value for value, _label in selection) for key, (selection, _default) in CHOICES.items()}
MODULE_DISABLED = 'module_disabled'
AUDIT_ACTION = 'finance_settings_changed'


class LiwanFinanceSettings(models.Model):
    """The company's switches for the optional sections of Finance.

    One record per company, and a new branch starts with a copy of its parent's. The section is open for a company when its
    entitlement (``finance.enabled``) and its switch both hold. Switching a section off keeps its data and hides it; two
    sections refuse it while the data is still in use (``_liwan_switch_off_refusals``). The choice settings in
    ``CHOICES`` (``statement_locked_lines``, ``locked_depreciation``, ``locked_bill_date``) govern future operations in
    locked periods; ``_liwan_choice_refusals`` guards disallowed transitions. ``revision`` refuses a write based on a
    stale read. Changed by a holder of ``finance.setup.manage`` in the working company and in its parent.
    """
    _name = 'liwan.finance.settings'
    _description = 'LiwanOS finance settings'
    _liwan_scope = 'company'
    _rec_name = 'company_id'

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade')
    revision = fields.Integer(required=True, default=1)
    # Fixed assets and their depreciation.
    module_assets = fields.Boolean(default=MODULE_DEFAULTS['assets'])
    # Budgets and budget versus actual.
    module_budgets = fields.Boolean(default=MODULE_DEFAULTS['budgets'])
    # Analytic plans, analytic accounts and their reports.
    module_analytic = fields.Boolean(default=MODULE_DEFAULTS['analytic'])
    # Documents, accounts and journals in a currency other than the company's.
    module_multi_currency = fields.Boolean(default=MODULE_DEFAULTS['multi_currency'])
    # Recurring documents. Stored now; the section arrives with its own part.
    module_recurring = fields.Boolean(default=MODULE_DEFAULTS['recurring'])
    # Cheques. Stored now; the section arrives with its own part.
    module_cheques = fields.Boolean(default=MODULE_DEFAULTS['cheques'])
    # Approval of documents before posting. Stored now; the section arrives with its own part.
    module_approvals = fields.Boolean(default=MODULE_DEFAULTS['approvals'])
    statement_locked_lines = fields.Selection(
        STATEMENT_LOCKED_LINES, required=True, default=CHOICE_DEFAULTS['statement_locked_lines'],
        help='What a bank statement import does with lines dated inside a locked period.',
    )
    locked_depreciation = fields.Selection(
        LOCKED_DEPRECIATION, required=True, default=CHOICE_DEFAULTS['locked_depreciation'],
        help='What fixed-asset depreciation does when an ordinary asset starts in a locked period.',
    )
    locked_bill_date = fields.Selection(
        LOCKED_BILL_DATE, required=True, default=CHOICE_DEFAULTS['locked_bill_date'],
        help='What posting a purchase document does when its invoice date lies in a locked period.',
    )

    _company_unique = models.Constraint('UNIQUE(company_id)', 'one finance settings record per company')
    _revision_positive = models.Constraint('CHECK(revision > 0)', 'the revision is a positive number')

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
        if row:
            return row
        source = self._liwan_source_row(company.parent_id) if company.parent_id else self.browse()
        values = {
            f'module_{key}': source[f'module_{key}'] if source else default for key, default in MODULE_DEFAULTS.items()
        }
        for key, default in CHOICE_DEFAULTS.items():
            values[key] = source[key] if source else default
        return self.create({'company_id': company.id, **values})

    @api.model
    def _liwan_provision(self, companies):
        """Give every new company its record, a branch with a copy of its parent's values (the parent's own record is
        provisioned first when it is missing). ``res.company.create`` calls it for every company it creates; the
        companies of the product are created as the superuser (tenant provisioning and branch creation), so each one
        starts with its record and a branch never reads through an ancestor's record."""
        for company in companies:
            if company.parent_id:
                self._liwan_ensure(company.parent_id)
            self._liwan_ensure(company)

    @api.model
    def _liwan_current(self):
        """The settings record of the working company, created when missing."""
        return self._liwan_ensure(self.env.company)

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
        return refusals

    def _liwan_apply(self, revision, modules=None, choices=None):
        """Write the switches ``modules`` (``{key: bool}``) and/or the choice values ``choices`` (``{key: str}``) read at
        ``revision``; the record after the write is ``self``.

        403 ``forbidden`` unless ``_liwan_can_manage``; 409 ``conflict`` on a stale read; 422 on a section that cannot be
        switched off or a choice transition refused by existing data. A refusal changes nothing and leaves no audit
        event; a write that changes nothing leaves the revision as it was.
        """
        self.ensure_one()
        if not self._liwan_can_manage():
            code = 'forbidden'
            raise LiwanAccessRule(code, 'the finance settings belong to the managers of the company and its parent', status=403)
        if self.revision != revision:
            code = 'conflict'
            raise LiwanAccessRule(code, 'the finance settings changed since they were read', status=409)
        changed = {key: value for key, value in (modules or {}).items() if self[f'module_{key}'] != value}
        choices_changed = {key: value for key, value in (choices or {}).items() if self[key] != value}
        if not changed and not choices_changed:
            return self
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
        before = {key: self[f'module_{key}'] for key in changed}
        written = {f'module_{key}': value for key, value in changed.items()}
        outcome = [f'{key}: {str(before[key]).lower()}>{str(value).lower()}' for key, value in changed.items()]
        fields_written = [f'modules.{key}' for key in changed]
        for key, value in choices_changed.items():
            outcome.append(f'{key}: {self[key]}>{value}')
            fields_written.append(key)
            written[key] = value
        self.write({**written, 'revision': revision + 1})
        self.env['liwan.finance.audit.event']._liwan_log(
            AUDIT_ACTION, self, fields_written=tuple(fields_written), outcome='; '.join(outcome),
        )
        return self
