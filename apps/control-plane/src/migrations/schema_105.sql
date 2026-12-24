-- Billing source (src/billing-source): a second reconciliation feed, the paid invoices, beside the subscriptions. The pull state has one row
-- per feed; the singleton row becomes the row of `subscriptions`. `cursor_at` is the verbatim `updated_at` (subscriptions) or
-- `announced_at` (invoices) of the last row of the feed's last successful pass.
ALTER TABLE billing_source_pull_state ADD COLUMN feed text CHECK (feed IN ('subscriptions','invoices'));
UPDATE billing_source_pull_state SET feed='subscriptions';
ALTER TABLE billing_source_pull_state DROP COLUMN singleton;
ALTER TABLE billing_source_pull_state ADD PRIMARY KEY (feed);
ALTER TABLE billing_source_pull_state RENAME COLUMN cursor_updated_at TO cursor_at;
INSERT INTO billing_source_pull_state(feed) VALUES ('invoices');

-- `invoice_conflict` (subject 'invoice:7781'): a paid invoice arrived again with lines or a customer the pack ledger does not hold.
ALTER TABLE billing_source_issues DROP CONSTRAINT billing_source_issues_kind_check;
ALTER TABLE billing_source_issues ADD CONSTRAINT billing_source_issues_kind_check CHECK (kind IN ('unmapped_code','subscription_held','pull_failing',
  'pull_item_invalid','writeback_failing','credit_held','credit_refused','revision_conflict','revision_regressed','ended_reopen_refused',
  'activation_lapsed','delivery_failed','coverage_unknown','event_gap','invoice_conflict'));
