# Finance completion: gap register

Branch `codex/finance-completion`, started 2026-10-20 from `main` (`d2e11e8`). This file is the working register
for closing the Finance application's gaps. Update the status column in the same commit that changes a gap.

## Evidence rules

- **Confirmed (C)**: read in the code at the cited path; the gap exists in this checkout.
- **Partial (P)**: some of the behaviour exists; the missing part is stated.
- **To verify (V)**: not established by reading; needs a run on a scratch database.
- Nothing here is a runtime result. The session that wrote this register had **no Odoo runtime** (no Odoo core
  checkout, no `odoo-bin`, no installed OCA addons, PostgreSQL cluster down), so no Odoo test was run and no
  percentage of completion is claimed.

## Stage 0 verification of the stated gaps (code reading only)

| # | Claim | Result | Evidence |
|---|---|---|---|
| 1a | Accounts are read-only besides the Saudi chart load | **C** | `controllers/finance_accounts.py` has only `GET /accounts`; `controllers/finance_setup.py` has `POST /setup/chart` |
| 1b | Journals, taxes, payment methods/terms, bank accounts, asset profiles have no management routes | **C** | `controllers/finance_journals.py` is `GET` only; no tax, payment-term or bank-account controller; `GET /asset-profiles` only (`finance_assets.py:47`) |
| 2a | Payment registration needs posted invoices and refuses more than the open balance | **C** | `finance_payments.py:34-46` (`not_posted`), `:85` (`amount_exceeds_residual`); `POST /payments` takes `invoice_ids` |
| 2b | No standalone receipt/payment, advance, allocation, refund of unallocated balance, internal transfer | **C** at Stage 0 (historical), since built: see G4 and G5 | `finance_payments.py` routes at Stage 0: list, register, cancel, reset-to-draft only |
| 3a | No bank-statement file import | **C**, fixed | CSV, OFX and CAMT import through one preview/import route family (`finance_bank_import.py`) |
| 3b | No undo of a reconciliation, reconcile models/rules, multi-partner match, FX differences | **C** at Stage 0 (historical); undo of a reconciliation since built (G7), the rest still open | Stage 0: only `reconcile` and `reconcile-proposals` routes existed; now also `unreconcile` in `finance_bank.py` |
| 3c | Bank statements limited to bank journals | **C**, fixed | statements and imports now accept cash journals; reconciling a cash-journal line is not yet tested |
| 4a | Asset sale/disposal and gain/loss | **C** | `finance_assets.py` routes: profiles, list, get, create, validate, compute-depreciation |
| 4b | Asset correction, creation from a purchase bill, profile management | **C** / **V** | no route; bill linkage depends on OCA `account_asset_management` profile on the product/account (not run) |
| 5a | No cash-flow statement | **C** | no `cash` match in `odoo-addons/liwan_finance`, `apps/web/app`, `packages/contracts/src`; `data/finance_mis_reports.xml` defines profit-loss, balance-sheet, zakat only |
| 5b | VAT report is per-tax totals, not return boxes | **C** | `models/vat_report.py` groups by tax; the Saudi return is data-only in Community (docstring) |
| 5c | Opening balances, prior periods, late-dated adjustments in reports | **V** | `tests/test_finance_statements_parity.py` exists; scope not yet read |
| 6a | Zakat is an administrative base, not a return | **C** | `GET /reports/zakat-base` over a MIS report; no accountant-review state |
| 6b | Withholding report limits | **P** | `models/withholding_report.py` identifies taxes by the tags of the stock Saudi withholding return and counts posted lines; customer-withheld-from-company case not handled |
| 7 | ZATCA refuses any api mode but sandbox (2026-10-20) | **C, changed 2026-11-28** | `models/zatca_runtime.py` and `models/zatca_service.py` admit sandbox and simulation (`preprod`); entering `prod` answers 422 `zatca_mode_not_allowed` pending the policy's P11 evidence, a stored `prod` value keeps its read-only value and refuses every environment change, and the onboarding, submission, retry and native cron paths fail closed without a reset |
| 8 | One account cannot be budgeted for two cost centers in the same period | **C** | `README.md` "Cost centers" budget section: OCA's overlap rule per account; one analytic account per line; no commitments, copy, or budget control |

Section 3 items of the brief (opening balances, payroll/expenses/purchases/inventory/projects links, currencies and
revaluation, create/approve/post/pay segregation, audit completeness, idempotency and concurrency) are all **V**.
Audit exists for chart load, fiscal writes, ZATCA (`models/audit_event.py`, `GET /audit-events`); its coverage of
payment and entry operations is not yet read.

## Gap register

Status: `open` / `blocked` / `in progress` / `done`. Priority follows the brief's order.

| ID | Area | Gap | Files expected to change | Acceptance criteria | Status |
|---|---|---|---|---|---|
| G1 | Setup | Account create/update/archive with used-account guards (API and web screens built; browser verification pending) | `controllers/finance_accounts.py`, `serializers/account.py`, `models/setup_service.py` or a new service, contracts, web | Create/PATCH/archive through `/api/v1/finance/accounts`; type change refused when the account has posted items; archive refused with a non-zero balance or open items; audit event per write; tests for 403, other company, locked period | **in progress**: routes, capability, ACL, audit, contracts and 11 tests done; screens built, not visually verified in a browser |
| G2 | Setup | (journals, taxes, payment terms and asset profiles API done with tests) Payment methods, bank accounts (`res.partner.bank` + journal link), asset profiles: manage routes | per resource controller + serializer + capability | A new company can be configured end to end from LiwanOS | in progress |
| G3 | Setup | New-company end-to-end configuration test from LiwanOS only | `tests/test_finance_new_company.py` | Scratch-database test: empty company to first posted invoice with no Odoo UI step | **partial**: chart, accounts, tax, term, journals, vendor, bill, payment and trial balance pass through the routes; a Saudi sales invoice is not covered because posting needs a ZATCA-onboarded journal (G12), and company identity (VAT, registry) is still written outside this flow |
| G4 | Payments (done in the API: standalone receipt/payment, advances, allocate/unallocate to invoices and payments, 13 tests; screens built, browser verification pending) | Standalone receipt/payment, customer/vendor advances, allocation to invoices later | `finance_payments.py`, `serializers/payment.py` | `account.payment` without invoices; allocate/unallocate through reconciliation; overpayment becomes unallocated balance | open |
| G5 | Payments (internal transfer built: `POST /api/v1/finance/payments/transfer` posts two paired payments through the company's own `transfer_account_id`, answering 422 `transfer_account_missing` until the accountant sets it in the finance setup; cancel, reset-to-draft and post act on a valid visible same-company pair together, a standalone payment unchanged, and any other pair is refused 422 `invalid`; each needs both legs eligible: cancel refuses a leg already cancelled or rejected and leaves a locked period to Odoo, undoing the whole request on any refusal, reset-to-draft and post check the period lock of each leg before either changes; post reconciles the transfer account on the account the legs were created with; a draft leg is not edited on its own (422 `transfer_leg`, message localized by the server); the paired post, reset and edit guard are covered by 21 tests in `tests/test_finance_transfers.py`, and the managed scratch run of `liwan_finance` and `liwan_hr_finance` (`npm run test:odoo -- --addons liwan_finance,liwan_hr_finance --no-dependents`) passed 987 tests with 0 failures and 0 errors; limitation: a journal whose outstanding payment account is the transfer account has its pair refused, so use a dedicated account; the behavior is documented in `odoo-addons/liwan_finance/README.md`; `TransferForm.vue` built, not verified in a browser; refund of unallocated balance, draft correction and re-post done) | Internal transfers (bank/cash/bank) as a paired payment over the transfer account, refund of unallocated balance, draft correction and re-post | `finance_payments.py` | transfer posts balanced pair; period-locked and permission denials tested | **in progress**: browser verification pending, no release evidence |
| G6 | Bank (CSV, OFX and CAMT import done: preview, balance check, duplicate prevention; OFX read by a small parser in `liwan_finance`, CAMT by the pinned OCA/bank-statement-import engine (owner approval 2026-11-01); screens built, browser verification pending) | Statement import with preview, balance check, duplicate prevention (CSV column mapping; OFX `FITID`) | `finance_bank.py` or new `finance_bank_import.py`, serializers | duplicate file/line rejected; ending balance verified; nothing written before confirm | open |
| G7 | Bank (unreconcile, statement correction/deletion and certain-match auto-reconcile done; a wrong bank-statement match on a payroll salary payment can be undone, only the run's salaries-payable to salary-payment match stays protected (`liwan_hr_finance`); changed 2026-12-06: the wrong-item defect is closed, the certain match is proven over every row the search can see before a line is settled. The candidates are narrowed in SQL and read in id order to exhaustion with no cap (the 1,000 limit is the manual proposals' alone), the amount is compared at the company currency's precision, the entry number must be a whole case-insensitive token of the reference (`INV/0001` does not match `INV/00010`), two or more candidates are `ambiguous` and nothing is written (no residual, statement or audit change), and apply locks and rechecks the line and its item; the route, the response `{applied, matched, review}` and the statuses are unchanged. 16 tests in `tests/test_finance_bank.py` cover this gap, 7 of them added with the change (counted in the code; the passing run is not recorded here), one a two-cursor race that pins one reconciliation under concurrent applies. Read in the code and not covered by a test: a busy lock is `failed`, a line in a currency other than the company's or a lone open item in a foreign currency is `no_match`, and the search reads the line's company only (a branch scope is not exercised). Residual beside the busy lock: an exactly matching item committed after the search read its page, or after the pre-lock search and before the lock, is not counted; this affects ambiguity reporting only, since the settled item still clears the line to the currency precision, the second stays open and `unreconcile` exists. FX differences, partial/multiple auto-matching and OCA reconcile models open) | Unreconcile, statement correction, FX differences, cash journals, reconcile-model rules with review of uncertain matches | `finance_bank.py` | partial, multiple, fee and difference matches tested | open |
| G8 | Assets (disposal with gain or loss done, 6 tests; correction of a validated asset, creation from a purchase bill and profile management still open) | Sale/disposal with gain/loss entry, correction of validated asset, bill linkage, profile management, recompute on change without touching posted lines | `finance_assets.py` | disposal entry balances; posted depreciation untouched | open |
| G9 | Reports (indirect cash-flow statement done with its closing check, 6 tests; screen built but not visually verified; print/export and accountant classification review open) | Cash-flow statement from an accounting source, traceable to lines | `data/finance_mis_reports.xml`, `finance_mis_reports.py`, contracts, web | Opening cash plus net movement equals closing cash for a tested month; marked non-statutory | open |
| G10 | Reports (VAT return boxes 1-16 with drill-down to the items done, 6 tests; screen built but not visually verified; accountant review and print/export open) | VAT return mapped to return boxes; print/export/drill to source document | `models/vat_report.py`, web | box totals equal the posted lines by tag | open |
| G11 | Tax (company adjustments and a separate review capability with a stated credential and a stale check done, 10 tests; the template's formula itself still needs a Saudi CPA, so it stays management information) | Zakat inputs/exclusions configurable per company; accountant review state required before "approved" | `models/`, `finance_mis_reports.py` | cannot reach an approved state without the review capability; labelled management information until then | open |
| G12 | ZATCA (stuck-document work list added, 4 tests; the environment policy is approved and the sandbox/simulation switch is implemented in the local product; production entry is refused) | Preprod/production switch per company, per-company secrets, retry, stuck-document view, standard/simplified/notes | `models/zatca_service.py`, `finance_zatca.py` | **no production activation** until P11 evidence, the D5 terms and a separate release authorization; production entry stays 422 `zatca_mode_not_allowed` | blocked (B3) |
| G13 | Budgets (cost-center split and distribution done with OCA's overlap switch, 6 tests; copying, KPI/group lines, commitments and over-budget control remain optional) | Distribute one account's budget across cost centers (several lines of the same account in one period), without breaking OCA's overlap rule | `models/budget.py`, `finance_budgets.py` | needs a design decision: relax OCA's overlap constraint per analytic account, or one line with distribution | open (design) |
| G14 | Cross-cutting (Idempotency-Key on the document and payment creating routes done, 18 tests in `tests/test_finance_idempotency.py`, 7 as originally counted; the create-transfer route of G5 takes the same key too, still without a replay test of its own; audit events now cover accounts, journals, taxes, terms, payments, imports and disposals; create/approve/post segregation not reviewed. Replay access closed 2026-12-06 on branch `finance-idempotency-replay`, last code and test commit `f859ae319`: before the first delivery and again on a matched replay of `POST /payments`, `/invoices/<id>/credit-note` and `/invoices/<id>/debit-note`, a read-only guard requires the route's capability in the owning company of the payment or note and of every referred record. A lost grant, or a deleted, hidden or unreadable record, answers a bare 403 `forbidden` that returns none of the stored body, keeps the claim, and lets a restored grant read the original answer. Behaviour: `odoo-addons/liwan_finance/README.md`, section Repeated requests. Recorded check, the lead's final run on the tree of `f859ae319`, not rerun for this entry: `npm run test:odoo -- --addons liwan_finance,liwan_api --no-dependents --shards 3` on scratch clones, 1405 tests, 0 failed, 0 errors. Not exercised: a refusal that arrives after the write created the record, because the test revokes the grant before the request. Not verified: production data) | Idempotency of payment/entry creation, audit coverage for payment/entry/reversal, segregation of create/approve/post | `models/audit_event.py`, controllers | duplicate request creates one record; audit event for each sensitive write | open: replay access closed; the transfer route's own replay test and the create/approve/post segregation review remain |

## Blockers needing the owner

- **B1 (resolved for accounts, 2026-10-20): no `sudo()`.** Stock grants account writes to `account.group_account_manager`,
  which LiwanOS never implies. The accounts route follows the cost-center and budget precedent instead: a dedicated
  capability group (`finance.accounts.manage`) with create/write ACL rows on `account.account` in
  `security/ir.model.access.csv`, so no new R7 case and no `Architecture-approved-by:` trailer. Journals, taxes,
  payment terms and bank accounts are to follow the same pattern; if one needs real elevation (for example a journal's
  sequences), that single case still needs the owner's trailer.
- **B2 (resolved 2026-10-20): runtime.** Odoo 19 at `deploy/odoo/ODOO_COMMIT`, the pinned OCA repos and PostgreSQL 16 were
  provisioned in the session (outside the repository) and tests run on `liwan_scratch_*` databases only. Baseline of
  `liwan_finance` at `main`: 417 tests, 0 failed.
- **B3: ZATCA production.** The environment policy is approved (D1, D2-D4 and D6 decided; D5 a release gate). Sandbox and
  simulation are usable; entering production answers 422 `zatca_mode_not_allowed` until the P11 go-live evidence, the D5
  terms and a separate release authorization. No production activation is allowed before then.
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
depreciation (asset profiles cannot yet be made through the routes) and no foreign currency.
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
