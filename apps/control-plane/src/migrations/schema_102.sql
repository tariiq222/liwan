-- A cancelled customer that returns on a new agreement keeps its customer, workspace and subscription. Its new life counts from here: the moment that agreement was issued.
-- What was placed, invoiced or paid before it belongs to an earlier life. Null until a subscription returns.
ALTER TABLE subscriptions ADD COLUMN restarted_at timestamptz;

-- A paid period of the earlier life that made way for the returning order. It is paid again when that order ends undelivered.
ALTER TABLE renewals ADD COLUMN set_aside_by uuid REFERENCES orders(id);
CREATE INDEX renewals_set_aside_by ON renewals(set_aside_by) WHERE set_aside_by IS NOT NULL;

-- The opening order a cancelled subscription waits for is its return. Nothing returned before this version, so one still waiting ended with its subscription.
UPDATE subscriptions s SET target_revision_id=NULL,revision=s.revision+1 WHERE s.state='cancelled'
  AND EXISTS (SELECT 1 FROM orders o WHERE o.subscription_id=s.id AND o.kind='new' AND o.target_revision_id=s.target_revision_id);

-- The figures, and the step that starts a new life, read when a subscription left service; one that left before schema 074 has no time. The log knows it: the first
-- stop or end since the subscription last ran. Where the log has none, the time stays unknown.
UPDATE subscriptions s SET left_service_at=gone.at FROM (
  SELECT e.subject,min(e.created_at) AS at FROM audit_events e
  WHERE (e.action='subscription.cancellation_effective' OR e.changes#>>'{subscription_state,to}' IN ('suspended','cancelled'))
    AND NOT EXISTS (SELECT 1 FROM audit_events ran WHERE ran.subject=e.subject AND ran.created_at>e.created_at AND ran.changes#>>'{subscription_state,to}' IN ('trialing','active','past_due'))
  GROUP BY e.subject) gone
WHERE s.left_service_at IS NULL AND s.state IN ('suspended','cancelled') AND gone.subject=s.id::text;

-- No customer has a right to a refund any more (owner decision 2026-12-20): the window it was judged by goes. Staff refund by hand, with a reason.
ALTER TABLE billing_settings DROP COLUMN refund_window_days;
