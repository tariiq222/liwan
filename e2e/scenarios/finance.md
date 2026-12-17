# Finance

Pages: `/finance`, `/finance/sales/invoices`, `/finance/sales/credit-notes`, `/finance/purchases/bills`,
`/finance/purchases/refunds`, `/finance/payments`, `/finance/partners`, `/finance/accounting/entries`,
`/finance/accounting/accounts`, `/finance/bank/statements`, `/finance/budgets`, `/finance/assets`,
`/finance/reports/[report]` (13 reports), settings `/settings/apps/finance` and its sub-pages
(`accounts`, `journals`, `taxes`, `fiscal-positions`, `payment-terms`, `asset-profiles`, `audit`). Owners: `liwan_finance`
(136 routes, 39 capabilities). The integrations page that shows the ZATCA status is in [platform](platform.md).
Personas and status values: [README](README.md).

Role matrix (from `odoo-addons/liwan_finance/models/access_service.py`):

- `cfo` (finance_manager): all 39 finance capabilities.
- `accountant` (finance_accountant): read and manage invoices, payments, partners, entries and bank;
  read accounts, journals, reports, statements, ZATCA, budgets, assets, analytic, taxes, payment terms; submit to
  ZATCA. No `finance.invoices.post`, `finance.entries.post`, setup, closing, zakat, audit, ZATCA manage or any
  other `*.manage` of setup records.
- `auditor` (finance_auditor): read-only on everything it reads, plus `finance.audit.read`,
  `finance.closing.read`, `finance.setup.read`, `finance.zakat.read`; it also holds `finance.reports.read` and
  `finance.statements.read`.
- `it_admin` (system_admin) holds no finance capability; `staff1` (employee) holds none.
- `vendor` support role holds all finance capabilities (vendor_support).
- A manage capability needs its read capability (`FINANCE_PERMISSION_DEPENDENCIES`): a custom role that grants
  `finance.invoices.post` must also carry `finance.invoices.manage`, and so on.

Conventions for every row below: a refusal means the UI hides or disables the action and a direct API call is
answered with the stated HTTP status and error `code`. A record of another company or a hidden record is 404.
Every finance route is gated by the `finance.enabled` feature (403 `feature_not_included`; write routes also
403 `tenant_read_only` / `tenant_suspended`). Lists are paged 25 per page and use `{items, total}`.

## Core scenarios (original register)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| FIN-06 | Credit note and debit note | cfo | Linked to the original invoice | `page /finance/sales/credit-notes/new` `POST /api/v1/finance/invoices/<id>/debit-note` | planned | Debit note is linked (`debit_origin`); there is no route that creates a credit note from an invoice: see the credit note section; v2 2026-12-14 browser (mock admin): blocked: mock has credit note list and detail (draft) but no linked invoice data; /finance/sales/credit-notes/new opens |
| FIN-07 | Vendor bill and refund, draft to posted | accountant → cfo | Posted by cfo only | `page /finance/purchases/bills/new` `page /finance/purchases/refunds/new` | planned | r3 not run: bill and refund create forms are blocked by #169 (number input crash); post/refund paths are covered by the FIN-1xx rows; v2 2026-12-14 browser (mock admin): bill and refund create forms open (no crash on open); submit not exercised in v2 |
| FIN-08 | Customer payment: create, post, allocate, unallocate, cancel, reset | accountant | Invoice residual follows the allocation | `POST /api/v1/finance/payments` `POST /api/v1/finance/payments/<id>/allocate` `POST /api/v1/finance/payments/<id>/unallocate` `POST /api/v1/finance/payments/<id>/cancel` `POST /api/v1/finance/payments/<id>/reset-to-draft` | planned | r3 partial: UI payment form from refund 25 (type received, amount typed 10, number input does not crash) -> residual 30 to 20; allocate, unallocate, cancel, reset not re-run in r3 |
| FIN-14 | Every report opens and exports: TB, GL, P&L, BS, cash flow, aged, partner statement, VAT, VAT return, withholding, zakat base, analytic, budget vs actual | auditor | Figures consistent with posted data | `page /finance/reports/[id]` | gap | #150; r3 UI: all 13 report pages open for cfo/auditor (TB, GL, P&L, BS, cash flow, aged, partner statement, VAT, VAT return, withholding, zakat base, analytic, budget vs actual) with consistent tiles; no export or print on any report; /finance/reports has no index (404); No report has an export or PDF in the product: see the report section; v2 2026-12-14 browser (mock admin): 12 of 13 report pages open and render in RTL with no console errors (profit-loss, balance-sheet, trial-balance, general-ledger, aged, partner-statement, cash-flow, vat, withholding, analytic, budget-vs-actual, zakat-base); vat-return shows "record unavailable" (blocked: mock has no VAT return data); /finance/reports now redirects to trial-balance |
| FIN-16 | Fiscal-year close | cfo | Period locked; later posting in it refused | `POST /api/v1/finance/fiscal-years/<id>/close` `cap finance.closing.manage` | fail | #170; closing works (FIN-427, FIN-429) but posting in the closed period is not refused for invoices and bank lines (FIN-432, FIN-235) |
| FIN-18 | ZATCA sandbox: onboard a sales journal with OTP | cfo | Connection `connected` in `/settings/system` | `POST /api/v1/finance/zatca/journals/<id>/onboard` `cap finance.zatca.manage` | planned | r3 not run: company is not Saudi and needs a real OTP (exclusive/ZATCA stays planned) |
| FIN-19 | ZATCA submit and retry | accountant | Accepted; draft invoice `zatca_not_applicable`; journal not onboarded `zatca_not_onboarded`; already accepted `invalid_state` | `POST /api/v1/finance/invoices/<id>/zatca/submit` `POST /api/v1/finance/invoices/<id>/zatca/retry` `cap finance.zatca.submit` | planned | r3 not run: needs a Saudi company with an onboarded journal; see FIN-447..458 |
| FIN-21 | Employee opens finance | staff1 | 403 page | `page /finance` | automated | `e2e/tests/access-matrix.e2e.ts`; Same evidence as ACC-02 |

## Access, navigation and tenant state

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |

## Overview (`/finance`)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| FIN-36 | Overview with data: tiles receivable, payable, draft invoices, partners; attention card lists up to five drafts | cfo | Tiles are server totals in company currency; draft rows link to their record | `page /finance` `GET /api/v1/finance/reports/aged-partner-balance` | fail | #201; r2 UI cfo overview: tiles receivable 1,159.00 USD, payable shown as -30,198.33 USD (the payable total includes payroll account 252000 Tax Payable with a negative sign while vendor bills show positive), draft tile 12, partners 18, attention card lists five drafts linking to their records; see findings2; Title "نظرة عامة على المالية"; v2 2026-12-14 browser (mock admin): mock overview renders: receivable 8,400.00 SAR, payable shown as -2,070.00 SAR (negative payable still displayed), drafts 5, partners 4, five draft rows listed |
| FIN-38 | Overview when setup is complete | cfo | Setup card shows the ready text instead of a checklist | `page /finance` | planned | r3 not run: a complete setup needs a Saudi company (VAT number, registry, address and ZATCA onboarding); the shared root company must not be edited; v2 2026-12-14 browser (mock admin): blocked: mock company setup is incomplete (3 of 5 steps), no complete-setup state |

## Partners (customers and vendors)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |

## Sales invoices (`/finance/sales/invoices`)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| FIN-92 | Post a Saudi sale invoice on a journal that sends ZATCA but is not onboarded | cfo | 422 `zatca_not_onboarded`, Odoo's other configuration errors in `details.detail`; button disabled | `POST /api/v1/finance/invoices/<id>/post` | planned | blocked reason `zatca_not_onboarded` |

## Credit notes (`/finance/sales/credit-notes`)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| FIN-110 | Create a credit note from a posted invoice so it is linked to it | cfo | A draft credit note with `reversed_entry` pointing to the invoice and copied lines | `POST /api/v1/finance/invoices` | gap | #148; No route reverses an invoice and the serializer has no origin field; FIN-06 expects the link (only debit notes are linked) |
| FIN-111 | ZATCA state of a posted Saudi credit note | cfo | Submit / retry offered as for an invoice | `GET /api/v1/finance/invoices/<id>/zatca` | planned | `out_refund` is in the ZATCA sale move types |

## Vendor bills (`/finance/purchases/bills`) and vendor refunds (`/finance/purchases/refunds`)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| FIN-117 | Bill takes its due date from a payment term | accountant | Due date follows the term | `GET /api/v1/finance/payment-terms` | gap | #149; The invoice body has no payment-term key (see the payment terms section) |

## Debit notes and invoice PDF

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| FIN-127 | Debit note dated in a locked period | accountant | 422 `period_locked` | `POST /api/v1/finance/invoices/<id>/debit-note` | fail | #170; debit note with date 2025-03-01 in the lock -> 201 draft, no period_locked |
| FIN-129 | Download the PDF of a posted invoice | cfo | `application/pdf`, file name from the stock report, Arabic kept | `GET /api/v1/finance/invoices/<id>/pdf` | planned | r2 not run: PDF engine absent (503 pdf_unavailable); PDF engine missing on the scratch stack (503 pdf_unavailable); download not verifiable here |
| FIN-131 | PDF for a caller without `finance.payments.read` | custom role (finance.invoices.read) | PDF renders without the payments section | `GET /api/v1/finance/invoices/<id>/pdf` | planned | r2 not run: PDF engine absent; Report `account_invoices_without_payment` |

## Payments (`/finance/payments` and `/finance/payments/[id]`)

Payments list rows link to the payment record page (`/finance/payments/[id]`), where draft payments expose intended allocations (distinct from reconciled invoices), paired transfer links, approval actions, and posting gated by `finance.payments.post`.

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| FIN-144 | Journal currency differs from the invoices currency | accountant | 422 `journal_currency_mismatch` on `journal_id` | `POST /api/v1/finance/payments` | planned | r2 not run: only USD is active, a EUR journal cannot be created (422 on currency) |

## Journal entries and chart of accounts (`/finance/accounting`)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| FIN-196 | Reset an entry with reconciled lines | cfo | 422 `has_reconciliations` with `details.line_ids`; button disabled with reason | `POST /api/v1/finance/entries/<id>/reset-to-draft` | planned | |
| FIN-197 | Unreconcile an entry's reconciled lines | cfo | Lines reopen | `POST /api/v1/finance/entries/<id>/unreconcile` | planned | Audit `entry_unreconciled` |

## Bank statements and reconciliation (`/finance/bank`)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| FIN-219 | Preview or import with missing `journal_id` or `content`, or unreadable file | accountant | 422 `invalid` | `POST /api/v1/finance/bank-statements/import/preview` | fail | #172; missing journal/content -> 422 ok, but binary garbage content -> 200 preview with one junk column, row_count 0 (should be 422 unreadable) |
| FIN-239 | Auto-match with `apply: true` | accountant | Certain lines reconciled; a line Odoo refuses lands in `review` with reason `failed` and message; audit `bank_statement_auto_reconciled` | `POST /api/v1/finance/bank-statements/<id>/auto-reconcile` | planned | r3 not run: creating a statement already auto-reconciles payment-number lines, no certain item is left and the failed reason cannot be provoked; #166; r2 partly: creating a statement already auto-reconciles lines whose payment_ref equals a payment number (no audit event), so apply:true found nothing certain; `failed` reason not reproduced |

## Fixed assets (`/finance/assets`)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| FIN-257 | Compute depreciation when Odoo reports errors | cfo | 422 `invalid` with the error log | `POST /api/v1/finance/assets/compute-depreciation` | planned | r3 not run: no way to make Odoo return depreciation errors on this data |
| FIN-AS1-01 | Validate an asset, reset it before posting depreciation, edit its purchase value and start date, then validate again | cfo | Reset clears the unposted schedule; revalidation rebuilds it. With depreciation posted, reset is blocked even if correction is allowed. | Record, `POST /assets/<id>/reset-to-draft` | mock coverage | `finance-phase3-mocked.spec.ts` covers the reset UI and refusal hint; validate/edit/revalidate is a real-Odoo acceptance step. |
| FIN-AS1-02 | Correct a running asset after depreciation posts; refresh, try leaving with changes, then save a revised name, salvage value and duration | cfo | Fixed terms are read-only; estimate changes require a reason; returning restores the filtered list origin. Posted lines are untouched, only future estimates change, and `asset_corrected` appears in the audit log. | `/finance/assets/[id]/correct`, `POST /assets/<id>/correct`, `/settings/apps/finance/audit` | mock coverage | The mocked spec checks navigation, payload and posted-row rendering; validate accounting and audit with real Odoo. |
| FIN-AS1-03 | Reverse the latest posted depreciation, then try a line whose period is locked | cfo | Only the latest posted line offers reversal; locked dates cannot be used; reversing a closed asset reopens it and keeps the original journal entry in the ledger. | Depreciation board, `POST /assets/<id>/lines/<line_id>/reverse` | mock coverage | `finance-phase3-mocked.spec.ts` covers the latest row, inline refusal and updated board; GL parity requires real Odoo. |
| FIN-AS1-04 | Read an asset without asset-management capability | asset reader | Record is viewable without Correct, Reset or Reverse; direct correction navigation and writes are refused. | Record, correction page and three write routes | unit coverage | `sections.test.ts` covers the page capability; use a read-only Finance role for real-Odoo API acceptance. |

## Budgets (`/finance/budgets`)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |

## Reports (`/finance/reports/[report]`)

Capability per report (from `reportConfig.ts` and the route): `finance.statements.read` for trial balance, general
ledger, aged balance, partner statement, profit and loss, balance sheet, cash flow; `finance.reports.read` for VAT,
VAT return, withholding; `finance.analytic.read` for the cost center report; `finance.budgets.read` for budget vs
actual; `finance.zakat.read` for the zakat base. Filters live in the URL; without dates the period is the current
month up to today; a report that ends on a day (`period: end`) sends only `date_to`.

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| FIN-327 | Export or print any report (CSV, XLSX, PDF) | auditor | A downloadable copy of the figures on screen | `GET /api/v1/finance/reports/trial-balance` | gap | #150; No report route or page action exports; FIN-14 says "exports" |

## Zakat

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |

## Setup, chart of accounts and fiscal settings (`/settings/apps/finance`)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| FIN-342 | Blockers in order: VAT 15 tax missing, company VAT missing, registry missing, address incomplete, ZATCA not onboarded | cfo | Checklist lists each stable code in that order; `ready` only when none remain | `GET /api/v1/finance/setup` | planned | r3 partial: root company blockers company_vat_missing, company_registry_missing, company_address_incomplete, zatca_not_onboarded come in that order and the UI checklist matches; branch adds vat_15_tax_missing first; chart_not_loaded cannot be reproduced |
| FIN-344 | Load the Saudi chart (inline confirm "تحميل دليل الحسابات السعودي؟") | cfo | Accounts, taxes, journals created; Saudi tax rounding set to global; audit `chart_loaded` | — | dropped | dropped 2026-10-29: the Saudi chart is loaded when the tenant is installed and its load route (POST setup/chart) is gone, #265; r3 not run: chart already loaded on the shared root company (chart_already_loaded); #200; #200 |
| FIN-345 | Load the chart twice | cfo | 422 `chart_already_loaded` | — | dropped | dropped 2026-10-29: the Saudi chart is loaded when the tenant is installed and its load route (POST setup/chart) is gone, #265; API as persona: load chart again (already loaded) -> 422 chart_already_loaded {"code":"chart_already_loaded","message":"the chart of accounts is already loaded"} |
| FIN-346 | Load the chart into a company with branches | cfo | 422 `company_has_branches` | — | dropped | dropped 2026-10-29: the Saudi chart is loaded when the tenant is installed and its load route (POST setup/chart) is gone, #265; r2 not run: POST setup/chart answers 422 chart_already_loaded before any branch check (root has branches) |
| FIN-347 | Load the chart into a company that already has entries | cfo | 422 `invalid` "already has journal entries" | — | dropped | dropped 2026-10-29: the Saudi chart is loaded when the tenant is installed and its load route (POST setup/chart) is gone, #265; r2 not run: chart_already_loaded masks it |
| FIN-357 | Tax rounding is forced to global rounding for a Saudi company | cfo | Whatever is sent, a Saudi company ends with round globally | `PATCH /api/v1/finance/setup/fiscal` | planned | r3 not run: needs a Saudi company |

## Settings records: accounts, journals, taxes, payment terms, asset profiles

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |

## Cost centers (analytic plans and accounts, section on `/settings/apps/finance`)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| FIN-417 | Move a cost center with analytic items to another root plan | cfo | 422 `analytic_account_in_use` | `PATCH /api/v1/finance/analytic-accounts/<id>` | planned | r3 not run: no analytic item can be posted on a cost center without altering shared data; r2 not run: no analytic items on a cost center of this area |

## Fiscal-year closing (section `closing` on `/settings/apps/finance`)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| FIN-425 | Archived or foreign-currency account holds a balance | cfo | Blocker `account_not_closable` with `account_ids` | `POST /api/v1/finance/fiscal-years/<id>/close` | planned | r3 not run: needs a year that can close (2025 is closed, 2026 not ended) |
| FIN-426 | Company with no retained-earnings account or no miscellaneous journal | cfo | Blockers `no_retained_earnings_account` / `no_general_journal` | `POST /api/v1/finance/fiscal-years/<id>/close` | planned | r3 not run: would need removing the retained-earnings account or journal of the shared company |
| FIN-428 | Close a year with no income or expense lines | cfo | No entry; lock date still set; state `locked` | `POST /api/v1/finance/fiscal-years/<id>/close` | planned | r3 not run: no closable year without lines (2025 closed, 2026+ not ended) |
| FIN-430 | Closing entry dated inside an existing lock | cfo | 422 `period_locked`; UI "الفترة مقفلة بتاريخ قفل..." | `POST /api/v1/finance/fiscal-years/<id>/close` | planned | r3 not run: no closable year inside the existing lock |
| FIN-432 | After closing, post or edit a document dated inside the year | accountant | 422 `period_locked` on invoice, entry, payment, bank reconciliation | `POST /api/v1/finance/entries/<id>/post` | fail | #170; r2 API accountant: after closing 2025, entry dated 2025-12-01 -> 422 period_locked on date; payment -> 422 period_locked on payment_date; but invoice dated 2025-12-01 is created 201 and posted 200 (named INV/2026/00013, date silently moved) - same defect as FIN-79 |

## ZATCA e-invoicing (section `zatca` on `/settings/apps/finance`)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| FIN-439 | Onboard a sales journal with a 6-digit OTP (inline confirm "ربط يومية {journal} بزاتكا؟") | cfo | Journal onboarded; `/settings/system` connection `connected` when all sales journals are done, `pending` otherwise; audit `zatca_onboarded` | `POST /api/v1/finance/zatca/journals/<id>/onboard` | planned | See FIN-18 |
| FIN-441 | Onboard a sales journal while the company is in production | cfo | 200; the journal is onboarded through the production gateway with a production OTP; a journal whose production certificate is still valid answers 422 `zatca_certificate_still_valid` with `details.valid_until` and calls ZATCA not at all | `POST /api/v1/finance/zatca/journals/<id>/onboard` | planned | `test_a_production_company_onboards_through_the_production_gateway`, `test_a_valid_production_certificate_is_never_renewed_early`; production is open (2026-12-09) |
| FIN-442 | ZATCA refuses the OTP or the CSR | cfo | 422 `zatca_rejected`; the earlier working onboarding stays intact | `POST /api/v1/finance/zatca/journals/<id>/onboard` | planned | |
| FIN-443 | ZATCA unreachable or answers an uninterpreted error | cfo | 502 `zatca_unavailable` | `POST /api/v1/finance/zatca/journals/<id>/onboard` | planned | |
| FIN-447 | Submit a posted Saudi invoice now | accountant | State accepted; audit `zatca_submitted` | `POST /api/v1/finance/invoices/<id>/zatca/submit` | planned | See FIN-19 |
| FIN-448 | Submit a draft, cancelled, purchase or non-Saudi document | accountant | 422 `zatca_not_applicable` | `POST /api/v1/finance/invoices/<id>/zatca/submit` | fail | #203; r2 API accountant: submit a draft -> 422 zatca_not_applicable and a posted non-Saudi invoice -> 422 zatca_not_applicable, but a vendor bill -> 404 not_found (while GET /zatca on the same bill answers 200 not_applicable) |
| FIN-449 | Submit on a journal not onboarded | accountant | 422 `zatca_not_onboarded` | `POST /api/v1/finance/invoices/<id>/zatca/submit` | planned | r2 not run: needs a Saudi company (ZATCA applicable) and onboarding; Button disabled with the reason |
| FIN-450 | Submit and retry while the company is in production | accountant | 200 `accepted` for submit; a rejected document is retried with 422 `zatca_rejected` then `accepted`; the native stock cron sends the waiting document to the production gateway | `POST /api/v1/finance/invoices/<id>/zatca/submit` | planned | `test_a_production_company_submits_through_the_production_gateway`, `test_a_rejected_document_is_retried_in_production`, `test_the_stock_cron_delegates_a_production_company` |
| FIN-451 | Submit an invoice already accepted | accountant | 422 `invalid_state` | `POST /api/v1/finance/invoices/<id>/zatca/submit` | planned | |
| FIN-452 | Submit an invoice ZATCA already rejected | accountant | 422 `invalid_state` "correct it and retry" | `POST /api/v1/finance/invoices/<id>/zatca/submit` | planned | |
| FIN-453 | ZATCA rejects the invoice on submit | accountant | 422 `zatca_rejected` with `details.submission` carrying ZATCA's codes and messages; the state is saved | `POST /api/v1/finance/invoices/<id>/zatca/retry` | planned | |
| FIN-454 | ZATCA gives no verdict (timeout) | accountant | 502 `zatca_unavailable`; state `retry`; retry is safe | `POST /api/v1/finance/invoices/<id>/zatca/retry` | planned | |
| FIN-455 | Local processing error before ZATCA | accountant | 422 `zatca_local_error` | `POST /api/v1/finance/invoices/<id>/zatca/submit` | planned | |
| FIN-456 | ZATCA refuses the journal certificate | accountant | 422 `zatca_unauthorized`; the journal shows `renewable`, onboarding it again with a new OTP is accepted even though its dates are valid, and the document is then retried and `accepted` | `POST /api/v1/finance/invoices/<id>/zatca/retry` | planned | `test_a_certificate_zatca_refused_is_replaced_and_the_document_is_sent_again` |
| FIN-457 | Retry after correcting a rejected invoice | accountant | Error cleared, sent again, accepted | `POST /api/v1/finance/invoices/<id>/zatca/retry` | planned | |
| FIN-458 | Document already being sent by another process | accountant | 422 `invalid_state` "try again shortly" | `POST /api/v1/finance/invoices/<id>/zatca/submit` | planned | |
| FIN-469 | Switch the ZATCA environment | cfo | A forward switch answers `{api_mode, changed}` and resets the journals' onboarding (each needs re-onboarding). every forward switch needs complete company data and no rejected, blocked or in-flight document (one sent without an answer) (422 `company_profile_incomplete` or `zatca_backlog_pending` otherwise); `prod` also needs confirmation `PRODUCTION` and `acknowledge_responsibility: true` (422 `zatca_responsibility_not_acknowledged`); a move backwards, and so leaving production, answers 422 `zatca_mode_not_allowed` | `POST /api/v1/finance/zatca/mode` `cap finance.zatca.environment` | planned | Production released 2026-12-09 (D3, D5); UI: the environment card on the ZATCA tab of the finance settings |
| FIN-470 | ZATCA status | cfo | `api_mode`, journals, `onboarded`, the backlog and overdue reporting; there is no mode-admission flag | `GET /api/v1/finance/zatca/status` `cap finance.zatca.read` | planned | |

## Audit log (`/settings/apps/finance/audit`)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| FIN-465 | Audit empty | auditor | "لا توجد أحداث في السجل بعد." | `page /settings/apps/finance/audit` | manual 2026-11-06 | r4 UI auditor on a fresh scratch DB (audit-events total 0): /settings/apps/finance/audit shows the «لا أحداث» tag, the action/date filters and «لا توجد أحداث في السجل بعد.» with no rows; r3 not run: a truly empty log is unreachable (events exist); a filtered empty list shows «لا نتائج.» |
| FIN-466 | Each action writes one event: invoice posted, entry posted, payment posted, chart loaded, year closed, ZATCA onboarded and submitted | cfo | One row per action with record and company | `GET /api/v1/finance/audit-events` | planned | r3 partial: API list holds invoice_posted, entry_posted, payment_posted, fiscal_year_closed, zatca none; item has no company field; #166 |
| FIN-468 | Audit coverage of payment cancel / reset, asset create / validate / compute, budget changes, analytic and partner changes | cfo | Each logs an event, or the owner decides they do not | `GET /api/v1/finance/audit-events` | decision | #166; No audit action exists for them (audit_event.py selection) |

## Capability matrix

One allow row and one refusal row per capability, following `access_service.py`. `GET` of a list is the usual probe
for a read capability, a write route the probe for a manage capability.

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |

## Idempotency, concurrency and cross-cutting rules

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |

## Browser pass of the screens (2026-12-14, isolated mock stack)

Run with `MODULE_UI_PREVIEW=1 node apps/web/e2e/internal-ui-audit-mock.mjs` and the lane Nuxt server, as the mock admin. This proves each screen opens and renders on mock data; it does not prove server behaviour. A row marked blocked names what the mock lacks.

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| FIN-500 | Sales invoices list | admin | Opens in RTL with data, no untranslated key | `page /finance/sales/invoices` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; 7 rows, status tiles, filters; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_sales_invoices.png |
| FIN-501 | Sales invoice record | admin | Opens in RTL with data, no untranslated key | `page /finance/sales/invoices/[id]` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; posted invoice 2 shows lines, totals and ZATCA card; draft 1 opens; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_sales_invoices_2.png |
| FIN-502 | New sales invoice form | admin | Opens in RTL with data, no untranslated key | `page /finance/sales/invoices/new` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; form opens; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_sales_invoices_new.png |
| FIN-503 | Credit notes list | admin | Opens in RTL with data, no untranslated key | `page /finance/sales/credit-notes` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; 3 rows; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_sales_credit-notes.png |
| FIN-504 | Credit note record | admin | Opens in RTL with data, no untranslated key | `page /finance/sales/credit-notes/[id]` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; draft 7 opens; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_sales_credit-notes_7.png |
| FIN-505 | Vendor bills list | admin | Opens in RTL with data, no untranslated key | `page /finance/purchases/bills` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; 5 rows; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_purchases_bills.png |
| FIN-506 | Vendor bill record | admin | Opens in RTL with data, no untranslated key | `page /finance/purchases/bills/[id]` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; draft 10 opens; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_purchases_bills_10.png |
| FIN-507 | Vendor refunds list | admin | Opens in RTL with data, no untranslated key | `page /finance/purchases/refunds` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; 3 rows; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_purchases_refunds.png |
| FIN-508 | Vendor refund record | admin | Opens in RTL with data, no untranslated key | `page /finance/purchases/refunds/[id]` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; draft 14 opens; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_purchases_refunds_14.png |
| FIN-509 | Payments list | admin | Opens in RTL with data, no untranslated key | `page /finance/payments` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; 7 rows; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_payments.png |
| FIN-510 | Register payment form | admin | Opens in RTL with data, no untranslated key | `page /finance/payments/new` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; form opens; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_payments_new.png |
| FIN-511 | Internal transfer form | admin | Opens in RTL with data, no untranslated key | `page /finance/payments/transfer/new` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; form opens; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_payments_transfer_new.png |
| FIN-512 | Partners list | admin | Opens in RTL with data, no untranslated key | `page /finance/partners` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; 4 rows; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_partners.png |
| FIN-513 | Partner record | admin | Opens in RTL with data, no untranslated key | `page /finance/partners/[id]` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; partner 1 opens; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_partners_1.png |
| FIN-514 | Partner edit | admin | Opens in RTL with data, no untranslated key | `page /finance/partners/[id]/edit` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; partner 1 edit opens; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_partners_1_edit.png |
| FIN-515 | New partner form | admin | Opens in RTL with data, no untranslated key | `page /finance/partners/new` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; form opens; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_partners_new.png |
| FIN-516 | Journal entries list | admin | Opens in RTL with data, no untranslated key | `page /finance/accounting/entries` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; 12 rows; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_accounting_entries.png |
| FIN-517 | Journal entry record | admin | Opens in RTL with data, no untranslated key | `page /finance/accounting/entries/[id]` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; draft 1 opens; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_accounting_entries_1.png |
| FIN-518 | New journal entry form | admin | Opens in RTL with data, no untranslated key | `page /finance/accounting/entries/new` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; form opens; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_accounting_entries_new.png |
| FIN-519 | Chart of accounts | admin | Opens in RTL with data, no untranslated key | `page /finance/accounting/accounts` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; opens with accounts; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_accounting_accounts.png |
| FIN-520 | Bank statements list | admin | Opens in RTL with data, no untranslated key | `page /finance/bank/statements` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; 6 rows; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_bank_statements.png |
| FIN-521 | Bank statement record | admin | Opens in RTL with data, no untranslated key | `page /finance/bank/statements/[id]` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; BNK1/2026/0001 opens; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_bank_statements_1.png |
| FIN-522 | New bank statement form | admin | Opens in RTL with data, no untranslated key | `page /finance/bank/statements/new` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; form opens; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_bank_statements_new.png |
| FIN-523 | Budgets list | admin | Opens in RTL with data, no untranslated key | `page /finance/budgets` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; 6 rows; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_budgets.png |
| FIN-524 | Budget record | admin | Opens in RTL with data, no untranslated key | `page /finance/budgets/[id]` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; budget 1 opens with lines; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_budgets_1.png |
| FIN-525 | New budget form | admin | Opens in RTL with data, no untranslated key | `page /finance/budgets/new` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; form opens; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_budgets_new.png |
| FIN-526 | Fixed assets list | admin | Opens in RTL with data, no untranslated key | `page /finance/assets` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; 8 rows; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_assets.png |
| FIN-527 | Fixed asset record | admin | Opens in RTL with data, no untranslated key | `page /finance/assets/[id]` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; asset 1 opens; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_assets_1.png |
| FIN-528 | New asset form | admin | Opens in RTL with data, no untranslated key | `page /finance/assets/new` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; form opens; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_assets_new.png |
| FIN-529 | Reports entry | admin | Opens in RTL with data, no untranslated key | `page /finance/reports` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; redirects to /finance/reports/trial-balance; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_reports.png |
| FIN-530 | Bank reconciliation line | admin | Opens in RTL with data, no untranslated key | `page /finance/bank/statements/[id]/lines/[id]` | planned | v2 blocked: mock has no statement line 1 (page shows "record unavailable"); screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_finance_bank_statements_1_lines_1.png |
| FIN-531 | Settings: new account / edit account | admin | Opens in RTL with data, no untranslated key | `page /settings/apps/finance/accounts/new` `page /settings/apps/finance/accounts/[id]/edit` | planned | v2 blocked: mock grants finance.setup.manage but not finance.accounts.manage, so new and edit show the 403 no-permission page; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_settings_apps_finance_accounts_new.png /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_settings_apps_finance_accounts_1_edit.png |
| FIN-532 | Settings: journals new / edit | admin | Opens in RTL with data, no untranslated key | `page /settings/apps/finance/journals/new` `page /settings/apps/finance/journals/[id]/edit` | planned | v2 blocked: mock grants finance.setup.manage but not finance.journals.manage, so new and edit show the 403 no-permission page; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_settings_apps_finance_journals_new.png /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_settings_apps_finance_journals_1_edit.png |
| FIN-533 | Settings: taxes list, new, edit | admin | Opens in RTL with data, no untranslated key | `page /settings/apps/finance/taxes` `page /settings/apps/finance/taxes/new` `page /settings/apps/finance/taxes/[id]/edit` | planned | v2 blocked: mock grants finance.setup.manage but not finance.taxes.read and finance.taxes.manage, so the page shows the 403 no-permission page (no new/edit; list too for taxes and payment terms); screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_settings_apps_finance_taxes.png /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_settings_apps_finance_taxes_new.png /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_settings_apps_finance_taxes_1_edit.png |
| FIN-534 | Settings: payment terms list, new, edit | admin | Opens in RTL with data, no untranslated key | `page /settings/apps/finance/payment-terms` `page /settings/apps/finance/payment-terms/new` `page /settings/apps/finance/payment-terms/[id]/edit` | planned | v2 blocked: mock grants finance.setup.manage but not finance.payment_terms.read and finance.payment_terms.manage, so the page shows the 403 no-permission page (no new/edit; list too for taxes and payment terms); screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_settings_apps_finance_payment-terms.png /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_settings_apps_finance_payment-terms_new.png /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_settings_apps_finance_payment-terms_1_edit.png |
| FIN-535 | Settings finance home (tabs setup, closing, ZATCA, audit) | admin | Opens in RTL with data, no untranslated key | `page /settings/apps/finance` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; setup checklist, tax identity card and tabs render; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_settings_apps_finance.png |
| FIN-536 | Settings accounts list | admin | Opens in RTL with data, no untranslated key | `page /settings/apps/finance/accounts` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; 25 rows; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_settings_apps_finance_accounts.png |
| FIN-537 | Settings journals list | admin | Opens in RTL with data, no untranslated key | `page /settings/apps/finance/journals` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; 5 rows; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_settings_apps_finance_journals.png |
| FIN-538 | Settings asset profiles list, new, edit | admin | Opens in RTL with data, no untranslated key | `page /settings/apps/finance/asset-profiles` `page /settings/apps/finance/asset-profiles/new` `page /settings/apps/finance/asset-profiles/[id]/edit` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; 3 rows; new and edit open; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_settings_apps_finance_asset-profiles.png /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_settings_apps_finance_asset-profiles_new.png /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_settings_apps_finance_asset-profiles_1_edit.png |
| FIN-539 | Settings cost centers: new and edit | admin | Opens in RTL with data, no untranslated key | `page /settings/apps/finance/analytic-accounts/new` `page /settings/apps/finance/analytic-accounts/[id]/edit` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; both open; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_settings_apps_finance_analytic-accounts_new.png /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_settings_apps_finance_analytic-accounts_1_edit.png |
| FIN-540 | Settings analytic plans: new and edit | admin | Opens in RTL with data, no untranslated key | `page /settings/apps/finance/analytic-plans/new` `page /settings/apps/finance/analytic-plans/[id]/edit` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; both open; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_settings_apps_finance_analytic-plans_new.png /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_settings_apps_finance_analytic-plans_1_edit.png |
| FIN-541 | Settings finance audit log | admin | Opens in RTL with data, no untranslated key | `page /settings/apps/finance/audit` | manual 2026-12-14 | v2 mock admin: opened with seeded data; only console error is the mock 404 on /api/commercial/v1/subscription; events listed with filters; screenshot /private/tmp/claude-501/-Users-tariq-code-liwan/7c8f1634-b21e-4b11-ad3f-43c79aa1a22b/scratchpad/v2/_settings_apps_finance_audit.png |

## Approvals and segregation of duties (A1)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| FIN-550 | Enable approvals, create default process, configure per-kind segregation/approval/threshold/max-age and customer invoice date-on-post | cfo | Settings save with revision; process editor opens at `/settings/apps/finance/approvals/[kind]/edit` and republishes stages | `page /settings/apps/finance?tab=sections` `page /settings/apps/finance/approvals/[kind]/edit` `PATCH /api/v1/finance/settings` `POST /api/v1/finance/approval-processes/[kind]/default` | automated | `apps/web/e2e/finance-approvals-mocked.spec.ts` |
| FIN-551 | Immediate payment mode + payment policy requiring another actor | cfo | 422 on `payment_posting_mode` with one-step atomic switch to `draft_then_post` in the same PATCH | `PATCH /api/v1/finance/settings` | automated | `apps/web/e2e/finance-approvals-mocked.spec.ts` |
| FIN-552 | Turning `modules.approvals` off with pending requests | cfo | Inline confirmation warns of `pending_approval_count`; closing unfreezes drafts while retaining `payment_posting_mode` and `invoice_date_on_post` | `PATCH /api/v1/finance/settings` | planned | Covered in unit & mocked settings UI |
| FIN-553 | Branch policy inheritance and switching to own policy (`confirm_own`) | cfo | Inherited branch shows source company and read-only policies; switching to own previews dormant `own_policy` and sends `confirm_own: true` | `PATCH /api/v1/finance/settings` | planned | Covered in unit tests & settings UI |
| FIN-554 | Document approval lifecycle on customer invoice, vendor bill, manual entry and payment | accountant → reviewer → cfo | Submit freezes draft and disables edit/delete; reject requires comment and unfreezes; approve unlocks post for independent poster; withdraw on approved draft requires reason and releases approval | `POST /api/v1/finance/{invoices,entries,payments}/[id]/approval/{submit,approve,reject,withdraw}` | automated | `apps/web/e2e/finance-approvals-mocked.spec.ts` |
| FIN-555 | Draft payment detail (`/finance/payments/[id]`) with intended allocations and paired transfer link | accountant → cfo | Shows `intended_allocations` separately from settled `invoices`, `paired_payment` link, approval panel and Post gated by `finance.payments.post` | `page /finance/payments/[id]` `GET /api/v1/finance/payments/[id]` `POST /api/v1/finance/payments/[id]/post` | automated | `apps/web/e2e/finance-approvals-mocked.spec.ts` |
| FIN-556 | Payroll run and EOS provision staged drafts under Finance approvals | hr_payroll → cfo | Payroll run displays staged draft entry/payment links to Finance without cross-app component imports; EOS staged draft displays link to draft entry | `page /hr/payroll/[runId]` `POST /api/v1/hr/payroll/eos-provisions` | planned | Covered in `useHrPayrollEos.test.ts` |

## Customer credit limits (CL1)

The settings are per company under `#credit-limits` in the accounting tab of `/settings/apps/finance` (`finance.setup.read`, edited with `finance.setup.manage` in the company and its parent as `can_manage` says). A partner's configured limit is read on its record and edited on the full-page child `/finance/partners/[partnerId]/credit-limit` (both `finance.partners.read` and `finance.setup.read` for reading; writing also needs both manage rights and `can_manage`). Block mode refuses sales-order confirmation (see `e2e/scenarios/sales.md`); customer invoice posting only ever warns and credit notes are outside the check.

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| FIN-557 | Set mode (off/warn/block) and company default limit | cfo | One PATCH carries only the changed keys at the revision the page holds; reload shows saved values; zero means no ceiling (not cash-only), the branch scope and that invoices only warn / credit notes are excluded are stated on the card | `page /settings/apps/finance?tab=accounting#credit-limits` `PATCH /api/v1/finance/settings` | automated | `apps/web/e2e/finance-credit-limits-mocked.spec.ts` (single PATCH, reload); `odoo-addons/liwan_finance/tests/test_finance_credit_limit.py` |
| FIN-558 | Apply the trading preset | cfo | Preview lists the credit-limit mode change (warn → block) with the section switches; applying sends the mode in the same preset PATCH and the preset then matches | `GET /api/v1/finance/settings/presets` `PATCH /api/v1/finance/settings` | automated | `apps/web/e2e/finance-credit-limits-mocked.spec.ts`; `liwan_finance/tests/test_finance_credit_limit.py` (preset diff/matches per sector) |
| FIN-559 | Stale settings save and invalid default | cfo | 409 keeps the draft and offers reloading current values; a 422 on the default limit appears at that field and focuses it; empty/negative drafts send nothing | `PATCH /api/v1/finance/settings` | automated | `apps/web/e2e/finance-credit-limits-mocked.spec.ts`; unit `FinanceCreditLimitCard.test.ts` |
| FIN-560 | View a partner's limit and edit it | cfo | The record section shows the configured value and whether it follows the company default, with the edit link only when the response says `can_manage`; the full-page editor sends both expected values (409 keeps the draft and reloads), allows a custom override, reset to default and zero exemption, refuses a custom equal to the default at the field, and returns to the partner record with the list origin preserved | `page /finance/partners/[partnerId]` `page /finance/partners/[partnerId]/credit-limit` `GET/PATCH /api/v1/finance/partners/[partnerId]/credit-limit` | automated | `apps/web/e2e/finance-credit-limits-mocked.spec.ts`; `liwan_finance/tests/test_finance_credit_limit.py` |
| FIN-561 | Reader and missing permission | analyst | A viewer (both reads, no manage or `can_manage: false`) sees the card and editor disabled with the view-only notice and no save; without `finance.setup.read` the partner section is hidden, its endpoint is not read, and the direct editor link is forbidden | `page /finance/partners/[partnerId]/credit-limit` | automated | `apps/web/e2e/finance-credit-limits-mocked.spec.ts` |
| FIN-562 | Post a customer invoice above the limit | cfo | Posting is never blocked; after success the record shows a non-blocking warning (`role="status"`) and no balances; a reload shows the posted record without the warning; posting a credit note shows no warning | `POST /api/v1/finance/invoices/[id]/post` | automated | `apps/web/e2e/finance-credit-limits-mocked.spec.ts`; `liwan_finance/tests/test_finance_credit_limit.py` (warn only, credit notes excluded) |

## Cheques (C1)

Pages: `/finance/cheques`, `/finance/cheques/new`, `/finance/cheques/[id]`, `/finance/cheques/deposits`,
`/finance/cheques/deposits/new`, `/finance/cheques/deposits/[id]`. The section `finance.cheques` hides them when off;
every route checks `finance.payments.read` (create/edit and the deposit batch: `finance.payments.manage`; post, bounce
and deposit validation: `finance.payments.post`). The list shows the KPI strip from `/cheques/summary`, the setup
readiness banner with a one-click `setup-journal` action, and keeps direction, status, timing (post-dated, matured, not
yet due), partner, payment and maturity date ranges and search in the URL. Actions reuse the payments approval panel.
Settings card `FinanceChequesSettingsCard` sits on `/settings/apps/finance` modules tab (post-dated switch, disabled
while the section is off, `postdated_cheques_open` at the switch); the journal editor on
`/settings/apps/finance/journals/[id]/edit` carries the bank account number/name, the incoming/outgoing payment-method
transit account pickers and (while the section is open) manual sequencing and the next cheque number; the sector
presets preview `modules.cheques` and `cheques_postdated` together.

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| FIN-C1-01 | Create an incoming post-dated cheque | cfo | Draft opens with number, bank and maturity after the payment date; the maturity field is hidden when post-dated cheques are off | `page /finance/cheques/new` `POST /api/v1/finance/cheques` | automated | `apps/web/e2e/finance-cheques-mocked.spec.ts` |
| FIN-C1-02 | Deposit batch refuses a cheque that is not yet payable | cfo | The immature cheque stays out of the batch and the form explains the refusal | `GET /api/v1/finance/cheques/deposits/eligible` `POST /api/v1/finance/cheques/deposits` | automated | `apps/web/e2e/finance-cheques-mocked.spec.ts` |
| FIN-C1-03 | Bounce a posted cheque | cfo | Inline date and reason; the record shows bounced and links the bounce entry in the accounting journal | `POST /api/v1/finance/cheques/<id>/bounce` | automated | `apps/web/e2e/finance-cheques-mocked.spec.ts` |
| FIN-C1-04 | Turn post-dated cheques off while some are still open | cfo | The switch stays on and shows `postdated_cheques_open` at the control; a stale revision reloads the settings (409) | `PATCH /api/v1/finance/settings` | automated | `apps/web/e2e/finance-cheques-mocked.spec.ts`, `FinanceChequesSettingsCard.test.ts` |
| FIN-C1-05 | Turn the cheques section off while a cheque is unsettled | cfo | The module switch stays on and shows the localized `cheques_unsettled` refusal; once settled it turns off and resets `cheques_postdated` | `PATCH /api/v1/finance/settings` `modules.cheques=false` | planned | `financeSettings.test.ts`, `FinanceModulesCard.vue` |
| FIN-C1-06 | List setup readiness and one-click cheque journal | cfo | A tenant without a check journal sees the setup banner; the action creates the journal and the banner clears | `GET /api/v1/finance/cheques/summary` `POST /api/v1/finance/cheques/setup-journal` | planned | `useChequeListPage.ts`, `chequeModel.test.ts` |
| FIN-C1-07 | Configure a bank journal for cheques | cfo | Bank account number and name save; the incoming manual and outgoing check-printing transit accounts are picked; manual sequencing and next cheque number show only while the cheques section is open | `page /settings/apps/finance/journals/[id]/edit` `PATCH /api/v1/finance/journals/<id>` | planned | `recordForms.test.ts`, `JournalEditor.vue` |
| FIN-C1-08 | Validate a deposit slip and reset it to draft | cfo | Inline confirm validates the batch (journal entry and cleared state appear), PDF downloads, and reset to draft is refused once cleared or while a bounced cheque is inside | `page /finance/cheques/deposits/[id]` `POST /api/v1/finance/cheques/deposits/<id>/validate` `.../reset-to-draft` `GET .../pdf` | planned | `useChequeDepositRecord.ts`, `ChequeDepositRecordBody.vue` |
| FIN-C1-09 | Issue and print an outgoing cheque | cfo | Outgoing cheque prints with the journal's manual sequence, mark-printed records the printed number, and its PDF link opens; a swept cheque blocks cancel/reset/bounce | `page /finance/cheques/[id]` `POST .../mark-printed` `GET .../pdf` | planned | `ChequeRecordBody.vue`, `ChequeRecordAside.vue` |
| FIN-C1-10 | Sector presets set cheques and post-dated cheques together | cfo | The preset preview lists `modules.cheques` and `cheques_postdated` from/to and applying writes both at the screen revision | `GET /api/v1/finance/settings/presets` `PATCH /api/v1/finance/settings` | planned | `financeSettings.test.ts`, `FinancePresetsCard.vue` |

## Multi-currency rates and FX revaluation (M1)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| FIN-563 | Configure currency revaluation policies (`fx_revaluation_method` default `open_items`, `fx_reversal` default `next_day`) and exchange accounts | cfo | Settings save with revision and audit event; card hidden when `modules.multi_currency` is off; fiscal setup saves exchange journal and gain/loss accounts | `page /settings/apps/finance?tab=sections` `PATCH /api/v1/finance/settings` `PATCH /api/v1/finance/setup/fiscal` | automated | `apps/web/e2e/finance-currency-mocked.spec.ts`, `TestFinanceCurrency.test_settings_config_and_switch` |
| FIN-564 | Enter month-end exchange rate, edit with conflict check, delete, and activate/deactivate currency | cfo | Root-company rate CRUD with 409 on stale `expected_rate` and duplicate date, 422 on locked period or company currency, global rates read-only 403, deactivation refused 422 `currency_in_use` when referenced | `page /settings/apps/finance/currencies` `page /settings/apps/finance/currencies/[code]` `page /settings/apps/finance/currencies/[code]/rates/new` `page /settings/apps/finance/currencies/[code]/rates/[id]/edit` `POST /api/v1/finance/currencies/[code]/rates` | automated | `apps/web/e2e/finance-currency-mocked.spec.ts`, `TestFinanceCurrency` |
| FIN-565 | Preview and post month-end FX revaluation, inspect reversal date and linked journal entries, then cancel and re-run | cfo | Preview shows totals, reversal date (`D+1` under `next_day`), lines and blockers; post repeats `basis_digest` (409 `fx_revaluation_changed` on drift); exempt from A1 entry approval while obeying period locks; cancel with reason reverses entries and unlocks re-run | `page /finance/accounting/fx-revaluations` `page /finance/accounting/fx-revaluations/new` `page /finance/accounting/fx-revaluations/[id]` `GET /api/v1/finance/fx-revaluations/preview` `POST /api/v1/finance/fx-revaluations` `POST /api/v1/finance/fx-revaluations/[id]/cancel` | automated | `apps/web/e2e/finance-currency-mocked.spec.ts`, `TestFinanceFxRevaluation` |
| FIN-566 | Settlement after revaluation never double-counts gain/loss (`next_day` and `none`, partial/full, payment register, bank reconciliation, unreconcile, backdated stale lock block) | cfo | Total exchange gain/loss matches an identical never-revalued company once settled; item `amount_residual_currency` and partner currency statement stay unchanged; bank proposals exclude FX lines; backdated settlement marks run stale and blocks period lock / year close | `POST /api/v1/finance/bank-statement-lines/[id]/reconcile` `GET /api/v1/finance/bank-statement-lines/[id]/reconcile-proposals` `POST /api/v1/finance/fiscal-years/[year]/close` | automated | `TestFinanceFxNoDouble`, `TestFinanceFxRevaluation.test_bank_proposals_and_reconcile_exclude_fx_lines` |
| FIN-567 | Multi-currency section switch (`modules.multi_currency`) off refuses every currency and FX route | cfo | Every currency/rate/FX route returns 403 `module_disabled` per record company (parent-on/branch-off and inverse); navigation hides currency and FX links | `GET /api/v1/finance/currencies` `GET /api/v1/finance/fx-revaluations` | automated | `TestFinanceCurrency.test_every_currency_route_follows_the_root_section_switch`, `TestFinanceFxRevaluation.test_branch_run_is_judged_by_its_own_company_from_either_session` |

## Fiscal positions and Saudi import VAT (T1)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| FIN-568 | Fiscal positions list, protected localization detail, create via panel, edit error recovery (`422 shared_tax_mapping` / `409 conflict`) and archive lifecycle (`422 position_in_use`) | cfo | Automatic Saudi localization position shows protected badge, locked localization mappings and member taxes without archive; manual position supports create, edit with dedicated-tax and reload recovery, archive and unarchive with `{revision}` | `page /settings/apps/finance/fiscal-positions` `page /settings/apps/finance/fiscal-positions/new` `page /settings/apps/finance/fiscal-positions/[id]` `page /settings/apps/finance/fiscal-positions/[id]/edit` `POST /api/v1/finance/fiscal-positions` `PATCH /api/v1/finance/fiscal-positions/[id]` `POST /api/v1/finance/fiscal-positions/[id]/{archive,unarchive}` | automated | `apps/web/e2e/finance-fiscal-positions-mocked.spec.ts` |
| FIN-569 | Partner fiscal position override set/clear and capability guard without `finance.taxes.manage` | cfo → accountant | Partner record shows `effective_fiscal_position` (Automatic/Manual) and `fiscal_position_override` when caller has `finance.taxes.read`; `finance.taxes.manage` edits override or clears back to `null`; partner manager without `finance.taxes.manage` sees read-only value and omits `fiscal_position_id` on save | `page /finance/partners/[id]` `page /finance/partners/[id]/edit` `GET /api/v1/finance/partners/[id]` `PATCH /api/v1/finance/partners/[id]` | automated | `apps/web/e2e/finance-fiscal-positions-mocked.spec.ts` |
| FIN-570 | Vendor bill live `tax-preview`, `purchase_nature_required` warning, imported goods -> prefilled customs VAT bill pair and imported services reverse-charge preview | accountant → cfo | Cross-border vendor bill without `purchase_nature` shows live preview warning; choosing `goods` resolves 0% import tax (`8(B)`), renders customs guidance, and saved bill detail exposes "Record customs VAT bill" CTA prefilling `purchase_nature=customs_vat&ref=...`; `customs_vat` resolves 100% division tax (`8(T)`) and `service` resolves 15% reverse-charge (`9(B)/9(T)`) | `page /finance/purchases/bills/new` `page /finance/purchases/bills/[id]` `POST /api/v1/finance/invoices/tax-preview` `POST /api/v1/finance/invoices` | automated | `apps/web/e2e/finance-fiscal-positions-mocked.spec.ts` |
| FIN-571 | Settings taxes list and editor handle stock `division` amount type (100% import customs VAT) read-only | cfo | `division` tax renders `%` division badge in `/settings/apps/finance/taxes` and remains read-only in `/settings/apps/finance/taxes/[id]/edit`; new taxes remain limited to `percent` and `fixed` | `page /settings/apps/finance/taxes` `page /settings/apps/finance/taxes/[id]/edit` | planned | Covered in `recordForms.test.ts`; verify on real Odoo Saudi company |
| FIN-572 | Posted import bills and VAT return drilldown into ZATCA boxes 8(B), 8(T), 9(B) and 9(T) | accountant → auditor | Posted bill with `purchase_nature` shows VAT return drilldown CTA scoped to the invoice month; real Odoo posting lands in the corresponding VAT return lines | `page /finance/purchases/bills/[id]` `page /finance/reports/vat-return` `GET /api/v1/finance/reports/vat-return` | planned | Real-Odoo acceptance check paired with backend T1 tests |

## Recurring entries and schedules (R1)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| FIN-573 | Configure `recurring_on_lock` policy and turn off `modules.recurring` while scheduled documents exist | cfo | `recurring_on_lock` saves with revision (`refuse_notify` / `next_open_day`); disabling `recurring` with `scheduled_document_count > 0` requires inline confirmation before PATCH | `page /settings/apps/finance?tab=sections` `PATCH /api/v1/finance/settings` | automated | `apps/web/e2e/finance-recurring-mocked.spec.ts` |
| FIN-574 | Recurring entry template CRUD (list, create panel, detail with `L1..Ln` formulas, edit page, delete confirm) | accountant | Templates list searches and links to record; create panel and edit page validate sequences and formula grammar (`L1..Ln`); delete confirms inline without affecting generated entries | `page /finance/accounting/templates` `page /finance/accounting/templates/new` `page /finance/accounting/templates/[id]` `page /finance/accounting/templates/[id]/edit` | automated | `apps/web/e2e/finance-recurring-mocked.spec.ts` |
| FIN-575 | Generate draft entry from a recurring template with optional posting schedule | accountant → cfo | Create panel over template collects date, input-line amounts and optional schedule; sends `Idempotency-Key` and navigates to the new draft entry with schedule summary | `page /finance/accounting/templates/[id]/entries/new` `POST /api/v1/finance/entry-templates/[id]/entries` | automated | `apps/web/e2e/finance-recurring-mocked.spec.ts` |
| FIN-576 | Schedule, edit, hold banner, and inline-confirmed stop on a draft journal entry, customer invoice, or vendor bill | cfo | Record aside displays schedule status, author, origin link, held reason and next step; dedicated `/schedule` page saves frequency and `until`; stop confirms inline and clears schedule | `page /finance/accounting/entries/[id]/schedule` `page /finance/sales/invoices/[id]/schedule` `page /finance/purchases/bills/[id]/schedule` `PUT /DELETE /api/v1/finance/{entries,invoices}/[id]/schedule` | automated | `apps/web/e2e/finance-recurring-mocked.spec.ts` |
| FIN-577 | Filter journal entries, customer invoices, and vendor bills by `schedule=scheduled|held` | accountant | List displays frequency/held badge chip per row and filters URL and API query by `schedule=scheduled` or `schedule=held`; refunds hide schedule filter | `page /finance/accounting/entries` `page /finance/sales/invoices` `page /finance/purchases/bills` | automated | `apps/web/e2e/finance-recurring-mocked.spec.ts` |
| FIN-578 | Held recurring document bell notification (`finance.recurring_held`) | cfo | Bell row parses contract and opens the held entry, customer invoice, or vendor bill record page | `GET /api/v1/notifications` | automated | Covered in `apps/web/app/modules/finance/__tests__/bell.test.ts` |
