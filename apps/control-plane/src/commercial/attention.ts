import type { Pool } from 'pg'
// Renewal dates are calendar dates of the business, so "today" and the renewal instant are read in its zone, never the session's.
import { ATTENTION_LIMIT, attentionItemSchema, attentionSchema, BUSINESS_TIME_ZONE } from '@liwan/commercial-contracts'
import { creditedMinorSql } from './refund-credit.js'
import { tenantStatusSql } from './suspension.js'
import { tenantRetiringSql } from './tenant-deletion-read.js'
import { downComponents } from '../service-health.js'
import { onboardingStageQuarantineSql, sharedJobQuarantineSql } from '../shared/onboarding.js'
import { logText } from '../log-text.js'
import { TOKEN_DELETE_FAILURE_CODES, TOKEN_DELETE_UNMATCHED_ACTION, TOKEN_DELETE_UNMATCHED_REASON, tokenDeleteProviderSql } from './payment-token-deletion.js'
import { invoiceDueSql, invoiceHeldSql, invoiceOverdueSql } from './invoice-due.js'
import { TOKEN_DELETE_KIND } from './payment-token.js'
import { agreementsAboveUsage, agreementsEndSql, STALLED_HOURS } from './agreement-flow.js'
import { draftsAwaitingApproval } from './agreements.js'
import { waitsForRenewalSql } from './agreement-records.js'
import { keptOpeningSql, refundAtSql } from './opening-window.js'

export const RENEWAL_WINDOW_DAYS = 7
/** An agreement that ends is raised this many days before its end, and stays raised after it. */
export const AGREEMENT_END_NOTICE_DAYS = 30
/** Two normal trial-end scans without a state change. */
const TRIAL_END_OVERDUE_MINUTES = 10

const businessToday = `(now() AT TIME ZONE '${BUSINESS_TIME_ZONE}')::date`
const renewalInstant = `(renewal_at::timestamp AT TIME ZONE '${BUSINESS_TIME_ZONE}')`
// Due soon or already missed: a renewal date that passed without renewing stays here until it is dealt with.
// A renewal that costs nothing is never due; a subscription with nothing applied yet skips none.
const renewalSkipped = `COALESCE((SELECT (r.snapshot->>'recurring_minor')::bigint=0 FROM subscription_revisions r WHERE r.id=s.applied_revision_id),false)`
const renewalDue = `state IN ('active','trialing') AND renewal_at <= ${businessToday} + $2::int AND NOT renewal_skipped`

const iso = (column: string) => `to_char(${column} AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS"Z"')`

// The latest unresolved order mirrors the customers list: stalled means failed, or still queued/applying after STALLED_HOURS.
const subjectsSql = `WITH latest AS (
  SELECT c.id AS customer_id, c.name, c.tenant_id, c.commercial_setup_required, c.created_at AS customer_created_at,
    s.id AS subscription_id, s.state, s.renewal_at, s.billing_blocked_at, ${renewalSkipped} AS renewal_skipped, o.fulfillment_state, o.created_at AS order_created_at, o.opening, o.refund_at
  FROM customers c
  LEFT JOIN subscriptions s ON s.customer_id=c.id
  LEFT JOIN LATERAL (
    SELECT lo.fulfillment_state,lo.created_at,${keptOpeningSql('lo')} AS opening,${refundAtSql('lo')} AS refund_at FROM orders lo
    WHERE lo.subscription_id=s.id AND NOT lo.cancelled AND lo.fulfillment_state<>'applied'
    ORDER BY lo.created_at DESC,lo.id DESC LIMIT 1
  ) o ON true
), late AS (
  SELECT * FROM latest WHERE fulfillment_state IN ('failed','needs_intervention')
    OR (fulfillment_state IN ('queued','applying') AND order_created_at < now() - make_interval(hours => $1::int))
), stalled AS (
  SELECT * FROM late WHERE NOT opening
), delayed AS (
  -- A deal paid to open a workspace that its setup has not reached, failed or running past STALLED_HOURS: kept until its window closes, then refunded by itself
  -- when the one rule says so (refund_at), otherwise left to the team, which contacts the customer.
  SELECT * FROM late WHERE opening
), setup AS (
  SELECT * FROM latest WHERE commercial_setup_required OR subscription_id IS NULL
), rejected_refunds AS (
  -- A refund the worker closed as failed. It leaves the list once the invoice's credit covers it, by the same
  -- definition of "credited" the worker uses (any non-void note, any origin): the figure the provider gave when it is
  -- valid (at most the payment), otherwise any credit at all, or when a later event for the attempt was processed.
  -- A row with no attempt has no invoice to be covered on and stays; no operator action dismisses it.
  -- money_left tells the two apart: a provider refund event (a payment.intervention row) means the provider already returned the money,
  -- while a failed reconcile.refund row never got a refund asked of the provider (a row that did is never closed, see handOffAutomaticRefund).
  SELECT DISTINCT ON (r.aggregate_id) r.aggregate_id, r.processed_at, r.payload->>'error' AS reason, r.invoice_id, r.outbox_kind = 'payment.intervention' AS money_left,
    o.customer_id, COALESCE(c.name, r.aggregate_id) AS name, c.tenant_id
  FROM (
    SELECT ob.aggregate_id, ob.kind AS outbox_kind, ob.processed_at, ob.created_at, ob.payload, a.id AS attempt_id, a.invoice_id, n.status AS note_status,
      a.amount_minor AS paid_minor,
      CASE WHEN a.currency = ob.payload#>>'{refunded,currency}' AND ob.payload#>>'{refunded,minor}' ~ '^[0-9]{1,15}$'
        THEN (ob.payload#>>'{refunded,minor}')::bigint END AS refunded_minor,
      CASE WHEN a.id IS NOT NULL THEN ${creditedMinorSql('a.invoice_id')} END AS credited_minor
    FROM commercial_outbox ob
    LEFT JOIN payment_attempts a ON a.id::text = ob.payload->>'attempt_id'
    LEFT JOIN invoice_adjustments n ON n.id::text = ob.payload->>'adjustment_id'
    WHERE ob.kind IN ('payment.intervention','reconcile.refund') AND ob.status='failed' AND ob.payload ? 'error'
  ) r
  LEFT JOIN orders o ON o.id::text = r.aggregate_id
  LEFT JOIN customers c ON c.id = o.customer_id
  WHERE CASE WHEN r.payload ? 'adjustment_id' THEN r.note_status = 'pending' -- a refund the vendor requested: its own pending note is not the credit that clears it, only recording the refund does
    ELSE r.attempt_id IS NULL OR NOT (
    COALESCE(r.credited_minor >= CASE WHEN r.refunded_minor > 0 THEN LEAST(r.refunded_minor, r.paid_minor) ELSE 1 END, false)
    OR EXISTS (SELECT 1 FROM commercial_outbox later WHERE later.kind = 'payment.intervention' AND later.status = 'done'
      AND later.payload->>'attempt_id' = r.attempt_id::text AND later.created_at > r.created_at)) END
  ORDER BY r.aggregate_id, r.processed_at DESC
), unrecorded_refunds AS (
  -- The provider already returned (or may have returned) this money but the worker has not recorded it for more than a day.
  -- Refunding again would pay the customer twice, so the vendor looks at why the record is blocked.
  SELECT DISTINCT ON (c.id) c.id AS customer_id, c.name, c.tenant_id, a.invoice_id, ob.created_at, ob.payload->>'error' AS reason
  FROM commercial_outbox ob JOIN payment_attempts a ON a.id::text = ob.payload->>'attempt_id'
  JOIN invoices i ON i.id = a.invoice_id JOIN customers c ON c.id = i.customer_id
  WHERE ob.kind = 'reconcile.refund' AND ob.status = 'pending' AND ob.payload->>'provider_refund' IN ('attempted','returned')
    AND ob.created_at < now() - interval '24 hours'
  ORDER BY c.id, ob.created_at
), partial_refunds AS (
  -- The provider gave back a part of a payment whose order stays paid: finance checks why and records the credit note, which takes it off the list.
  SELECT c.id AS customer_id, c.name, c.tenant_id, i.id AS invoice_id, min(n.created_at) AS at
  FROM invoice_adjustments n JOIN invoices i ON i.id=n.invoice_id JOIN orders o ON o.id=i.order_id JOIN customers c ON c.id=i.customer_id
  WHERE n.kind='credit_note' AND n.cause='provider_refund' AND n.status='pending' AND o.payment_state='paid'
  GROUP BY c.id, i.id
), claimed_transfers AS (
  -- The customer says it transferred; the vendor still has to confirm it. It leaves the list when the invoice is paid, voided or cancelled.
  SELECT c.id AS customer_id, c.name, c.tenant_id, i.id AS invoice_id, k.claimed_at, k.value_date::text AS value_date
  FROM bank_transfer_claims k JOIN invoices i ON i.id=k.invoice_id JOIN customers c ON c.id=i.customer_id
  WHERE i.status='issued' AND k.receipt_id IS NULL
), transfer_reviews AS (
  -- A transfer sales recorded with its receipt: someone other than its recorder approves or rejects it, whether or not it already activated the account.
  SELECT c.id AS customer_id, c.name, c.tenant_id, t.invoice_id, t.at, t.value_date FROM (
    SELECT i.customer_id, a.invoice_id, a.created_at AS at, a.value_date::text AS value_date FROM payment_attempts a JOIN invoices i ON i.id=a.invoice_id WHERE a.review_state='pending'
    UNION ALL SELECT i.customer_id, k.invoice_id, k.recorded_at, k.recorded_value_date::text FROM bank_transfer_claims k JOIN invoices i ON i.id=k.invoice_id WHERE k.receipt_id IS NOT NULL
  ) t JOIN customers c ON c.id=t.customer_id
), blocked AS (
  SELECT * FROM latest WHERE billing_blocked_at IS NOT NULL AND state IN ('trialing','active','past_due','suspended')
), renewal_failures AS (
  -- A renewal that failed for this subscription alone (the others kept renewing): the machine reason of the last failure.
  SELECT c.id AS customer_id, c.name, c.tenant_id, s.renewal_failed_at, s.renewal_failure FROM subscriptions s JOIN customers c ON c.id=s.customer_id
  WHERE s.renewal_failure IS NOT NULL
), approvals AS (
  -- A draft that waits for the owner, since its terms were written.
  SELECT a.id, c.id AS customer_id, c.name, c.tenant_id, a.terms_at FROM agreements a JOIN customers c ON c.id=a.customer_id WHERE a.id=ANY($4::uuid[]) AND NOT ${agreementsEndSql('a.customer_id')}
), returned AS (
  -- A draft the owner sent back, until sales edits, discards or issues it or the owner approves it.
  SELECT a.id, c.id AS customer_id, c.name, c.tenant_id, a.returned_at AS at FROM agreements a JOIN customers c ON c.id=a.customer_id WHERE a.returned_at IS NOT NULL AND NOT ${agreementsEndSql('a.customer_id')}
), above_usage AS (
  -- A scheduled agreement the customer is above in the days before it starts. On the renewal day it starts, or is deferred.
  SELECT a.id, c.id AS customer_id, c.name, c.tenant_id, u.since AS at, u.detail FROM jsonb_to_recordset($6::jsonb) u(id uuid,detail text,since timestamptz)
  JOIN agreements a ON a.id=u.id JOIN customers c ON c.id=a.customer_id
), deferred AS (
  -- A scheduled agreement that did not start on its renewal day, because the customer uses more than it allows or the workspace refused it: the old one renewed, and
  -- this one waits until it starts or is withdrawn. The detail is the limit, or the workspace's refusal when no limit is known.
  SELECT a.id, c.id AS customer_id, c.name, c.tenant_id, d.created_at AS at,
    COALESCE((d.changes#>>'{limit_key,to}') || ' ' || (d.changes#>>'{limit_used,to}') || '/' || (d.changes#>>'{limit_agreed,to}'), d.metadata->>'refusal') AS detail
  FROM agreements a JOIN customers c ON c.id=a.customer_id JOIN LATERAL (SELECT e.created_at, e.changes, e.metadata FROM audit_events e
    WHERE e.customer_id=a.customer_id AND e.step='agreement.deferred' AND e.subject=a.id::text ORDER BY e.created_at DESC LIMIT 1) d ON true
  WHERE ${waitsForRenewalSql('a')} AND NOT ${agreementsEndSql('a.customer_id')}
), ending AS (
  -- An agreement near or past its end. Renewals go on at its amount, so sales agrees on the next one: until it is issued, or the subscription is set to end.
  SELECT a.id, c.id AS customer_id, c.name, c.tenant_id, r.snapshot->>'term_end' AS detail, ((r.snapshot->>'term_end')::timestamp AT TIME ZONE '${BUSINESS_TIME_ZONE}') AS at
  FROM subscriptions s JOIN customers c ON c.id=s.customer_id JOIN subscription_revisions r ON r.id=s.applied_revision_id JOIN agreements a ON a.id=r.agreement_id
  WHERE a.status='active' AND s.state<>'cancelled' AND s.cancel_requested_at IS NULL AND NOT ${tenantRetiringSql('s.customer_id')}
    AND (r.snapshot->>'term_end')::date <= ${businessToday} + ${AGREEMENT_END_NOTICE_DAYS}
    AND NOT EXISTS (SELECT 1 FROM agreements n WHERE n.customer_id=a.customer_id AND n.status='issued')
), charge_refusals AS (
  -- A saved-card charge the provider refused as a request (not a decline): it is retried only by the schedule, so the vendor must see it
  -- until the invoice is paid or its order is cancelled.
  SELECT DISTINCT ON (c.id) c.id AS customer_id, c.name, c.tenant_id, a.created_at AS at, 'card_charge_refused: ' || COALESCE(a.metadata->>'code', '') AS detail
  FROM audit_events a JOIN orders o ON o.id::text = a.subject JOIN customers c ON c.id = o.customer_id
  WHERE a.action = 'payment.saved_card_charge_refused' AND o.payment_state = 'awaiting_payment' AND NOT o.cancelled
  ORDER BY c.id, a.created_at DESC
), trial_overdue AS (
  -- A trial whose end date is older than one scheduler interval and whose end has not run: new orders are closed
  -- (trial_ending) until it does, and the workspace is still writable, so it must not wait unseen. One whose transfer finance reviews, or
  -- whose rejection gave a later date, runs on as it should.
  SELECT c.id AS customer_id, c.name, c.tenant_id, s.trial_ends_at FROM subscriptions s JOIN customers c ON c.id=s.customer_id
  WHERE s.state='trialing' AND s.applied_revision_id IS NOT NULL AND s.trial_ends_at < now() - make_interval(mins => ${TRIAL_END_OVERDUE_MINUTES})
    AND NOT EXISTS (SELECT 1 FROM invoices i WHERE i.subscription_id=s.id AND i.status='issued' AND i.kind='renewal' AND (${invoiceHeldSql('i.id')} OR ${invoiceDueSql('i')} > now()))
), status_undelivered AS (
  -- A tenant status Odoo has not confirmed, in either direction: a suspension that did not stop the workspace, or a resume that left it
  -- stopped while its subscription is active. It is reported once the pushes have failed five times or the wait passed two hours.
  SELECT c.id AS customer_id,c.name,c.tenant_id,s.tenant_status_pending_since,s.tenant_status_failures,${tenantStatusSql('s')} AS wanted
  FROM subscriptions s JOIN customers c ON c.id=s.customer_id
  WHERE s.tenant_status_pushed IS DISTINCT FROM ${tenantStatusSql('s')} AND (${tenantStatusSql('s')}='suspended' OR s.tenant_status_pushed='suspended')
    AND s.tenant_status_pending_since IS NOT NULL AND NOT ${tenantRetiringSql('s.customer_id')}
    AND (s.tenant_status_failures >= 5 OR s.tenant_status_pending_since <= now() - interval '2 hours')
), renewing AS (
  SELECT * FROM latest WHERE ${renewalDue}
), overdue AS (
  SELECT DISTINCT ON (i.customer_id) i.customer_id, i.id AS invoice_id, ${invoiceDueSql('i')} AS due_at, c.name, c.tenant_id
  FROM invoices i JOIN customers c ON c.id=i.customer_id
  WHERE ${invoiceOverdueSql('i', 'now()')}
  ORDER BY i.customer_id, due_at, i.id
), failed_ops AS (
  SELECT DISTINCT ON (op.tenant_id) op.id, op.tenant_id, op.type, op.updated_at, t.name, c.id AS customer_id
  FROM operations op JOIN tenants t ON t.id=op.tenant_id LEFT JOIN customers c ON c.tenant_id=op.tenant_id
  WHERE op.status IN ('failed','needs_intervention')
    AND NOT EXISTS (SELECT 1 FROM operations later WHERE later.tenant_id=op.tenant_id AND later.created_at>op.created_at AND later.status='succeeded')
  ORDER BY op.tenant_id, op.created_at DESC, op.id
), failed_jobs AS (
  -- A job on the shared runtime that is stuck (needs_intervention) or was abandoned (failed), until a later job of the workspace verifies.
  -- An AI balance push that failed is not listed: it blocks nothing and the periodic sweep re-sends it.
  SELECT DISTINCT ON (j.control_tenant_id) j.id, j.control_tenant_id AS tenant_id, j.payload->>'operation' AS type,
    COALESCE(e.created_at, j.created_at) AS at, t.name, c.id AS customer_id
  FROM shared_jobs j JOIN tenants t ON t.id=j.control_tenant_id LEFT JOIN customers c ON c.tenant_id=j.control_tenant_id
  LEFT JOIN LATERAL (SELECT created_at FROM shared_job_events WHERE job_id=j.id ORDER BY sequence DESC LIMIT 1) e ON true
  WHERE j.state IN ('failed','needs_intervention') AND COALESCE(j.payload->'authority'->>'ai_push','') <> 'true'
    AND NOT EXISTS (SELECT 1 FROM shared_jobs later WHERE later.control_tenant_id=j.control_tenant_id AND later.created_at>j.created_at AND later.state='verified')
  ORDER BY j.control_tenant_id, j.created_at DESC, j.id
), onboarding_quarantined AS (
  -- A quarantine the readiness recheck wrote on the onboarding row and its tenant, which the verified job's immutable receipt
  -- cannot carry: nothing retries it, so the vendor repairs the workspace by hand. The stored reason is all there is to go on.
  -- A quarantined shared job is already the shared_operation_failed item, so this kind is the onboarding's own quarantine only.
  SELECT c.id AS customer_id, t.id AS tenant_id, t.name, o.created_at, o.error_code AS reason
  FROM shared_onboardings o LEFT JOIN shared_jobs j ON j.id=o.job_id JOIN tenants t ON t.id=o.control_tenant_id
  LEFT JOIN customers c ON c.tenant_id=o.control_tenant_id
  WHERE ${onboardingStageQuarantineSql('o')} AND NOT ${sharedJobQuarantineSql('j')}
), invitation_failures AS (
  -- The latest invitation per tenant and admin login ended as failed (delivery gave up after its retries): nobody holds a
  -- usable link. A later pending or delivered re-issue is the latest row, so it clears the item.
  SELECT customer_id, tenant_id, name, created_at FROM (
    SELECT DISTINCT ON (i.tenant_id, i.admin_login) i.customer_id, i.tenant_id, c.name, i.created_at, i.delivery_status, i.consumed_at, i.revoked_at
    FROM admin_invitations i JOIN customers c ON c.id=i.customer_id
    ORDER BY i.tenant_id, i.admin_login, i.created_at DESC, i.id
  ) latest_invitation
  WHERE delivery_status='failed' AND consumed_at IS NULL AND revoked_at IS NULL
  UNION ALL
  -- The first invitation could not even be issued (its outbox row failed for good), so no invitation row exists for the
  -- tenant. Any invitation issued afterwards (a vendor re-issue) clears the item.
  -- One item per customer, dated by its latest failure, however many issue rows failed.
  SELECT * FROM (
    SELECT DISTINCT ON (c.id) c.id, c.tenant_id, c.name, ob.processed_at FROM commercial_outbox ob
    JOIN subscriptions s ON s.id::text=ob.payload->>'subscription_id' JOIN customers c ON c.id=s.customer_id
    WHERE ob.kind='invitation.issue' AND ob.status='failed' AND c.tenant_id IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM admin_invitations i WHERE i.tenant_id=c.tenant_id AND i.admin_login=c.admin_login)
    ORDER BY c.id, ob.processed_at DESC
  ) latest_issue_failure
), failed_notices AS (
  -- A billing or trial notice that gave up (no recipient, or every retry failed). A later notice of the same kind for the
  -- same subscription that went out clears it: the customer has been reached since.
  SELECT DISTINCT ON (c.id) c.id AS customer_id, c.name, c.tenant_id, ob.processed_at, ob.payload->>'error' AS reason
  FROM commercial_outbox ob JOIN subscriptions s ON s.id::text=ob.aggregate_id JOIN customers c ON c.id=s.customer_id
  WHERE ob.kind IN ('billing.notice','trial.notice') AND ob.status='failed'
    AND NOT EXISTS (SELECT 1 FROM commercial_outbox later WHERE later.kind=ob.kind AND later.aggregate_id=ob.aggregate_id
      AND later.status='done' AND later.created_at>ob.created_at)
  ORDER BY c.id, ob.processed_at DESC
), failed_alerts AS (
  -- An owner alert whose every channel gave up: the owner was never told about that fact, and the failed row is the only record of
  -- it. detail is the alert's event kind and the channel error that stopped it; the row reopens a day later (vendor-alerts.ts), so
  -- the item leaves this list once the next attempt delivers, and a fact that is delivered is never alerted twice.
  SELECT (ob.payload->>'customer_id')::uuid AS customer_id, c.tenant_id, COALESCE(c.name, 'payment provider') AS name,
    COALESCE(ob.processed_at, ob.created_at) AS at, ob.payload->>'event' || COALESCE(': ' || (ob.payload->>'error'), '') AS detail
  FROM commercial_outbox ob LEFT JOIN customers c ON c.id=(ob.payload->>'customer_id')::uuid
  WHERE ob.kind='vendor.alert' AND ob.status='failed'
), deletion_due AS (
  -- A customer's own deletion request whose withdrawal window has ended: it is in its final hold (the workspace still works and the vendor can still
  -- withdraw it if it is not legitimate); the runner carries the deletion out when the hold ends.
  SELECT c.id AS customer_id, c.name, c.tenant_id, r.due_at FROM tenant_deletion_requests r JOIN customers c ON c.id=r.customer_id WHERE r.state='due'
), deletion_stuck AS (
  -- A deletion that is deferred or failed in a step and needs the vendor; detail is step:code, never a secret. A request withdrawn after its access was stopped
  -- and not yet reinstated (a quarter of an hour on) is listed too: a customer who withdrew in time is never left offline silently.
  SELECT c.id AS customer_id, c.name, c.tenant_id, r.stuck_at AS at, r.stuck_code AS code FROM tenant_deletion_requests r JOIN customers c ON c.id=r.customer_id
  WHERE r.stuck_at IS NOT NULL AND r.state IN ('due','deleting','deleted')
  UNION ALL
  SELECT c.id, c.name, c.tenant_id, s.finished_at,
    'delete_cards:payment_token_operator_required method=' || (card.value->>'payment_method_id') || ' key=' || COALESCE(card.value->>'key_id','unreadable')
      || '. ' || (s.evidence->>'action')
  FROM tenant_deletion_steps s JOIN tenant_deletion_requests r ON r.id=s.request_id JOIN customers c ON c.id=r.customer_id
  CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN s.error_code='payment_token_operator_required' THEN s.evidence->'cards' ELSE '[]'::jsonb END) card
  JOIN payment_methods m ON m.customer_id=c.id AND m.id::text=card.value->>'payment_method_id'
  WHERE s.step='delete_cards' AND s.state='skipped' AND m.provider_token IS NOT NULL
  UNION ALL
  SELECT c.id, c.name, c.tenant_id, r.withdrawn_at, 'reinstate:' || COALESCE(rs.error_code, 'pending')
  FROM tenant_deletion_requests r JOIN customers c ON c.id=r.customer_id
  JOIN tenant_deletion_steps sa ON sa.request_id=r.id AND sa.step='stop_access' AND sa.evidence ? 'prior'
  LEFT JOIN tenant_deletion_steps rs ON rs.request_id=r.id AND rs.step='reinstate'
  WHERE r.state='withdrawn' AND r.committed_at IS NULL AND COALESCE(rs.state,'') <> 'done' AND r.withdrawn_at < now() - interval '15 minutes'
), form_attempt_review AS (
  -- A card form payment the vendor must look up: an attempt used with no payment reported, or a paid payment that held
  -- its attempt's callback secret but could not be settled. Keep the latest unresolved attempt for the customer.
  SELECT DISTINCT ON (e.customer_id) e.customer_id, e.at, e.detail FROM (
    SELECT a.created_at AS at, o.customer_id, 'attempt_needs_review' AS detail FROM audit_events a JOIN orders o ON o.id::text = a.subject
      WHERE a.action = 'payment.form_attempt_needs_review' AND o.payment_state = 'awaiting_payment' AND NOT o.cancelled
        AND NOT EXISTS (SELECT 1 FROM payment_attempts pa WHERE pa.id::text = a.metadata->>'attempt_id' AND pa.provider_ref IS NOT NULL)
    UNION ALL
    SELECT a.created_at, o.customer_id, a.metadata->>'reason' FROM audit_events a JOIN orders o ON o.id::text = a.subject
      WHERE a.action IN ('payment.form_hint_rejected', 'payment.form_payment_rejected')
        AND a.metadata->>'reason' IN ('payment_bound_elsewhere', 'attempt_has_other_payment', 'settlement_mismatch')
        AND NOT EXISTS (SELECT 1 FROM payment_attempts pa WHERE pa.provider_ref = a.metadata->>'payment_id' AND pa.status = 'succeeded')
        AND NOT EXISTS (SELECT 1 FROM audit_events r WHERE r.action = 'payment.form_payment_refunded' AND r.metadata->>'payment_id' = a.metadata->>'payment_id')
  ) e ORDER BY e.customer_id, e.at DESC
), token_delete_unmatched AS MATERIALIZED (
  -- The scheduler audits a job it finds no adapter for once.
  SELECT a.subject AS outbox_id, min(a.created_at) AS at FROM audit_events a WHERE a.action='${TOKEN_DELETE_UNMATCHED_ACTION}' GROUP BY a.subject
), token_deletion_review AS (
  -- Each unresolved failure is actionable. An audit from an unmatched worker is a warning, not a terminal transition.
  -- The audits are read as one list, never per job row: the finished jobs of the kind grow without bound.
  SELECT ob.payload->>'customer_id' AS customer_id, max(COALESCE(ob.processed_at, unmatched.at, ob.created_at)) AS at,
    string_agg('token_not_deleted: ' || ob.id::text || ' ' || (${tokenDeleteProviderSql('ob')}) || ' ' ||
      CASE WHEN ob.payload->>'error' IN (${TOKEN_DELETE_FAILURE_CODES.map(code => `'${code}'`).join(',')}) THEN ob.payload->>'error'
           WHEN unmatched.outbox_id IS NOT NULL THEN '${TOKEN_DELETE_UNMATCHED_REASON}'
           ELSE 'provider_error' END, '; ' ORDER BY ob.created_at,ob.id) AS detail
  FROM commercial_outbox ob
  LEFT JOIN token_delete_unmatched unmatched ON unmatched.outbox_id=ob.id::text AND ob.status='pending'
  WHERE ob.kind='${TOKEN_DELETE_KIND}' AND ob.payload->>'customer_id' IS NOT NULL
    AND (ob.status='failed' OR (ob.status='pending' AND (unmatched.outbox_id IS NOT NULL OR ob.payload ? 'error')))
  GROUP BY ob.payload->>'customer_id'
), form_payment_review AS (
  SELECT c.id AS customer_id, c.name, c.tenant_id, GREATEST(f.at,t.at) AS at, concat_ws('; ',f.detail,t.detail) AS detail
  FROM customers c LEFT JOIN form_attempt_review f ON c.id=f.customer_id LEFT JOIN token_deletion_review t ON c.id::text=t.customer_id
  WHERE f.customer_id IS NOT NULL OR t.customer_id IS NOT NULL
), provider_payment_review AS (
  -- A paid payment the provider reported that no customer is shown to have made: it did not hold any attempt's secret (a plain callback
  -- mismatch, a wrong amount, an unknown description), so no customer is blamed. One item per payment, until it is settled or refunded.
  SELECT DISTINCT ON (a.metadata->>'payment_id') a.created_at AS at, a.metadata->>'reason' AS detail
  FROM audit_events a
  WHERE a.action = 'payment.form_payment_rejected' AND a.metadata->>'payment_id' IS NOT NULL
    AND a.metadata->>'reason' NOT IN ('bad_shape', 'payment_not_found', 'rate_limited', 'intent_not_fulfilled', 'payment_bound_elsewhere', 'attempt_has_other_payment', 'settlement_mismatch')
    AND NOT EXISTS (SELECT 1 FROM payment_attempts pa WHERE pa.provider_ref = a.metadata->>'payment_id' AND pa.status = 'succeeded')
    AND NOT EXISTS (SELECT 1 FROM audit_events r WHERE r.action = 'payment.form_payment_refunded' AND r.metadata->>'payment_id' = a.metadata->>'payment_id')
  ORDER BY a.metadata->>'payment_id', a.created_at DESC
), others AS (
  SELECT 1 AS rank,'past_due' AS kind, customer_id, tenant_id, NULL::uuid AS operation_id, invoice_id, name, ${iso('due_at')} AS since, NULL::text AS detail, due_at AS sort_at FROM overdue WHERE $3::boolean
  UNION ALL SELECT 2,'refund_rejected', customer_id, tenant_id, NULL, invoice_id, name, ${iso('processed_at')}, reason, processed_at FROM rejected_refunds WHERE money_left AND $3::boolean
  UNION ALL SELECT 2,'refund_not_sent', customer_id, tenant_id, NULL, invoice_id, name, ${iso('processed_at')}, reason, processed_at FROM rejected_refunds WHERE NOT money_left AND $3::boolean
  UNION ALL SELECT 2,'refund_unrecorded', customer_id, tenant_id, NULL, invoice_id, name, ${iso('created_at')}, reason, created_at FROM unrecorded_refunds WHERE $3::boolean
  UNION ALL SELECT 2,'refund_partial', customer_id, tenant_id, NULL, invoice_id, name, ${iso('at')}, NULL, at FROM partial_refunds WHERE $3::boolean
  UNION ALL SELECT 2,'bank_transfer_claimed', customer_id, tenant_id, NULL, invoice_id, name, ${iso('claimed_at')}, value_date, claimed_at FROM claimed_transfers WHERE $3::boolean
  UNION ALL SELECT 2,'transfer_review_pending', customer_id, tenant_id, NULL, invoice_id, name, ${iso('at')}, value_date, at FROM transfer_reviews WHERE $3::boolean
  UNION ALL SELECT 2,'suspension_undelivered', customer_id, tenant_id, NULL, NULL, name,
    ${iso('tenant_status_pending_since')}, tenant_status_failures::text, tenant_status_pending_since FROM status_undelivered WHERE wanted='suspended'
  UNION ALL SELECT 2,'resume_undelivered', customer_id, tenant_id, NULL, NULL, name,
    ${iso('tenant_status_pending_since')}, tenant_status_failures::text, tenant_status_pending_since FROM status_undelivered WHERE wanted='active'
  UNION ALL SELECT 2,'tenant_deletion_due', customer_id, tenant_id, NULL, NULL, name, ${iso('due_at')}, NULL, due_at FROM deletion_due
  UNION ALL SELECT 2,'tenant_deletion_stuck', customer_id, tenant_id, NULL, NULL, name, ${iso('at')}, code, at FROM deletion_stuck
  UNION ALL SELECT 2,'form_payment_review', customer_id, tenant_id, NULL, NULL, name, ${iso('at')}, detail, at FROM form_payment_review WHERE $3::boolean
  UNION ALL SELECT 2,'form_payment_review', NULL::uuid, NULL::uuid, NULL, NULL, 'payment provider', ${iso('at')}, detail, at FROM provider_payment_review WHERE $3::boolean
  UNION ALL SELECT 3,'billing_blocked', customer_id, tenant_id, NULL, NULL, name, ${iso('billing_blocked_at')}, NULL, billing_blocked_at FROM blocked
  UNION ALL SELECT 3,'trial_end_overdue', customer_id, tenant_id, NULL, NULL, name, ${iso('trial_ends_at')}, NULL, trial_ends_at FROM trial_overdue
  UNION ALL SELECT 3,'renewal_failed', customer_id, tenant_id, NULL, NULL, name, ${iso('renewal_failed_at')}, renewal_failure, renewal_failed_at FROM renewal_failures
  UNION ALL SELECT 3,'renewal_failed', customer_id, tenant_id, NULL, NULL, name, ${iso('at')}, detail, at FROM charge_refusals WHERE $3::boolean
  UNION ALL SELECT 4,'stalled_activation', customer_id, tenant_id, NULL, NULL, name, ${iso('order_created_at')}, fulfillment_state, order_created_at FROM stalled
  UNION ALL SELECT 4,'setup_delayed', customer_id, tenant_id, NULL, NULL, name, ${iso('order_created_at')}, CASE WHEN refund_at IS NOT NULL THEN ${iso('refund_at')} END, order_created_at FROM delayed
  UNION ALL SELECT 4,'onboarding_needs_intervention', customer_id, tenant_id, NULL, NULL, name, ${iso('created_at')}, reason, created_at FROM onboarding_quarantined
  UNION ALL SELECT 4,'invitation_failed', customer_id, tenant_id, NULL, NULL, name, ${iso('created_at')}, NULL, created_at FROM invitation_failures
  UNION ALL SELECT 4,'notice_failed', customer_id, tenant_id, NULL, NULL, name, ${iso('processed_at')}, reason, processed_at FROM failed_notices
  UNION ALL SELECT 4,'alert_failed', customer_id, tenant_id, NULL, NULL, name, ${iso('at')}, detail, at FROM failed_alerts
  UNION ALL SELECT 5,'operation_failed', customer_id, tenant_id, id, NULL, name, ${iso('updated_at')}, type, updated_at FROM failed_ops
  UNION ALL SELECT 5,'shared_operation_failed', customer_id, tenant_id, id, NULL, name, ${iso('at')}, type, at FROM failed_jobs
  UNION ALL SELECT 6,'setup_required', customer_id, tenant_id, NULL, NULL, name, ${iso('customer_created_at')}, NULL, customer_created_at FROM setup
  UNION ALL SELECT 7,'renewal_missed', customer_id, tenant_id, NULL, NULL, name, ${iso(renewalInstant)}, NULL, ${renewalInstant} FROM renewing WHERE renewal_at < ${businessToday}
  UNION ALL SELECT 8,'renewal_soon', customer_id, tenant_id, NULL, NULL, name, ${iso(renewalInstant)}, NULL, ${renewalInstant} FROM renewing WHERE renewal_at >= ${businessToday}
), subjects AS (
  SELECT *, NULL::uuid AS agreement_id FROM others
  UNION ALL SELECT 3,'agreement_approval', customer_id, tenant_id, NULL, NULL, name, ${iso('terms_at')}, NULL, terms_at, id FROM approvals
  UNION ALL SELECT 3,'agreement_returned', customer_id, tenant_id, NULL, NULL, name, ${iso('at')}, NULL, at, id FROM returned WHERE $5::boolean
  UNION ALL SELECT 3,'agreement_above_usage', customer_id, tenant_id, NULL, NULL, name, ${iso('at')}, detail, at, id FROM above_usage
  UNION ALL SELECT 3,'agreement_deferred', customer_id, tenant_id, NULL, NULL, name, ${iso('at')}, detail, at, id FROM deferred
  UNION ALL SELECT 8,'agreement_ending', customer_id, tenant_id, NULL, NULL, name, ${iso('at')}, detail, at, id FROM ending WHERE $5::boolean
)`

const countsSql = `SELECT
  (SELECT count(*)::int FROM subscriptions WHERE state IN ('active','trialing')) AS subscriptions_active,
  (SELECT count(*)::int FROM subscriptions WHERE state='pending') AS subscriptions_pending,
  (SELECT CASE WHEN $3::boolean THEN count(DISTINCT customer_id)::int END FROM invoices i WHERE ${invoiceOverdueSql('i', 'now()')}) AS past_due,
  (SELECT count(*)::int FROM customers c JOIN subscriptions s ON s.customer_id=c.id JOIN LATERAL (
     SELECT fulfillment_state,created_at FROM orders WHERE subscription_id=s.id AND NOT cancelled AND fulfillment_state<>'applied'
     ORDER BY created_at DESC,id DESC LIMIT 1) o ON true
   WHERE o.fulfillment_state IN ('failed','needs_intervention')
     OR (o.fulfillment_state IN ('queued','applying') AND o.created_at < now() - make_interval(hours => $1::int))) AS stalled,
  (SELECT count(*)::int FROM customers c LEFT JOIN subscriptions s ON s.customer_id=c.id WHERE c.commercial_setup_required OR s.id IS NULL) AS setup_required,
  (SELECT count(*)::int FROM (SELECT s.*, ${renewalSkipped} AS renewal_skipped FROM subscriptions s) s WHERE ${renewalDue}) AS renewals`

/** A service that is stale or unavailable, one item each and ahead of everything else: no customer is involved, `name` is the component and `detail` its state. The health table being unreadable lists none: the attention list never fails because of health. */
async function serviceDownItems(pool: Pick<Pool, 'query'>) {
  try {
    return (await downComponents(pool)).map(d => attentionItemSchema.parse({ kind: 'service_down', customer_id: null, tenant_id: null, operation_id: null, invoice_id: null, agreement_id: null, name: d.component, since: d.state === 'stale' ? d.last_beat_at : d.since, detail: d.state }))
  } catch (e) { console.error('service health unreadable: %s', logText(e)); return [] }
}

/** GET /v1/commercial/attention (vendor.read): a bounded, prioritized list of what needs the vendor today; `customer_id` limits it to one customer's items (the counts stay global). Overdue invoices, refunds, claimed transfers, transfers awaiting review, card payment review and saved-card refusals are billing detail: only `includeBilling` callers get them. Drafts that wait for approval go only to a caller who may approve them, and drafts sent back and agreements that end only to one who may make a deal. */
export async function attention(pool: Pool, includeBilling: boolean, customerId: string | null = null, mayApprove = false, mayDeal = false) {
  const params = [STALLED_HOURS, RENEWAL_WINDOW_DAYS, includeBilling], drafts = mayApprove ? await draftsAwaitingApproval(pool) : []
  const above = JSON.stringify(await agreementsAboveUsage(pool, new Date()))
  const [services, list, counts] = await Promise.all([
    customerId ? [] : serviceDownItems(pool),
    pool.query(`${subjectsSql}, scoped AS (SELECT * FROM subjects WHERE $7::uuid IS NULL OR customer_id = $7::uuid)
      SELECT (SELECT count(*)::int FROM scoped) AS total,
        COALESCE((SELECT jsonb_agg(to_jsonb(p)-'rank'-'sort_at' ORDER BY p.rank,p.sort_at,p.customer_id,p.tenant_id)
          FROM (SELECT * FROM scoped ORDER BY rank,sort_at,customer_id,tenant_id LIMIT ${ATTENTION_LIMIT}) p),'[]'::jsonb) AS items`, [...params, drafts, mayDeal, above, customerId]),
    pool.query(countsSql, params),
  ])
  return attentionSchema.parse({ items: [...services, ...list.rows[0].items].slice(0, ATTENTION_LIMIT), total: services.length + list.rows[0].total, counts: counts.rows[0] })
}

/** Every item `attention` would list without the cap (billing items included), most urgent first: the alert scan must see what the capped list hides. */
export async function allAttentionItems(pool: Pool) {
  const list = await pool.query(`${subjectsSql}
    SELECT to_jsonb(p)-'rank'-'sort_at' AS item FROM subjects p ORDER BY p.rank,p.sort_at,p.customer_id,p.tenant_id`, [STALLED_HOURS, RENEWAL_WINDOW_DAYS, true, await draftsAwaitingApproval(pool), true, JSON.stringify(await agreementsAboveUsage(pool, new Date()))])
  return [...await serviceDownItems(pool), ...list.rows.map(row => attentionItemSchema.parse(row.item))]
}
