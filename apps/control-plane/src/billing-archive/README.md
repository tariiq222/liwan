# Billing archive (D4a)

Exports every billing record that the D4 drop migrations will remove into one self-checking folder, and proves the
folder complete and unchanged. The folder can be read and verified with no LiwanOS code (`sha256sum`, a text editor
and a browser are enough).

```
BILLING_ARCHIVE_DATABASE_URL=postgres://<read-only role>@host/db \
  npm -w apps/control-plane run billing-archive -- export --out <absolute dir> [--label <text>]
npm -w apps/control-plane run billing-archive -- verify <dir> [--expect <data_checksum>] [--expect-manifest <sha256>] [--against [--scratch <dir>]]
npm -w apps/control-plane run billing-archive -- grants --role <name>
```

`export --out` must be an absolute path (a relative one exits 2). `verify` is offline: besides the files, sums and counts it rebuilds
`index.txt` and `index.html` from the archived tables and compares them byte for byte, and cross-checks the manifest's exclusion
records with `excluded_rows`. `--expect <data_checksum>` fails (exit 1) when the manifest carries another checksum: use it after the
D4 drop, when there is no live database left to compare with. `--expect-manifest <sha256>` fails (exit 1) when the sha256 of `manifest.json` itself is another one; `export` prints it as `manifest_sha256` (the data checksum covers every file but the manifest, so record both). `verify --against` also exports the live database in a fresh snapshot
and names every table and key that differs from the folder (rows deleted, added or changed, receipt files), and compares the
archive's `data_checksum`, per-table source, archived and excluded counts, exclusions, redactions, anomalies, null references and totals with the live export. The live
export goes to a hidden folder next to the archive, or into `--scratch <dir>` (created owner-only); it is always removed and never
written to the system temp folder. Exit codes: 0 ok, 1 verification failed, 2 usage or refusal. Printed output holds counts, ids of
anomalies and file paths, never customer data (workspace slugs are counted, not named).

**D4 drop migrations must not run before the output of `verify --against` is recorded.**
`test-data-report` is a separate command with its own notes (`test-data-report.ts`).

## What is archived

The registry (`registry.ts`) is the single list. Every run proves it against `pg_catalog` (not `information_schema`,
which hides what the role cannot access): a table or column that is not declared, a registry column that does not
exist or sits on another type, a schema version other than the registry's `SCHEMA_VERSION`, a table outside the archive with a foreign key into an
archived one (customers and tenants are anchors and exempt), or a column the role cannot read aborts the run.

The current registry targets schema **116**. Schema 110 adds the founding retry and execution ledgers below;
111 and 112 change staff identity and capability tables, which remain `not_billing`. Schema 113 replaces disposable demo
quote text with structured sales-request fields. Schema 116 adds the worker-only demo CRM readiness row. All demo tables,
including that worker state, and their registration/contact details remain `not_billing`.

| Tier | Tables |
| --- | --- |
| A, the financial record | invoices, invoice_lines, invoice_adjustments, invoice_due_extensions, payment_attempts, payment_events, payment_methods, payment_receipts, bank_transfer_claims, orders, customers, tenants, billing_settings |
| B, what it points at and the process around it | subscriptions, subscription_revisions, commercial_quotes, renewals, ai_topups, free_base_locks, customer_terms_revisions, pricing_policy_revisions, plan_revisions, bundle_revisions, commercial_plans, commercial_bundles, revision_references, catalog_releases, fulfillment_effects, commercial_branches, branch_quote_requests, ai_billing_settings, tenant_deletion_steps, tenant_deletion_requests, entitlement_releases, entitlement_state, entitlement_source_switches, billing_source_subscriptions, billing_source_activations, billing_source_pack_credits, billing_source_writebacks (kind delivery), billing_source_issues, commercial_outbox (kinds reconcile.refund and payment.intervention), audit_events, workspace_slugs, shared_onboardings, schema_migrations, invoice_number_seq (state: last_value, is_called) |

Tier B also includes `billing_source_founding_retries` (subscription, source revision, decision, request/completion dates and
source-owned retry deadline) and `billing_source_founding_executions` (subscription, source revision, onboarding request,
tenant, delivery/closure state and dates). Both use their unique `subscription_id` as the archive key, keeping physical
job identifiers out. Execution references resolve to the archived source subscription, onboarding and tenant.

Every other table is declared `not_billing` with a reason (operator accounts, platform API grants and call log, AI
router, shared hosting registry, telemetry, site leads, deduplication ledgers, the cursor of the billing-source pull, id sequences of those).

Rows are selected by table, never by a join from invoices, so orphans are kept (orders with no invoice, events with no
attempt, renewals with no invoice or order, methods with no source attempt, quotes whose customer is plain text).
Left out: draft invoices (`status = 'draft'`) with the rows that point at one (lines, adjustments, extensions,
attempts and their events, receipts, claims, renewals), draft plan and bundle revisions, outbox rows of other kinds, usage write-backs and
audit rows that name no customer, invoice or receipt and are not a billing action. Each is counted per table under
`excluded_rows` and listed in `manifest.exclusions`. Voided, credit_pending, unpaid, superseded, cancelled and removed
rows are archived. Receipts whose file was deleted with the customer are archived with `file: null` and listed as
`content_deleted`.

## Withheld columns (and why)

Each is listed with its reason in `manifest.json` (`tables.<t>.columns_excluded`) and `schema.json`.

| Table | Columns | Reason |
| --- | --- | --- |
| payment_attempts | callback_secret, redirect_url | the callback secret and the payer's checkout link. `provider_intent_ref` (the provider's payment-intent id, the only provider link of a form attempt) is archived: it pays nothing without the vendor's secret key and the intent's client secret, which are not stored |
| payment_methods | provider_token, token_fingerprint, exp_month, exp_year | sealed card token, its keyed digest, card expiry. The sealed token is never read or archived, not even whether one exists; `status` (including `removed`) and `removed_at` are kept |
| payment_receipts | content | written to `receipts/<id>.<ext>`, checked against `sha256` and `size_bytes` while exporting |
| customers | admin_name, admin_login, enrollment_request_id, creation_request_id, creation_digest | personal contact data and operational bookkeeping |
| tenants | everything except id, name, commercial_mode, hosting_model, status, created_at | infrastructure state |
| shared_onboardings | everything except request_id, control_tenant_id, tenant_slug, stage, created_at | personal and infrastructure |
| tenant_deletion_requests | everything except id, customer_id, state, requested_at, confirmed_at, due_at, deleted_at, withdrawn_at, plan_digest | code hash, who and from where, the frozen plan |
| tenant_deletion_steps | evidence | free-form evidence may name recipients or hosts |
| fulfillment_effects | job_id, operation_id, receipt | host identifiers and the host's receipt; `observed_digest` stays |
| commercial_branches | odoo_company_id, operation_id | infrastructure |
| entitlement_state | status_pushed, suspension_reason_pushed, status_failures, status_next_at, status_pending_since | retry bookkeeping |
| billing_source_subscriptions.snapshot | customer_portal_url, admin, company_profile address, phone, email and logo_url | the link carries the customer's portal token; the rest is personal or contact data. The company's names, tax number and commercial registration (who was billed) are kept |
| billing_source_subscriptions | evaluated_at, delivery_attempts, delivery_attempts_key | worker bookkeeping, rewritten on every pass |
| billing_source_founding_retries | job_id, request_id, queued_fence, issuer, actor_uid, operator, reason, error | physical job and operator-intent identifiers, actor identity and free-form operational detail |
| billing_source_founding_executions | job_id, attempt_id, fence, payload_digest, founding_digest, database_name, filestore, host, execution_id, generation, closure_receipt_id | physical execution identity, grants and infrastructure; digests of operational or personal founding data |
| billing_source_writebacks | body.workspace_url, attempts, next_attempt_at, last_error | infrastructure and retry bookkeeping |
| commercial_outbox.payload | error, token | free text of failures and sealed card tokens; `had_error` is kept |
| audit_events.metadata | every key outside the allow-list (`AUDIT_METADATA_KEYS`) | operator-only detail; dropped and counted in `manifest.redactions`. `billing.settings_updated` and `ai_billing.settings_updated` keep `before` and `after` whole |

The four `subscription.billing_source_founding_retry_{requested,stopped,approved,refused}` actions and
`billing_source.founding_confirmation_reconciled` are archived explicitly. For these exact actions only, `subject`
is replaced with NULL because it names the host job; the number removed is recorded as `audit_events.subject.host_job_id`
in `manifest.redactions`. Their actor/reason follow the existing audit policy. The metadata allow-list stays unchanged:
physical binding/grant objects, source revision, fence and operator detail are removed and counted. Only the narrow
`billing_source.founding_confirmation_` family is added to the unknown-action check, not all billing-source actions.

JSON columns carry a key allow-list tree in the registry. An unknown key aborts naming table, column and key path
(never the value); `client_address` and the personal keys of a closed deletion record are denied in every JSON column
unless the column's tree names the key itself (the invoice's seller block does, for its own email and phone; the detail of a billing-source issue does, for its fixed codes and error classes). Every
emitted string is scanned (case-insensitively where case carries no meaning) for `sk_live_`, `sk_test_`, `pk_live_`, `pk_test_`, `whsec_`,
`Bearer `, JWTs, PEM headers and the shape of a sealed box; keys are matched as own keys of the tree, so `constructor` or `toString`
in a JSON column is an unknown key, not a pass; a hit aborts naming table, column and key only. bytea never reaches a data file.

## Layout and determinism

```
manifest.json    source, snapshot, counts, control totals, anomalies, null_references, exclusions, redactions, files, data_checksum
SHA256SUMS       "<sha256>  <path>" per file (everything but manifest.json), sorted: `sha256sum -c SHA256SUMS`
schema.json      columns, types, keys, order, withheld columns with reasons, row exclusions
tables/<t>.ndjson  one line per row in primary key order, registry column order
receipts/<id>.<pdf|jpg|png>
index.txt, index.html   one row per invoice, then each invoice with lines and credit/debit notes (all HTML escaped, no script)
README.txt       how to read it
```

The export runs in `BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY` (the first statement) with UTC, ISO dates and no
statement timeout; timestamps are cast to UTC microseconds, bigint, numeric and JSON in SQL (JSON text is never
re-parsed), keys are sorted with `COLLATE "C"` on text keys. Run-specific data (time, host, label) is only in
`manifest.json`, so two exports of the same state have the same `data_checksum` (the checksum of `SHA256SUMS`).
The folder is written as `<out>.partial`, fsynced and renamed; an existing folder is refused.
Folders are created `0700` and files `0600` (owner only), because the archive holds receipts and bank references.

## The proof (what verify checks)

1. Every file listed in `SHA256SUMS` exists and matches; no file is unlisted; `manifest.files` and `data_checksum` agree.
2. Per table: line count is `archived_rows`, `source_rows` is `archived_rows` plus the excluded rows, the lines carry the registry's columns, `columns_excluded` is the registry's withheld list, and `source.schema_version` is the registry's. `manifest.totals` (tables, rows, receipts, receipt bytes) is recounted from the line counts and the receipt files.
3. Control totals recomputed from the NDJSON on BigInt: invoices per (currency, exponent, status) for subtotal, tax and total; per invoice the non-tax lines add to subtotal, the tax lines to tax and total is their sum; adjustments per (kind, cause, status, currency); attempts per (provider, mode, kind, status, currency); events per (status, outcome, currency); AI top-ups refunded or not; pack credits of the billing source per (kind, state). The export computes the same figures in SQL inside the snapshot and aborts when they differ from the files.
4. Reference closure: every non-NULL reference resolves inside the archive, to an excluded draft row (`excluded_reference`), or is an anomaly (`unresolved_reference`). `entitlement_releases.revision_id` is followed for the source `billing` only: the other sources give each release an id of its own. NULL values of nullable references are data, not anomalies: they are counted per `table.column` in `manifest.null_references`. `manifest.anomalies` holds real problems only and must equal what the data files give: the two reference kinds, and `invoice_lines_do_not_add_up` equal to `control_totals.invoice_line_mismatches`; any other kind fails. `(provider, provider_ref)` is not unique (rejected transfers) and is not asserted.
5. Receipt files: sha256 and size recomputed from the bytes against the row; every file in `receipts/` is named by a row.
6. Invoice numbers: the suffix is one global sequence across every `NSQ-YYYY-` prefix. Per year: count, lowest and highest suffix. Globally: every suffix from 1 to the larger of the highest suffix and the sequence's last issued value that no archived invoice carries, as ranges (at most 200 ranges, with the full count). `invoice_number_seq.last_value` is read inside the snapshot but sequences are non-transactional, so it is not snapshot-consistent: it can be ahead of the invoices (a number taken by a transaction that rolled back or was not yet visible) and it can differ again at `--against`.
7. Index pages: `index.txt` and `index.html` equal the pages rebuilt from the archived tables, byte for byte; the manifest's exclusion records equal `excluded_rows` and the number of listed ids.
8. `--against`: a fresh snapshot of the live database, compared table by table and key by key, then the manifest's own claims against the live manifest. `--expect <data_checksum>` is the check that remains after the drop.

## The reader role

`billing-archive grants --role <name>` prints, to stdout and nothing else, the `GRANT` statements of the role (name matching
`[a-z_][a-z0-9_]*`): `USAGE` on the schema, column-level `SELECT` on the real database columns of each archived table, `SELECT (content)`
on `payment_receipts`, `SELECT (restored_at)` on `control_plane_state` and `SELECT` on `invoice_number_seq`. Derived output columns
(`seller_resolved`, `seller_source`, `file`) and every withheld column (the card token included) get no grant. The
list comes from the registry, and the tests build their role from exactly this output. `CREATE ROLE` and `GRANT CONNECT` are not
printed: they are in the runbook. `has_column_privilege` is checked before the first row is read, so a missing grant stops the run naming `table.column`.

Generate the role SQL with `billing-archive grants --role <name>` from the active registry before exporting schema 114;
it includes the selected founding-ledger columns that older roles lack. Demo tables remain excluded and receive no grants.
Use only this generated column list, never a table-wide grant.

The role can read four JSON columns whole, because the strip happens in the export's SQL and not in a grant: `commercial_outbox.payload`,
`audit_events.metadata`, `billing_source_writebacks.body` and `billing_source_subscriptions.snapshot`, which holds the customers' portal links with their tokens. The outbox payload of a `payment_token.delete` row (a kind the tool never selects) may carry a sealed token box; the key
to open it is never given to the role. `grants` refuses to print when any other withheld JSON path sits under a column it would grant. Drop the role
right after the archive is verified.
