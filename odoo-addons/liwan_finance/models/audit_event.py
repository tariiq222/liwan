# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import AccessError


class LiwanFinanceAuditEvent(models.Model):
    """The immutable audit trail of the elevated and irreversible finance actions.

    One row per action: who (``create_uid``), when (``create_date``), which company and record, the names
    of the fields written (never values, amounts or secrets) and the outcome. The exceptions are the
    accounting lock dates (``lock_date_changed``, ``hard_lock_set``): they are not sensitive, and what a lock
    was moved from and to is the point of the record, so their outcome is ``<old>><new>`` (a day, or empty
    for no lock), one row per changed field. The second exception is the finance settings
    (``finance_settings_changed``): a switch is not sensitive and the change is the record, so ``fields_written`` names the
    switches changed (``modules.<key>``) and the outcome is ``<key>: <old>><new>`` for each, one row per write. The third
    exception is a validated-asset correction (``asset_corrected``) and line reversal (``asset_line_reversed``):
    accounting estimate and asset metadata changes carry no secrets, and the before/after values
    (``<field>: <old>><new>``) and reversed line dates (``line <id> (<date>)><reversal_date>``) are the audit record.
    Rows are created by ``_liwan_log`` in the caller's own environment (the ACL grants create to the capability groups
    that perform the actions, no ``sudo()``) and can never be changed or deleted.
    """
    _name = 'liwan.finance.audit.event'
    _description = 'LiwanOS finance audit event'
    _liwan_scope = 'company'
    _order = 'id desc'
    _liwan_support_audit_event = True

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade')
    action = fields.Selection([
        ('schedule_set', 'Schedule set'), ('schedule_cleared', 'Schedule stopped'),
        ('scheduled_posted', 'Scheduled document posted'), ('recurring_held', 'Scheduled document held'),
        ('recurring_redated', 'Scheduled posting date changed'),
        ('recurring_skipped', 'Scheduled occurrence skipped'),
        ('entry_template_created', 'Entry template created'), ('entry_template_changed', 'Entry template changed'),
        ('entry_template_deleted', 'Entry template deleted'),
        ('account_created', 'Account created'),
        ('account_changed', 'Account changed'),
        ('account_archived', 'Account archived'),
        ('account_unarchived', 'Account unarchived'),
        ('bank_statement_auto_reconciled', 'Bank statement auto-reconciled'),
        ('bank_statement_changed', 'Bank statement changed'),
        ('bank_statement_deleted', 'Bank statement deleted'),
        ('bank_line_unreconciled', 'Bank line unreconciled'),
        ('bank_proposal_confirmed', 'Bank reconciliation proposal confirmed'),
        ('bank_proposal_rejected', 'Bank reconciliation proposal rejected'),
        ('bank_proposals_batch_confirmed', 'Bank reconciliation proposals confirmed together'),
        ('reconcile_model_created', 'Reconciliation rule created'),
        ('reconcile_model_changed', 'Reconciliation rule changed'),
        ('reconcile_model_archived', 'Reconciliation rule archived'),
        ('reconcile_model_unarchived', 'Reconciliation rule unarchived'),
        ('zakat_adjustment_added', 'Zakat adjustment added'),
        ('zakat_adjustment_removed', 'Zakat adjustment removed'),
        ('zakat_reviewed', 'Zakat computation reviewed'),
        ('asset_profile_created', 'Asset profile created'),
        ('asset_profile_changed', 'Asset profile changed'),
        ('asset_profile_archived', 'Asset profile archived'),
        ('asset_profile_unarchived', 'Asset profile unarchived'),
        ('asset_changed', 'Asset changed'),
        ('asset_deleted', 'Asset deleted'),
        ('asset_disposed', 'Asset disposed of'),
        ('bank_statement_imported', 'Bank statement imported'),
        ('invoice_created', 'Invoice created'),
        ('invoice_changed', 'Invoice changed'),
        ('invoice_deleted', 'Invoice deleted'),
        ('invoice_debit_note_created', 'Invoice debit note created'),
        ('invoice_credit_note_created', 'Invoice credit note created'),
        ('invoice_posted', 'Invoice posted'),
        ('invoice_cancelled', 'Invoice cancelled'),
        ('invoice_reset_to_draft', 'Invoice reset to draft'),
        ('invoice_sent', 'Invoice sent to the customer'),
        ('entry_created', 'Journal entry created'),
        ('entry_changed', 'Journal entry changed'),
        ('entry_deleted', 'Journal entry deleted'),
        ('entry_posted', 'Journal entry posted'),
        ('entry_reset_to_draft', 'Journal entry reset to draft'),
        ('entry_unreconciled', 'Journal entry unreconciled'),
        ('payment_created', 'Payment created'),
        ('payment_changed', 'Payment changed'),
        ('payment_posted', 'Payment posted'),
        ('payment_allocated', 'Payment allocated'),
        ('payment_unallocated', 'Payment unallocated'),
        ('payment_cancelled', 'Payment cancelled'),
        ('payment_reset_to_draft', 'Payment reset to draft'),
        ('transfer_created', 'Internal transfer created'),
        ('cheque_bounced', 'Cheque bounced'),
        ('cheque_printed', 'Cheque marked printed'),
        ('cheque_deposit_validated', 'Cheque deposit validated'),
        ('cheque_deposit_reset', 'Cheque deposit reset to draft'),
        ('asset_created', 'Asset created'),
        ('asset_validated', 'Asset validated'),
        ('asset_corrected', 'Asset corrected'),
        ('asset_reset_to_draft', 'Asset reset to draft'),
        ('asset_line_reversed', 'Asset depreciation line reversed'),
        ('asset_depreciation_computed', 'Asset depreciation computed'),
        ('bank_statement_created', 'Bank statement created'),
        ('bank_line_reconciled', 'Bank line reconciled'),
        ('partner_created', 'Partner created'),
        ('partner_changed', 'Partner changed'),
        ('partner_archived', 'Partner archived'),
        ('partner_unarchived', 'Partner unarchived'),
        ('partner_bank_added', 'Partner bank account added'),
        ('partner_bank_changed', 'Partner bank account changed'),
        ('partner_bank_archived', 'Partner bank account archived'),
        ('partner_bank_unarchived', 'Partner bank account unarchived'),
        ('analytic_plan_created', 'Analytic plan created'),
        ('analytic_plan_changed', 'Analytic plan changed'),
        ('analytic_account_created', 'Analytic account created'),
        ('analytic_account_changed', 'Analytic account changed'),
        ('budget_created', 'Budget created'),
        ('budget_changed', 'Budget changed'),
        ('budget_confirmed', 'Budget confirmed'),
        ('budget_cancelled', 'Budget cancelled'),
        ('budget_reset_to_draft', 'Budget reset to draft'),
        ('budget_line_created', 'Budget line created'),
        ('budget_line_changed', 'Budget line changed'),
        ('budget_line_deleted', 'Budget line deleted'),
        ('budget_lines_distributed', 'Budget lines distributed'),
        ('journal_created', 'Journal created'),
        ('journal_changed', 'Journal changed'),
        ('journal_archived', 'Journal archived'),
        ('journal_unarchived', 'Journal unarchived'),
        ('tax_created', 'Tax created'),
        ('tax_changed', 'Tax changed'),
        ('tax_archived', 'Tax archived'),
        ('tax_unarchived', 'Tax unarchived'),
        ('fiscal_position_created', 'Fiscal position created'),
        ('fiscal_position_changed', 'Fiscal position changed'),
        ('fiscal_position_archived', 'Fiscal position archived'),
        ('fiscal_position_unarchived', 'Fiscal position unarchived'),
        ('payment_term_created', 'Payment term created'),
        ('payment_term_changed', 'Payment term changed'),
        ('payment_term_archived', 'Payment term archived'),
        ('payment_term_unarchived', 'Payment term unarchived'),
        ('company_written', 'Company setup changed'),
        ('fx_rate_created', 'Exchange rate created'),
        ('fx_rate_updated', 'Exchange rate updated'),
        ('fx_rate_deleted', 'Exchange rate deleted'),
        ('fx_currency_activated', 'Currency activated'),
        ('fx_currency_deactivated', 'Currency deactivated'),
        ('fx_revaluation_posted', 'FX revaluation posted'),
        ('fx_revaluation_cancelled', 'FX revaluation cancelled'),
        ('lock_date_changed', 'Lock date changed'),
        ('hard_lock_set', 'Hard lock set'),
        ('fiscal_year_closed', 'Fiscal year closed'),
        ('zatca_onboarded', 'ZATCA journal onboarded'),
        ('zatca_submitted', 'ZATCA submission'),
        ('zatca_production_enabled', 'ZATCA production enabled'),
        ('zatca_test_documents_acknowledged', 'ZATCA test documents acknowledged'),
        ('zatca_test_document_issued', 'ZATCA test document issued'),
        ('finance_settings_changed', 'Finance settings changed'),
        ('approval_submitted', 'Approval submitted'),
        ('approval_approved', 'Review completed'),
        ('approval_rejected', 'Approval rejected'),
        ('approval_released', 'Approval released'),
        ('approval_consumed', 'Approved document posted'),
    ], required=True, index=True)
    res_model = fields.Char(required=True)
    res_id = fields.Integer(required=True)
    fields_written = fields.Char(help='Names of the fields written, comma separated; never their values.')
    outcome = fields.Char(help='The resulting state, for example the ZATCA submission state; for a lock date, the old and new day as <old>><new>; for the acknowledged ZATCA test documents, their count.')

    @api.model_create_multi
    def create(self, vals_list):
        msg = 'audit_is_immutable'
        raise AccessError(msg)

    def write(self, vals):
        msg = 'audit_is_immutable'
        raise AccessError(msg)

    def unlink(self):
        msg = 'audit_is_immutable'
        raise AccessError(msg)

    @api.model
    def _liwan_log(self, action, record, fields_written=(), outcome=False, company=None):
        """Record ``action`` on ``record`` (the only way a row is created)."""
        company = company or (
            record.company_id if 'company_id' in record._fields and record.company_id else self.env.company
        )
        with self.env.cr.savepoint():
            event = super().create([{
                'company_id': company.id,
                'action': action,
                'res_model': record._name,
                'res_id': record.id,
                'fields_written': ', '.join(sorted(fields_written)) or False,
                'outcome': outcome,
            }])
            self.env['liwan.support.visit.audit']._liwan_link_event(event)
            return event
