# Part of Odoo. See LICENSE file for full copyright and licensing details.
{
    'name': 'liwan Finance',
    'summary': 'liwan platform: the Finance application — /api/v1/finance over account and l10n_sa',
    'version': '19.0.1.33.0',
    'category': 'Hidden',
    'author': 'Tariq Alwalidi',
    'license': 'LGPL-3',
    # liwan_api: shared api_handler/ApiError + LiwanApiCase. The application depends
    # on liwan_api and no other application (spec R3); it owns its capabilities,
    # groups and the finance_manager role (spec R2). liwan_customers (rank 3) is the one writer of a
    # customer's or vendor's identity: the partner routes create, rename, archive and restore through it
    # and list only its parties. Stock account holds the data and
    # its record rules; base_vat validates partner VAT numbers and the company VAT number
    # (the Saudi 15-digit ZATCA TIN rule); l10n_sa supplies the Saudi chart and taxes; l10n_sa_edi is the
    # ZATCA e-invoicing (Fatoora phase 2) engine that the onboarding and submission routes drive;
    # liwan_products (rank 3) owns a product's definition: a customer invoice or credit note line may name one of its
    # products (plan D20), picked through the service; the line takes the price and taxes stock gives that product.
    # liwan_notify (rank 3): the bell row that warns the ZATCA managers before a production certificate expires.
    # liwan_payments (rank 3) gives a customer invoice its pay link (/pay/invoice/<id>), which the payment reminders mail.
    # liwan_integrations_sa (rank 3) lists ZATCA as an external provider: finance registers it there and
    # derives its status from the sales journals (models/integration_registry.py).
    # The pinned OCA modules (deploy/oca-addons.json, docs/oca-addons.md) are used unmodified through
    # their public models: account_financial_report (trial balance, general ledger, aged partner
    # balance), partner_statement, account_asset_management (fixed assets), account_reconcile_oca
    # (bank reconciliation, which pulls account_statement_base) and mis_builder (profit and loss,
    # balance sheet, Zakat base), mis_builder_budget (budgets by account) and account_statement_import_camt (the CAMT
    # parser behind the bank statement import, with account_statement_import_file and _base; no wizard is used).
    'depends': [
        'liwan_approval_service',
        'liwan_api', 'liwan_notify', 'liwan_payments', 'liwan_customers', 'liwan_products', 'liwan_integrations_sa', 'analytic', 'account', 'account_payment', 'account_debit_note', 'base_vat', 'l10n_sa', 'l10n_sa_edi',
        'l10n_account_withholding_tax',
        'account_financial_report', 'partner_statement', 'account_asset_management', 'account_move_template',
        'account_reconcile_oca', 'mis_builder', 'mis_builder_budget',
        'account_check_printing', 'account_check_deposit',
        'account_statement_import_base', 'account_statement_import_file', 'account_statement_import_camt',
    ],
    'data': [
        'security/finance_capability_groups.xml',
        'security/ir.model.access-recurring.csv',
        'security/finance_template_rules.xml',
        'security/ir.model.access.csv',
        'security/ir.model.access-approval.csv',
        'security/finance_audit_rules.xml',
        'security/finance_fx_rules.xml',
        'security/finance_withholding_rules.xml',
        'security/finance_paid_announcement_rules.xml',
        'data/finance_access_permissions.xml',
        'data/finance_mis_reports.xml',
        'data/zatca_edi_schedule.xml',
        'data/zatca_expiry_cron.xml',
        'data/payment_reminder_cron.xml',
        'views/report_invoice.xml',
        'views/report_invoice_roll.xml',
        'views/invoice_paper.xml',
        'views/payment_reminder_mail.xml',
        'views/report_cheque.xml',
    ],
    'post_init_hook': 'post_init_hook',
    'installable': True,
    'application': False,
}
