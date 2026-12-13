# Finance completion: gap register

Working register for closing the Finance application's gaps, opened 2026-10-20. Update the status column in the same
commit that changes a gap.

## Evidence rules

- **Confirmed (C)**: read in the code at the cited path; the gap exists in this checkout.
- **Partial (P)**: some of the behaviour exists; the missing part is stated.
- **To verify (V)**: not established by reading; needs a run on a scratch database.
- Statuses come from reading the code and the tests in this checkout. Nothing here is a runtime result and no
  percentage of completion is claimed; run the tests on a scratch database for evidence.

## Stated gaps and their state in the code

| # | Claim | Result | Evidence |
|---|---|---|---|
| 1a | Accounts are read-only besides the Saudi chart load | **fixed** | `controllers/finance_accounts.py`: list, get, create, `PATCH`, archive, unarchive; `controllers/finance_setup.py`: `POST /setup/chart` |
| 1b | Journals, taxes, payment terms, bank accounts, asset profiles have no management routes | **fixed** except payment methods and the company's own bank account | create/`PATCH`/archive in `finance_journals.py`, `finance_taxes.py`, `finance_payment_terms.py`, `finance_asset_profiles.py` and, for partner bank accounts, `finance_partner_banks.py`; no payment-method controller, and `finance_journals.py` carries no bank account field |
| 2a | Payment registration needs posted invoices and refuses more than the open balance | **fixed** | `POST /payments/standalone`, `/payments/<id>/post`, `/allocate`, `/unallocate` in `finance_payments.py` |
| 2b | No standalone receipt/payment, advance, allocation, refund of unallocated balance, internal transfer | **fixed** | `finance_payments.py`; tests `test_finance_payment_standalone.py`, `test_finance_transfers.py` (see G4, G5) |
| 3a | No bank-statement file import | **fixed** | CSV, OFX and CAMT through one preview/import route family (`finance_bank_import.py`) |
| 3b | No undo of a reconciliation, reconcile models/rules, multi-partner match, FX differences | undo **fixed**; the rest **open** | `unreconcile` route in `finance_bank.py`; its class docstring lists reconcile models and rules, matching a line with several partners and foreign-currency exchange differences as not covered |
| 3c | Bank statements limited to bank journals | **fixed** | cash journals take statements and imports (`tests/test_finance_bank_import.py`, `test_a_cash_journal_takes_statements_and_imports`); reconciling a cash-journal line has no test |
| 4a | Asset sale/disposal and gain/loss | **fixed** | `POST /assets/<id>/dispose` (`finance_assets.py`); `tests/test_finance_asset_disposal.py` |
| 4b | Asset correction, creation from a purchase bill, profile management | bill linkage and profile management **fixed**; correction of a validated asset **open** | vendor-bill lines take `asset_profile_id` (`finance_invoices.py`, `tests/test_finance_invoice_assets.py`); `finance_asset_profiles.py`; `PATCH /assets/<id>` accepts a draft asset only (`not_draft`, `finance_assets.py`) |
| 5a | No cash-flow statement | **fixed** | `controllers/finance_cash_flow.py`, `models/cash_flow_report.py`; `tests/test_finance_cash_flow.py` |
| 5b | VAT report is per-tax totals, not return boxes | **fixed** | `GET /reports/vat-return` and `/reports/vat-return/items` (`finance_reports.py`), `models/vat_return.py`; `tests/test_finance_vat_return.py`; `models/vat_report.py` stays the per-tax report |
| 5c | Opening balances, prior periods, late-dated adjustments in reports | **V** | `tests/test_finance_statements_parity.py` exists; its scope against this claim is not read |
| 6a | Zakat is an administrative base, not a return | **C**, review state added | `GET /reports/zakat-base` over a MIS report; adjustments and `zakat/reviews` in `finance_zakat.py`; the formula stays management information (B4) |
| 6b | Withholding report limits | **P** | `models/withholding_report.py` identifies taxes by the tags of the stock Saudi withholding return and counts posted lines; customer-withheld-from-company case not handled |
| 7 | ZATCA refuses any api mode but sandbox (2026-10-20) | **C, changed 2026-12-09** | `models/zatca_runtime.py` and `models/zatca_service.py` admit sandbox, simulation (`preprod`) and production; the mode moves forward only, production is never left, and a switch to production needs complete company data, no rejected, blocked or in-flight document and the responsibility acknowledgement |
| 8 | One account cannot be budgeted for two cost centers in the same period | **fixed** | `POST /budgets/<id>/lines/distribute` (`finance_budgets.py`, audit event `budget_lines_distributed`); copying, KPI/group lines, commitments and over-budget control are not built |

The remaining items of the brief (opening balances, payroll/expenses/purchases/inventory/projects links, currencies and
revaluation, create/approve/post/pay segregation, idempotency and concurrency) are **V** except where a gap below
records them. Audit events are written by `liwan.finance.audit.event` (`models/audit_event.py`, `GET /audit-events`)
for accounts, journals, taxes, payment terms, partners and their bank accounts, invoices, credit and debit notes, entries, payments
(create, change, post, cancel, reset, allocate, transfer), bank statements and reconciliation, assets and profiles,
budgets, zakat and ZATCA actions; no create/approve/post segregation was found in the controllers or models.

## Gap register

Status: `open` / `blocked` / `in progress` / `done`. Priority follows the brief's order.

| ID | Area | Gap | Files expected to change | Acceptance criteria | Status |
|---|---|---|---|---|---|
| G1 | Setup | Account create/update/archive with used-account guards (API and web screens built; browser verification pending) | `controllers/finance_accounts.py`, `serializers/account.py`, `models/setup_service.py` or a new service, contracts, web | Create/PATCH/archive through `/api/v1/finance/accounts`; type change refused when the account has posted items; archive refused with a non-zero balance or open items; audit event per write; tests for 403, other company, locked period | **done** in the API (`tests/test_finance_account_write.py`); screens built, not visually verified in a browser |
| G2 | Setup | Journals, taxes, payment terms, asset profiles and partner bank accounts have manage routes. Still missing: payment methods and the company's own bank account with its journal link | per resource controller + serializer + capability | A new company can be configured end to end from LiwanOS | **in progress** |
| G3 | Setup | New-company end-to-end configuration test from LiwanOS only | `tests/test_finance_new_company.py` | Scratch-database test: empty company to first posted invoice with no Odoo UI step | **partial**: chart, accounts, tax, term, journals, vendor, bill, payment and trial balance pass through the routes; a Saudi sales invoice is not covered because posting needs a ZATCA-onboarded journal (G12), and company identity (VAT, registry) is still written outside this flow |
| G4 | Payments | Standalone receipt/payment, customer/vendor advances, allocation to invoices later, refund of an unallocated balance by an outbound payment, draft correction (`PATCH`) and re-post; screens built, browser verification pending | `finance_payments.py`, `serializers/payment.py` | `account.payment` without invoices; allocate/unallocate through reconciliation; overpayment becomes unallocated balance | **done** in the API (`tests/test_finance_payment_standalone.py`, `test_finance_payment_write.py`) |
| G5 | Payments | Internal transfer: `POST /api/v1/finance/payments/transfer` posts two paired payments through the company's own `transfer_account_id`, answering 422 `transfer_account_missing` until the accountant sets it in the finance setup. Cancel, reset-to-draft and post act on a valid visible same-company pair together, a standalone payment unchanged, and any other pair is refused 422 `invalid`. Each needs both legs eligible: cancel refuses a leg already cancelled or rejected and leaves a locked period to Odoo, undoing the whole request on any refusal; reset-to-draft and post check the period lock of each leg before either changes; post reconciles the transfer account on the account the legs were created with. A draft leg is not edited on its own (422 `transfer_leg`, message localized by the server). Limitation: a journal whose outstanding payment account is the transfer account has its pair refused, so use a dedicated account. Behavior: `odoo-addons/liwan_finance/README.md`; `TransferForm.vue` built, not verified in a browser | `finance_payments.py` | transfer posts balanced pair; period-locked and permission denials tested | **done** in the API (`tests/test_finance_transfers.py`); browser verification pending, no release evidence |
| G6 | Bank | CSV, OFX and CAMT import: preview, balance check, duplicate prevention. OFX is read by a small parser in `liwan_finance`, CAMT by the pinned OCA/bank-statement-import engine (owner approval 2026-11-01); a file with several statements and a zipped CAMT are refused; screens built, browser verification pending | `finance_bank_import.py`, serializers | duplicate file/line rejected; ending balance verified; nothing written before confirm | **done** in the API (`tests/test_finance_bank_import.py`, `test_finance_bank_import_files.py`) |
| G7 | Bank | Unreconcile, statement correction/deletion and certain-match auto-reconcile are built (`finance_bank.py`, `tests/test_finance_bank.py`). Auto-reconcile settles a line only when exactly one candidate matches: the amount is compared at the company currency's precision, the entry number must be a whole case-insensitive token of the reference (`INV/0001` does not match `INV/00010`), two or more candidates are `ambiguous` and nothing is written, and apply locks and rechecks the line and its item; the response is `{applied, matched, review}`. Candidates for the manual proposals are capped at 1,000 (`MAX_PROPOSAL_CANDIDATES`), the auto-match search is not. A line in a currency other than the company's or a lone open item in a foreign currency is `no_match`, and a busy lock is `failed`. A wrong bank-statement match on a payroll salary payment can be undone; only the run's salaries-payable to salary-payment match stays protected (`liwan_hr_finance`). An exactly matching item committed between the search and the lock is not counted, which affects ambiguity reporting only. Not covered: FX differences, partial or multiple auto-matching, matching a line with several partners and OCA reconcile models | Reconcile-model rules with review of uncertain matches, FX differences, partial and multiple matches | `finance_bank.py` | partial, multiple, fee and difference matches tested | **open** for the items not covered |
| G8 | Assets | Disposal with gain or loss (`POST /assets/<id>/dispose`, `tests/test_finance_asset_disposal.py`), creation from a vendor-bill line with `asset_profile_id` (`tests/test_finance_invoice_assets.py`), profile management (`finance_asset_profiles.py`, `tests/test_finance_asset_profiles.py`) and draft-asset correction (`PATCH`, `DELETE`, `tests/test_finance_asset_draft_edit.py`) are built. Correction of a validated asset and recompute on change without touching posted lines are not | `finance_assets.py` | disposal entry balances; posted depreciation untouched | **in progress**: validated-asset correction open |
| G9 | Reports | Indirect cash-flow statement with its closing check (`finance_cash_flow.py`, `tests/test_finance_cash_flow.py`); screen built but not visually verified. Print/export and accountant classification review are open | `data/finance_mis_reports.xml`, `finance_mis_reports.py`, contracts, web | Opening cash plus net movement equals closing cash for a tested month; marked non-statutory | **in progress**: print/export and review open |
| G10 | Reports | VAT return boxes 1-16 with drill-down to the items (`finance_reports.py`, `models/vat_return.py`, `tests/test_finance_vat_return.py`); screen built but not visually verified. Accountant review and print/export are open | `models/vat_report.py`, web | box totals equal the posted lines by tag | **in progress**: review and print/export open |
| G11 | Tax | Company zakat adjustments and a separate review capability with a stated credential and a stale check (`finance_zakat.py`, `tests/test_finance_zakat.py`). The template's formula itself still needs a Saudi CPA (B4), so it stays management information | `models/`, `finance_mis_reports.py` | cannot reach an approved state without the review capability; labelled management information until then | **in progress**: formula review open |
| G12 | ZATCA | Stuck-document work list (`GET /zatca/documents`), forward environment switch per company, production included, retry and onboarding are implemented in the local product; the environment policy is approved (B3) | `models/zatca_service.py`, `finance_zatca.py` | production opens from the first production deployment (owner decision 2026-12-09); the owner updates the external SaaS terms | **done** in the local product (`tests/test_finance_zatca_flow.py`, `test_zatca_environment.py`); B3 released |
| G13 | Budgets | Distribute one account's budget across cost centers (several lines of the same account in one period) through `POST /budgets/<id>/lines/distribute` (`finance_budgets.py`, `tests/test_finance_budgets.py`). Copying as a route, KPI/group lines, commitments and over-budget control remain optional and unbuilt | `models/budget.py`, `finance_budgets.py` | distribution lines sum to the source amount without breaking OCA's overlap rule | **done** for the distribution |
| G14 | Cross-cutting | `Idempotency-Key` on the document and payment creating routes (`tests/test_finance_idempotency.py`); the create-transfer route of G5 takes the same key, with no replay test of its own. A read-only guard requires the route's capability in the owning company of the payment or note and of every referred record, before the first delivery and again on a matched replay of `POST /payments`, `/invoices/<id>/credit-note` and `/invoices/<id>/debit-note`; a lost grant, or a deleted, hidden or unreadable record, answers a bare 403 `forbidden` that returns none of the stored body, keeps the claim, and lets a restored grant read the original answer. Behavior: `odoo-addons/liwan_finance/README.md`, section Repeated requests. Audit coverage is listed under the stated gaps; not exercised: a refusal that arrives after the write created the record, because the test revokes the grant before the request | `models/audit_event.py`, controllers | duplicate request creates one record; audit event for each sensitive write | **open**: the transfer route's own replay test and the create/approve/post segregation review remain |


## Blockers needing the owner

- **B1 (resolved for accounts, 2026-10-20): no `sudo()`.** Stock grants account writes to `account.group_account_manager`,
  which LiwanOS never implies. The accounts route follows the cost-center and budget precedent instead: a dedicated
  capability group (`finance.accounts.manage`) with create/write ACL rows on `account.account` in
  `security/ir.model.access.csv`, so no new R7 case and no `Architecture-approved-by:` trailer. Journals, taxes,
  payment terms, asset profiles and partner bank accounts follow the same pattern; if one needs real elevation (for example a journal's
  sequences), that single case still needs the owner's trailer.
- **B2 (resolved 2026-10-20): runtime.** Odoo 19 at `deploy/odoo/ODOO_COMMIT`, the pinned OCA repos and PostgreSQL 16 are
  provisioned outside the repository and tests run on `liwan_scratch_*` databases only (`docs/agents/odoo-rules.md`).
- **B3: ZATCA production (released 2026-12-09).** The environment policy is fully decided. Production opens from the first
  production deployment; the owner updates the external SaaS terms.
- **B4: a qualified Saudi accountant** must review the VAT-return mapping, the Zakat inputs and the expected figures of
  the month cycle before any of them is called approved.

## Findings from the first runs (2026-10-20)

- F1 (fixed): the invoice route could not choose a journal, so a journal made through the new routes was unusable. `journal_id` is now accepted at creation.
- F2 (fixed by design): a tax created without a tax account books its amount on the expense or income account of the line (seen in a run: 1150 booked on the expense account for a 1000 + 15% bill). `tax_account_id` is therefore required.
- F3 (open): posting a Saudi sales invoice needs a ZATCA-onboarded journal, so a new company cannot invoice customers until sandbox onboarding succeeds (G12).
- F4 (fixed): a payment reset to draft and posted again is no longer linked to its invoice in Odoo (its invoice stays unpaid). The new `post` and `allocate` routes let the user finish it; `invoices` is read from reconciliations because Odoo's stored `reconciled_invoice_ids` still names the old invoice.

## Month cycle (2026-10-20)

`odoo-addons/liwan_finance/tests/test_finance_month_cycle.py` runs a fresh company through the routes only: chart, an
account for capital, partners, opening balances as one posted entry, a sale, a credit note, a bill, a customer advance
allocated to the sale, a partial bill payment, a CSV bank statement with a fee reconciled to an expense account, then the
profit and loss (revenue 9000, net profit 4975), the VAT return (box 1: 9000 / 1350, box 7: 4000 / 600, net VAT 750), the cash
flow (opening 50000, closing check 0), the trial balance, the balance sheet difference (0) and the aged receivable (27350).
The expected figures are worked out in the test's docstring for an accountant to check. Shortcuts that are not product
behavior: the ZATCA e-invoicing format is taken off the fresh company's journals (F3), and the month holds no fixed asset
depreciation and no foreign currency.
Not yet in the cycle: depreciation, returns of a purchase, a second company, the year-end close, a period lock.

## Screens (2026-10-21)

The LiwanOS screens for the functions above. Evidence for all of them is type checking, unit tests of the models and the page-template rules of
`tools/ui_policy.py` (`PAGE_TEMPLATES`); none was opened in a browser (no Chromium in the session), so they are **not visually verified**.

| Area | Screen | Status |
| --- | --- | --- |
| Setup | accounts, journals, taxes, payment terms, asset profiles under `/settings/apps/finance/*` | built |
| Payments | standalone receipt or payment (`?kind=standalone`), post, allocate, unallocate | built, with draft edit |
| Bank | CSV, OFX and CAMT import (`?kind=import`: columns and mapping for CSV, lines and suggested balances for OFX and CAMT, preview, balances), auto-match, undo match | built, with statement correction and delete |
| Assets | sell or scrap on the record | built |
| Reports | cash flow, VAT return with drill-down | built |
| Zakat | adjustments and review on the Zakat base report | built |
| Budgets | cost center split on the form, split between cost centers on the lines | built |
| ZATCA | work list of documents waiting on ZATCA | built |

Not built: multi-statement files (refused with 422) and zipped CAMT.
