# Control plane commercial files: keep or delete

Status: spec for demolition part D4 of [the plan](../plans/2026-12-21-liwan-runs-on-itself.md), produced by part C1, dated 2026-12-21. It decides, for every file in `apps/control-plane/src/commercial/`, whether the file stays after the billing engine is removed, goes, or is split. D4 deletes what this table marks delete and cuts the marked functions from split files. Nothing here changes code by itself.

Totals: 106 files, 23 keep, 67 delete, 16 split.

## Rules

- Tests follow their file. Each `apps/control-plane/src/__tests__/commercial-*.test.ts` file is deleted with the source files it covers, or trimmed to the kept functions of a split file. A test of a kept file stays and passes through the seam.
- Migrations that drop the tables of deleted files (orders, invoices, payments, plans, bundles, quotes, trials, payment tokens and their sealed columns) belong to D4, as forward migrations only.
- Part C1 owns the seam files `src/entitlements/**` (`src/entitlements/delivery.ts` replaced the deleted `delivery-target.ts`), `lifecycle.ts`, `suspension.ts` and `tenant-deletion*.ts`. C1 did not remove every import of a billing file from a kept file. The remaining ones are listed under "Imports D4 must cut first"; D4 cuts them in the same change that deletes the file.
- `billing-release-sink.ts` and `billing-deletion-holds.ts` are the only billing implementations behind the seam. D4 deletes both files and the two lines in `src/entitlements/providers.ts` that import them (`releaseSink`'s `billing` case and `releaseSinks`, and `deletionHoldProvider`), and the seam's `ReleaseSource` loses its `billing` value.
- `src/migrations/schema_097.sql` carries the billing writers of the seam. D4 drops them in a forward migration together with the billing tables: the triggers `billing_record_release` (on `fulfillment_effects`), `billing_apply_release` and `billing_authorize_release` (on `orders`) and `billing_write_status` and `billing_follow_applied_revision` (on `subscriptions`), their functions of the same names, and the predicate functions `billing_release_authorized`, `billing_tenant_status` and `billing_suspension_reason`. The `entitlement_*` tables, guards and `track_status_delivery` stay.
- Customer deletion routes `/deletion` and `/deletion/request|confirm|withdraw` survive D2 and D4. Admin and vendor auth goes with D3, leads and the public site with D1.
- X1 takes `fulfillment.ts` and `usage-collector.ts` as far as D4 keeps them.
- Owner after D4: C1, C2, C3, C6 and X1 are plan parts, D3 and D4 are demolition parts, and `engine` is shared infrastructure (mail, outbox, workspace origin, public lookup) with no plan part.

| File | Decision | Reason | Owner after D4 |
| --- | --- | --- | --- |
| `admin-login.ts` | keep | Customer admin login change with notices to old and new address; not billing, but the vendor route goes with D3 and C3 exposes the action | C3 |
| `ai-billing-settings.ts` | delete | Vendor settings for AI price and top-up catalog; C2 reads AI pricing from operator config | D4 |
| `ai-ledger.ts` | split | C1 repointed `pushAiEntitlement` to `entitlements/delivery.ts`. Keep `grantedUnits`, `liveAiFeatures`, `deliveredEntitlement`, `observeTenantNext`, `pushAiEntitlement`, `pushAiIfStale`, `sweepAi`, `aiValuesCurrent`. Still billing after C1: `recordPaidTopup`, `markTopupRefunded`, `assertTopupUnused`, `TopupRecord` (read orders and quotes; D4 deletes them with `payments.ts`, `settlements.ts`, `transfer-review.ts` and `ai-topup.ts`). `aiBillingSettings` stays a function in the file because `liveAiFeatures` calls it; it and `grantedUnits` still read `ai_billing_settings` and `ai_topups`, so C2 repoints them to operator config and its own credit ledger before D4 drops those tables | C2 |
| `ai-topup.ts` | delete | AI top-up purchase and refund over invoices; a paid pack is credited by C2 | D4 |
| `analytics-model.ts` | delete | Revenue and renewal analytics model over orders and invoices | D4 |
| `analytics.ts` | delete | Vendor revenue analytics route logic; billing figures live in Liwan Finance | D4 |
| `attention.ts` | split | C1 moved the undelivered tenant status item onto `entitlement_state`. Keep the infrastructure items (stalled activation, quarantined jobs, service health, undelivered status) as the feed for the platform center. Delete the renewal, free-base, refund, transfer and card-token items and the imports they need: `refund-credit.ts`, `free-base.ts`, `payment-token-deletion.ts`, `invoice-due.ts`, `payment-token.ts` | C3 |
| `authorization.ts` | keep | Customer principal parsing and capability checks used by the surviving customer routes; the capability list shrinks to the surviving routes | C1 |
| `auto-renew.ts` | delete | Auto-renew switch. `billing-deletion-holds.ts` (deleted with it) is the only deletion caller now. `fulfillment.ts`, `customer-http.ts` and `routes-b.ts` still import it; D4 cuts those calls | D4 |
| `bank-transfer.ts` | delete | Bank transfer claims against invoices | D4 |
| `billing-deletion-holds.ts` | delete | Billing's deletion holds and renewal stop, the implementation behind the `DeletionHoldProvider` seam. D4 deletes it with the provider line in `src/entitlements/providers.ts`. It imports `cancellation-rules.ts`, `cancellation.ts` and `auto-renew.ts`, which go in the same change | D4 |
| `billing-notices.ts` | delete | Renewal, dunning and receipt mails. `scheduler.ts` and `tenant-deletion-notices.ts` still import it (`countText`, `daysText`): C1 did not move them, so D4 moves both helpers into `tenant-deletion-notices.ts` first | D4 |
| `billing-release-sink.ts` | delete | Billing's `ReleaseSink`: order bookkeeping and trial predecessor recovery behind the release seam. D4 deletes it with the provider line in `src/entitlements/providers.ts`. It imports `fulfillment.ts` (`applyReceipt`, `failFulfillmentOn`) and `catalog-entitlements.ts`, so the order paths of `fulfillment.ts` go in the same change | D4 |
| `billing-settings.ts` | delete | Seller identity, bank account and VAT settings for invoices | D4 |
| `branches.ts` | split | Keep `activateBranches` and `archiveBranches` (delivery binds Odoo companies to branches); delete branch quoting and reservation (`requestedExtraBranches`, `reserveBranchesForOrder`, `restoreBranchesForOrder`, `listBranches`, `extraBranchCount`) | C1 |
| `bundles.ts` | delete | Bundle revisions of the sales catalog; no fixed bundles any more | D4 |
| `cancellation-notices.ts` | delete | Cancellation mails; a subscription now ends one way, read-only, by the seam | D4 |
| `cancellation-rules.ts` | delete | Order and invoice rules for cancelling. `tenant-deletion.ts` no longer imports it (the call is in `billing-deletion-holds.ts`). `subscriptions.ts` still imports `cancellationBlockersSql` and `cancelRefusalFromFacts`; D4 cuts those with the subscription view | D4 |
| `cancellation.ts` | delete | Customer cancellation request over orders and renewals | D4 |
| `catalog-entitlements.ts` | delete | Compiles entitlements from release, plan and bundle revisions; the seam stores the entitlement directly | D4 |
| `catalog-gate.ts` | delete | Blocks catalog releases that break current subscriptions; no catalog after D4 | D4 |
| `catalog-releases.ts` | delete | Catalog release records; C2 maps product codes from operator config instead | D4 |
| `clients.ts` | delete | Vendor client list joined to orders; the platform center lists workspaces from C3 | D4 |
| `customer-http.ts` | split | Keep the signed-request front, `GET /subscription` (reshaped over the seam), `GET /usage`, and the `/deletion` routes (`/deletion/request|confirm|withdraw`); delete catalog, trial, quote, preview, order, invoice, branch, payment, auto-renew and receipt routes | C1 |
| `customer-terms.ts` | delete | Per-customer price terms; prices are now agreed in Liwan | D4 |
| `customers.ts` | delete | Vendor customer list over subscriptions and orders (the `customers` table stays; C3 lists it) | D4 |
| `date-only.ts` | delete | Nine-line date helper whose importers are all billing files; the seam keeps its own date handling | D4 |
| `default-bundles.ts` | delete | Seeds the default bundles | D4 |
| `expiry-push.ts` | delete | Billing's trial-deadline writer. C1 moved its writes to the seam (`bumpCoverageRevision`, `enqueueDelivery`) but it still holds the trial and invoice-hold logic (`trialHeld`, `trialAuthority`), the orders gate (`newestOrderOfApplied`) and the `subscriptions` join. Its callers `suspension.ts` (`resumeSubscription`), `trial.ts` and `trial-checkout.ts` are billing. D4 deletes it; C2 adds the seam coverage writer | D4 |
| `form-payment-search.ts` | delete | Searches the gateway for unreported form payments | D4 |
| `form-payments.ts` | delete | Hosted form payment attempts and their settlement | D4 |
| `free-base-lock.ts` | delete | Drops an unpaid subscription to the free base; there is no free base any more | D4 |
| `free-base.ts` | delete | Free-base rules and the trial outcome; listed in X1 as the source of the `post_trial_*` fields | D4 |
| `fulfillment-codes.ts` | keep | Refusal codes that stop delivery retries; shared by the delivery outbox | X1 |
| `fulfillment.ts` | split | After C1 this is billing's order delivery: `applyReceipt` and `failFulfillmentOn` are called only by `billing-release-sink.ts`, and `processFulfillmentOutbox` only by the scheduler's `fulfillment` job. C1 changed only `bumpCoverageRevision` and the `recoverableTrialPredecessors` import. Keep the receipt and authority types (`shared/subscription-reconfigure.ts` imports `SubscriptionReceipt`). Everything else is order or trial bound and goes with the sink unless X1 rebuilds `processFulfillmentOutbox` over the seam: `trialAuthority`, `startTrialAtDelivery`, `commercialValidUntil`, `commercialExpiryDate` (used by `suspension.ts`), the order and payment transitions, `enrollNewOrder`. D4 also cuts its imports of `auto-renew.ts`, `paid-fulfillment-recovery.ts`, `billing-release-sink.ts`, `catalog-entitlements.ts`, `free-base.ts`, `orders.ts`, `renewals.ts`, `process-log.ts`, `invoice-due.ts` | X1 |
| `http.ts` | split | Keep `CommercialInput`, `parseBody`, `need` and the registration of the surviving routes (customer front, invitations, workspace lookup, usage and deletion); delete the catalog, plan, bundle, policy, quote and release routes | C1 |
| `invitation-effect-client.ts` | keep | Sets a first password through the internal effect server; used for the founder invitation | C6 |
| `invitation-http.ts` | keep | Public accept route and the vendor resend route (the resend goes with D3 and returns through C3) | C6 |
| `invitation-odoo.ts` | keep | Password adapter that talks to the tenant Odoo | C6 |
| `invitation-tokens.ts` | keep | Invitation token creation, hashing and expiry | C6 |
| `invitations.ts` | keep | Founder invitation outbox, issue and send; C6 creates the founding admin through it | C6 |
| `invoice-due.ts` | delete | SQL fragments for due and held invoices. `attention.ts`, `expiry-push.ts`, `fulfillment.ts` and `suspension.ts` still import it; D4 cuts those uses | D4 |
| `invoice-void-rules.ts` | delete | Rules for voiding an invoice | D4 |
| `invoices.ts` | delete | Invoice views, export and vendor adjustments; invoices live in Liwan Finance | D4 |
| `lifecycle.ts` | split | Keep `CommercialHttpError`, `CommercialActor`, `audit`, `digestOf`, `iso`, `isoRow`, `toIssue`, `run`; delete the plan and bundle revision helpers (`lockRevision`, `requireStatus`, `customerCountSql`, `referenceCount`, `lockRevisionParent`, `nextVersion`, `pageParams`, `statusSql`) | C1 |
| `mail-adapter.ts` | keep | SMTP and capture mail adapter used by invitations, deletion and alerts | engine |
| `mail-layout.ts` | keep | Bilingual mail layout used by every surviving notice | engine |
| `moyasar-adapter.ts` | delete | Moyasar gateway client; the control plane no longer moves money | D4 |
| `notice-timings.ts` | split | Keep `TENANT_DELETION_REMINDER_DAYS` (moves into `tenant-deletion-notices.ts`); delete the trial, renewal, suspension, cancellation and saved-card timings | D4 |
| `orders.ts` | delete | Orders, `acceptQuote` and first-order checks; delivery reads the seam, not orders | D4 |
| `outbox.ts` | keep | Generic outbox used by mail, deletion and delivery notices | engine |
| `over-limit-notices.ts` | delete | Mail for the drop to the free base | D4 |
| `paid-fulfillment-recovery.ts` | delete | Retry and credit-note recovery for a paid order whose setup broke; the 72 hour rule is owned by Liwan | D4 |
| `payment-adapter.ts` | delete | Gateway interface. Still imported by `tenant-deletion-run.ts` (the `paymentAdapter` option), `scheduler.ts`, `customer-http.ts`, `return-origin.ts` (`originAllowed`), `../http.ts` and `../shared-worker-main.ts` (`paymentAdapterFromEnv`); D4 removes the parameter and the imports | D4 |
| `payment-decline.ts` | delete | Classifies card declines | D4 |
| `payment-description.ts` | delete | Builds and parses gateway attempt descriptions | D4 |
| `payment-method-removal.ts` | delete | Removes a stored card. `tenant-deletion-run.ts` still calls it in the `delete_cards` step, and `customer-http.ts` and `routes-b.ts` import it; D4 cuts those | D4 |
| `payment-methods.ts` | delete | Saved card views | D4 |
| `payment-simulator.ts` | delete | Gateway simulator for local runs | D4 |
| `payment-token-deletion.ts` | delete | Deletes stored card tokens at the gateway. `tenant-deletion-run.ts` (`enqueueTokenDeletion`) and `attention.ts` still import it; D4 cuts those | D4 |
| `payment-token.ts` | delete | Sealed card token handling. `tenant-deletion-run.ts` and `attention.ts` still import it; `../db.ts`, `../reseal.ts` and `../sealed-columns.ts` drop their entries in the same change | D4 |
| `payment-webhook-verification.ts` | delete | Records gateway webhook signature checks | D4 |
| `payments.ts` | delete | Payment attempts, confirmed events and settlement | D4 |
| `plans.ts` | delete | Plan revisions; no fixed plans any more | D4 |
| `policies.ts` | delete | VAT and invoicing policy checks for sales | D4 |
| `process-log.ts` | delete | Customer order step log. `fulfillment.ts` and `suspension.ts` still import `recordSubscriptionState`; D4 cuts those calls | D4 |
| `quote-sources.ts` | delete | Loads the inputs a quote is priced from | D4 |
| `quotes.ts` | delete | Quote building and pricing | D4 |
| `receipts.ts` | delete | Bank transfer receipt upload | D4 |
| `refund-credit.ts` | delete | Credit-note cause and credited-amount SQL | D4 |
| `renewal-void.ts` | delete | Voids a renewal invoice | D4 |
| `renewals.ts` | delete | Renewal invoices, dunning and resume after payment | D4 |
| `return-origin.ts` | split | Keep the tenant host and workspace origin resolution (`workspaceOrigin`, `isTenantHost`, the resolvers) that invitation and deletion mails use; delete the payment return URL handling and its `LIWAN_PAYMENT_RETURN_ORIGINS` and prospect settings | engine |
| `routes-b.ts` | split | Vendor route table. Delete every billing route (customer terms, quotes, orders, invoices, analytics, billing settings, renewals, receipts, refunds, payment events, trials); suspend, resume, deletion-requests and deletion withdrawal stay only until C3 and C4 replace them, then D3 deletes the file | D3 |
| `saved-card-charges.ts` | delete | Charges saved cards at renewal | D4 |
| `saved-card-failure.ts` | delete | Failure handling for saved card charges | D4 |
| `scheduler.ts` | split | Keep the jobs `tenant-status`, `fulfillment`, `invitation.issue`, `invitation.send`, `tenant-deletion-due`, `tenant-deletion-notices`, `tenant-deletion-run`, `workspace-lookup`, `contact-notices`, `vendor-alerts`, usage collection and `recover-interrupted`; delete `paid-fulfillment-recovery`, `trial-*`, `free-base-lock`, `renewals`, `saved-card-charges`, `dunning`, `refunds`, `payment-tokens`, `reconcile-payments`, billing, cancellation and over-limit notices | C1 |
| `settlements.ts` | delete | Refund outbox and provider refund settlement | D4 |
| `signed-tenant.test.ts` | keep | Test of `signed-tenant.ts`; follows its file | engine |
| `signed-tenant.ts` | keep | Signed tenant id format check used by invitation and customer routes | engine |
| `stuck-refund.ts` | delete | Detects and releases stuck refunds | D4 |
| `subscriptions.ts` | split | Keep `getSubscription` and `subscriptionView` reshaped over the seam (status, covered-until, entitlement); delete `latestUnresolvedOrderSql`, `cancelledFirstOrderSql` and the order and payment-method joins | C1 |
| `suspension.ts` | split | C1 rewrote `syncTenantStatus` over `entitlement_state` (it keeps `TenantStatusRunner`). `suspendSubscription` and `resumeSubscription` are untouched billing code (subscription states, invoices, plan grace, trial expiry) called only by `routes-b.ts`; D4 deletes them with C3 and C4 replacing the vendor actions over the seam. D4 also cuts the imports of `process-log.ts`, `invoice-due.ts`, `fulfillment.ts` and `expiry-push.ts` | C1 |
| `telegram-adapter.ts` | keep | Telegram sender used by the vendor alerts | engine |
| `tenant-deletion-effects.ts` | keep | Effect contract for the deletion run | C1 |
| `tenant-deletion-notices.ts` | keep | Deletion reminders and last call. It still imports `countText` and `daysText` from `billing-notices.ts` and `TENANT_DELETION_REMINDER_DAYS` from `notice-timings.ts`; D4 moves them in first | C1 |
| `tenant-deletion-plan.ts` | keep | Deletion plan and prechecks. C1 moved the billing checks and the card list behind `deletionHoldProvider()`; this file now names no billing table. `DeletionPlan.cardIds` stays while the card step exists. Acceptance note: "the deletion plan no longer needs billing tables to run" holds for this file (plan and prechecks) only; the run still reads and writes billing tables, see `tenant-deletion-run.ts` | C1 |
| `tenant-deletion-read.ts` | keep | Deletion state reads and retiring guards. `assertOrderNotRetiring`, `assertSubscriptionNotRetiring` and `assertOwnerNotRetiring` are used only by `routes-b.ts`; D3 and D4 cut them with it | C1 |
| `tenant-deletion-run.ts` | keep | Runs the deletion steps. C1 moved only the immediate-alert check to the hold provider. The run still uses billing tables beyond `delete_cards`. The `delete_cards` step: `removePaymentMethod`, `enqueueTokenDeletion`, `openPaymentToken`, `lockPaymentTokenWrites`, the `paymentAdapter` option and SQL on `payment_methods` and `payment_attempts` (card ids, the `delete_cards` stuck item, the restore plan lines). Other steps: `:114` locks `subscriptions`; step S12 updates `subscriptions` (`:655`); step S14 (`anonymiseContacts`) updates `payment_receipts` (`:707`); `ownedIds` (`:666-669`) unions ids from `subscriptions`, `orders`, `payment_attempts`, `invoices`, `invoice_adjustments` and `payment_methods` (`:669`). D4 cannot drop these tables until the run's cleanup steps read their ids through a billing-owned cleanup provider or are re-based; this is a follow-up part that must be cut first (owner: D4 prerequisite), beside the card step and its five imports | C1 |
| `tenant-deletion.ts` | keep | Customer deletion request, code and confirm, withdraw. C1 moved the renewal stop behind `deletionHoldProvider().onConfirmed` (`:114`); the card freeze is `deletionHoldProvider().freeze()`, called from `tenant-deletion-plan.ts:68`. The file names no billing module now | C1 |
| `transfer-review-read.ts` | delete | Reads bank transfer reviews | D4 |
| `transfer-review.ts` | delete | Finance review of bank transfers | D4 |
| `trial-checkout.ts` | delete | First-period checkout of a trial conversion | D4 |
| `trial-expiry.ts` | delete | Ends trials at their deadline; the founding period ends with its first invoice in Liwan | D4 |
| `trial-ledger.ts` | delete | Paid trial lines | D4 |
| `trial-notices.ts` | delete | Trial ending mails | D4 |
| `trial-policy-order.ts` | delete | Queues the trial policy revision; `usage-collector.ts` stops calling it (X1) | D4 |
| `trial-preview.ts` | delete | Trial end preview | D4 |
| `trial-reopen.ts` | delete | Reopens a trial from a settled order | D4 |
| `trial.ts` | delete | Start, convert, extend and end a trial | D4 |
| `usage-collector.ts` | keep | Observes tenant usage on a budget and records it. C1 moved its tenant status read to `entitlement_state`. It still imports `trial-policy-order.ts` and runs the trial bootstrap and `post_trial_supported` logic; X1 removes them, C2 supplies the AI sweep inputs | X1 |
| `usage.ts` | split | Keep `usageOf`, `getUsage`, `recordUsage` and the retention constants (customer usage panel); delete `assertDowngradeFitsUsage` (used only by quotes and the catalog gate) | X1 |
| `vendor-alerts.ts` | split | Keep the alert outbox, burst limit, mail and Telegram delivery for infrastructure alerts; delete the payment-webhook and form-rejection alerts | C3 |
| `workspace-delay-notice.ts` | split | Keep the late-workspace notice and its window; rewrite the query from `orders` to the provisioning job | C6 |
| `workspace-lookup-http.ts` | keep | Public find-my-workspace route | engine |
| `workspace-lookup.ts` | keep | Find-my-workspace lookup and mail; not billing | engine |

## Imports D4 must cut first

Imports of a file marked delete from a file that stays (read from the code after C1). D4 removes each in the same change that deletes the file it names.

- `attention.ts`: `refund-credit`, `free-base`, `payment-token-deletion`, `invoice-due`, `payment-token`.
- `branches.ts`: `free-base` (`unresolvedFreeBaseLock`).
- `shared/subscription-reconcile.ts` (kept): imports `listBranches` from `branches.ts` (`:7`, used at `:84`), a function this table marks delete; D4 moves it to the kept part of the file or re-bases the reconcile before it cuts `listBranches`.
- `shared/commercial-enrollment-authority.ts` (kept): `commercialEnrollmentAuthoritySql` joins `orders` (`:17`) and `commercialProvisionAuthoritySql()` is embedded in `NEXT_SHARED_JOB_SQL` in `shared/job-dispatcher.ts:28` and used in `shared/job-worker.ts:30`, so the dispatcher and the worker still read billing tables to authorize a provision. Must be cut first; owner C6: provisioning authority moves onto the seam when C6/C2 give provisioning a source. Not changed by C1.
- `customer-http.ts`: `quotes`, `trial`, `orders`, `invoices`, `plans`, `bundles`, `catalog-releases`, `bank-transfer`, `trial-preview`, `free-base-lock`, `cancellation`, `payment-methods`, `payment-method-removal`, `auto-renew`, `form-payments`, `payments`, `ai-billing-settings`, `payment-adapter`.
- `fulfillment.ts`: `auto-renew`, `paid-fulfillment-recovery`, `billing-release-sink`, `catalog-entitlements`, `free-base`, `orders`, `renewals`, `process-log`, `invoice-due`.
- `http.ts`: `catalog-releases`, `catalog-entitlements`, `bundles`, `default-bundles`, `policies`, `quotes`, `plans`.
- `return-origin.ts`: `payments` (`assertReturnOrigin`), `payment-adapter` (`originAllowed`).
- `routes-b.ts`: every billing route module; the file goes with D3.
- `scheduler.ts`: `payments`, `renewals`, `saved-card-charges`, `trial-expiry`, `free-base-lock`, `trial-notices`, `over-limit-notices`, `billing-notices`, `cancellation-notices`, `settlements`, `payment-token-deletion`, `paid-fulfillment-recovery`, `payment-adapter`.
- `subscriptions.ts`: `trial-reopen`, `date-only`, `orders`, `cancellation-rules`, `payment-methods`, `free-base`.
- `suspension.ts`: `process-log`, `invoice-due`, plus the kept-file imports `fulfillment` and `expiry-push`.
- `tenant-deletion-notices.ts`: `billing-notices` (`countText`, `daysText`).
- `tenant-deletion-run.ts`: `payment-adapter`, `payment-method-removal`, `payment-token-deletion`, `payment-token`, and its direct SQL on the billing tables `subscriptions`, `orders`, `payment_attempts`, `invoices`, `invoice_adjustments`, `payment_methods` and `payment_receipts` (`:114`, `:655`, `:666-669`, `:707`). The tables cannot be dropped until the run's cleanup steps read their ids through a billing-owned cleanup provider or are re-based: must be cut first (follow-up part, owner D4 prerequisite).
- `usage-collector.ts`: `trial-policy-order`.
- `vendor-alerts.ts`: `payment-webhook-verification`, `form-payments`.
- The shared worker's direct SQL on `subscriptions` and `subscription_revisions`, which D4 must re-base on the seam (an applied revision and a target revision are billing's, not the seam's) before it drops those tables: `shared/subscription-reconfigure.ts:81`, `shared/commercial-recovery.ts:12-18`, `shared/subscription-reconcile.ts:23-25`, `shared/shared-backup.ts:31,49,63` and `shared/job-worker.ts:147-149`. Owner: D4 prerequisite, with the C6 note for `shared/commercial-enrollment-authority.ts` above.
- `shared/subscription-reconfigure.ts:151` calls `pushTrialEndIfStale` (`trial-checkout.ts:84-90`, which queries `orders`) on every completed reconfigure: a billing path the worker still takes. D4 cuts it (owner: D4 prerequisite) before it deletes `trial-checkout.ts` and `orders.ts`.
- `src/entitlements/providers.ts`: `billing-release-sink`, `billing-deletion-holds`.
- Outside `commercial/`: `src/admin.ts` (`catalog-gate`, `catalog-releases`, `catalog-entitlements`), `src/http.ts` (`receipts`, `payment-adapter`, `catalog-gate`), `src/shared-worker-main.ts` (`payment-adapter`), `src/db.ts`, `src/reseal.ts` and `src/sealed-columns.ts` (`payment-token`), `src/shared/subscription-reconfigure.ts` (`trial-checkout`, `pushTrialEndIfStale`).
