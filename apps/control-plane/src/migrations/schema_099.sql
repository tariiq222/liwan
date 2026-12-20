-- Every delivery to a workspace now says whether its applications are a trial's (`authority.trial`), and a reconfigure job without the mark no
-- longer parses: it would fail every claim and recovery would skip it. As the migration that ended free bases did, a job of the old shape that is not finished closes and
-- frees its key, and the order it was for is delivered again under the same operation: the new job reads the mark from the subscription's own
-- state, and what had already reached the workspace is found there. A failed one whose order is still being recovered frees its key and its
-- effect only when its journal proves it wrote nothing, so the recovery decides as if it had none. One that may have written stays linked: the
-- recovery cannot read it and defers the order to the operator rather than refund a delivery that may have reached the workspace. A finished
-- job stays as it was: it never proves a paid delivery, so the retention sweep sends the applied revision again where a paid trial is due it.
CREATE TEMP TABLE unmarked_jobs ON COMMIT DROP AS
  SELECT j.id,j.state,j.payload->'authority'->>'order_id' AS order_id FROM shared_jobs j
  WHERE j.payload->>'operation'='reconfigure' AND NOT (j.payload->'authority' ? 'trial') AND j.payload->'authority'->>'ai_push' IS NULL
    AND (j.state IN ('queued','running','needs_intervention') OR (j.state='failed' AND j.journal->>'may_have_written'='false' AND EXISTS (SELECT 1 FROM orders o
      WHERE o.id::text=j.payload->'authority'->>'order_id' AND NOT o.cancelled AND o.fulfillment_state IN ('failed','needs_intervention'))));
ALTER TABLE shared_jobs DISABLE TRIGGER shared_job_identity;
UPDATE shared_jobs SET state='failed',lease_until=NULL,business_key=business_key||':trial-mark' WHERE id IN (SELECT id FROM unmarked_jobs);
ALTER TABLE shared_jobs ENABLE TRIGGER shared_job_identity;
UPDATE fulfillment_effects SET job_id=NULL WHERE receipt IS NULL AND job_id IN (SELECT id FROM unmarked_jobs);
UPDATE orders SET fulfillment_state='queued',fulfillment_retries=0,fulfillment_retry_at=NULL,fulfillment_failure_code=NULL
  WHERE id::text IN (SELECT order_id FROM unmarked_jobs WHERE state<>'failed') AND NOT cancelled AND payment_state IN ('paid','not_required')
    AND fulfillment_state<>'applied';
INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload)
  SELECT gen_random_uuid(),'fulfillment.enqueue',o.id::text,'trial-mark',jsonb_build_object('order_id',o.id,'subscription_id',o.subscription_id,'target_revision_id',o.target_revision_id)
  FROM orders o WHERE o.id::text IN (SELECT order_id FROM unmarked_jobs WHERE state<>'failed') AND NOT o.cancelled AND o.fulfillment_state='queued';
