-- The process log, payment receipts and the finance review of a bank transfer sales recorded.

-- One store for the log: a step is an audit row that also names its customer, its step and its whitelisted changes. The guard of schema_088
-- freezes every column but metadata, so these are immutable too. The ids are not foreign keys: history outlives the records it names.
ALTER TABLE audit_events
  ADD COLUMN customer_id uuid,
  ADD COLUMN step text CONSTRAINT audit_events_step_check CHECK (step IN ('receipt.uploaded','transfer.recorded','transfer.approved','transfer.rejected',
    'payment.bank_transfer_received','invoice.replaced','invoice.voided','subscription.suspended','subscription.resumed')),
  ADD COLUMN changes jsonb,
  ADD COLUMN invoice_id uuid,
  ADD COLUMN receipt_id uuid,
  ADD CONSTRAINT audit_events_step_complete CHECK (CASE WHEN step IS NULL THEN num_nonnulls(customer_id,changes,invoice_id,receipt_id)=0
    ELSE step=action AND customer_id IS NOT NULL AND changes IS NOT NULL AND jsonb_typeof(changes)='object' END);
CREATE INDEX audit_events_customer_step ON audit_events (customer_id, created_at DESC, id DESC) WHERE step IS NOT NULL;

-- A receipt is evidence: it never changes and never goes. Only a customer's deletion removes the file, and the digest row stays.
CREATE TABLE payment_receipts (
  id uuid PRIMARY KEY,
  customer_id uuid NOT NULL REFERENCES customers(id),
  invoice_id uuid NOT NULL REFERENCES invoices(id),
  content bytea,
  media_type text NOT NULL CHECK (media_type IN ('application/pdf','image/jpeg','image/png')),
  size_bytes integer NOT NULL CHECK (size_bytes BETWEEN 1 AND 5242880),
  sha256 text NOT NULL CHECK (sha256 ~ '^[a-f0-9]{64}$'),
  uploaded_by text NOT NULL CHECK (length(uploaded_by) > 0),
  created_at timestamptz NOT NULL DEFAULT now(),
  content_deleted_at timestamptz,
  CONSTRAINT payment_receipts_content CHECK ((content IS NULL) = (content_deleted_at IS NOT NULL) AND (content IS NULL OR octet_length(content) = size_bytes)),
  UNIQUE (invoice_id, sha256)
);
CREATE INDEX payment_receipts_customer ON payment_receipts (customer_id);
CREATE INDEX payment_receipts_sha256 ON payment_receipts (sha256);
CREATE FUNCTION payment_receipts_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.content IS NULL THEN RAISE EXCEPTION 'payment_receipts_content_required'; END IF;
    RETURN NEW;
  END IF;
  IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'payment_receipts_immutable'; END IF;
  IF OLD.content IS NULL OR NEW.content IS NOT NULL OR NEW.content_deleted_at IS NULL
    OR to_jsonb(NEW) - 'content' - 'content_deleted_at' IS DISTINCT FROM to_jsonb(OLD) - 'content' - 'content_deleted_at' THEN
    RAISE EXCEPTION 'payment_receipts_immutable';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER payment_receipts_guard BEFORE INSERT OR UPDATE OR DELETE ON payment_receipts
  FOR EACH ROW EXECUTE FUNCTION payment_receipts_guard();

-- A transfer sales recorded carries its receipt, its recorder and a review; one finance recorded itself has none of them. A rejected
-- transfer never was money: its attempt is closed and its reference is free again for the replacement invoice. `trial_ends_at` is the
-- trial end the transfer was recorded under, which applying a conversion clears from the subscription.
ALTER TABLE payment_attempts
  ADD COLUMN receipt_id uuid REFERENCES payment_receipts(id),
  ADD COLUMN recorded_by text,
  ADD COLUMN review_state text CHECK (review_state IN ('pending','approved','rejected')),
  ADD COLUMN reviewed_by text,
  ADD COLUMN reviewed_at timestamptz,
  ADD COLUMN review_reason text CHECK (review_reason IN ('not_received','amount_mismatch','receipt_invalid','wrong_account','duplicate')),
  ADD COLUMN trial_ends_at timestamptz,
  ADD CONSTRAINT payment_attempts_review_complete CHECK (CASE WHEN review_state IS NULL
    THEN num_nonnulls(receipt_id,recorded_by,reviewed_by,reviewed_at,review_reason,trial_ends_at)=0
    ELSE kind='bank_transfer' AND receipt_id IS NOT NULL AND recorded_by IS NOT NULL
      AND (review_state='pending') = (reviewed_by IS NULL) AND (review_state='pending') = (reviewed_at IS NULL)
      AND (review_state='rejected') = (review_reason IS NOT NULL) AND (review_state<>'rejected' OR status='canceled') END),
  ADD CONSTRAINT payment_attempts_other_reviewer CHECK (reviewed_by IS NULL OR reviewed_by <> recorded_by);
CREATE INDEX payment_attempts_receipt ON payment_attempts (receipt_id) WHERE receipt_id IS NOT NULL;
DROP INDEX payment_attempts_provider_ref;
CREATE UNIQUE INDEX payment_attempts_provider_ref ON payment_attempts(provider, provider_ref)
  WHERE provider_ref IS NOT NULL AND review_state IS DISTINCT FROM 'rejected';

-- Under `on_finance_confirm` the same recording waits here, beside what the customer said itself, until finance decides. The customer's own
-- columns (value_date, sender_reference, claimed_at) never hold what sales typed.
ALTER TABLE bank_transfer_claims
  ALTER COLUMN value_date DROP NOT NULL,
  ADD COLUMN receipt_id uuid REFERENCES payment_receipts(id),
  ADD COLUMN recorded_by text,
  ADD COLUMN recorded_reference text CHECK (length(recorded_reference) BETWEEN 1 AND 200),
  ADD COLUMN recorded_value_date date,
  ADD COLUMN recorded_at timestamptz,
  ADD CONSTRAINT bank_transfer_claims_recorded CHECK (num_nulls(receipt_id,recorded_by,recorded_reference,recorded_value_date,recorded_at) IN (0,5)),
  ADD CONSTRAINT bank_transfer_claims_said CHECK (value_date IS NOT NULL OR (receipt_id IS NOT NULL AND sender_reference IS NULL));
CREATE INDEX bank_transfer_claims_receipt ON bank_transfer_claims (receipt_id) WHERE receipt_id IS NOT NULL;

ALTER TABLE billing_settings
  ADD COLUMN transfer_activation text NOT NULL DEFAULT 'on_record' CHECK (transfer_activation IN ('on_record','on_finance_confirm'));

-- A rejected transfer reverses the order it paid. Nothing is refunded, so `reversed` is final, and a replacement order for the same quote
-- collects the money: one quote has one original order and each order at most one replacement.
ALTER TABLE orders DROP CONSTRAINT orders_payment_state_check,
  ADD CONSTRAINT orders_payment_state_check CHECK (payment_state IN ('not_required','awaiting_payment','paid','refund_pending','refunded','reversed')),
  ADD COLUMN replaces_order_id uuid UNIQUE REFERENCES orders(id),
  DROP CONSTRAINT orders_quote_id_key;
CREATE UNIQUE INDEX orders_original_quote ON orders(quote_id) WHERE replaces_order_id IS NULL;
CREATE INDEX orders_quote ON orders(quote_id);
CREATE OR REPLACE FUNCTION order_payment_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.payment_state='paid' AND NEW.payment_state='awaiting_payment' THEN RAISE EXCEPTION 'order_payment_regression'; END IF;
  IF NEW.payment_state<>OLD.payment_state AND (OLD.payment_state='reversed' OR (NEW.payment_state='reversed' AND OLD.payment_state<>'paid')) THEN
    RAISE EXCEPTION 'order_reversal_invalid';
  END IF;
  IF NEW.id<>OLD.id OR NEW.customer_id<>OLD.customer_id OR NEW.quote_id<>OLD.quote_id
    OR NEW.target_revision_id<>OLD.target_revision_id OR NEW.due_now_minor<>OLD.due_now_minor
    OR NEW.idempotency_key<>OLD.idempotency_key OR NEW.request_digest<>OLD.request_digest
    OR NEW.replaces_order_id IS DISTINCT FROM OLD.replaces_order_id THEN
    RAISE EXCEPTION 'order_identity_immutable';
  END IF;
  RETURN NEW;
END $$;

ALTER TABLE invoice_adjustments DROP CONSTRAINT invoice_adjustments_cause,
  ADD CONSTRAINT invoice_adjustments_cause CHECK (cause IN ('vendor_refund','duplicate_payment','provider_refund','payment_after_cancellation','automatic_refund','fulfillment_failure','transfer_rejected'));

-- The one grace a rejected transfer gives an invoice that was never paid. An issued invoice never changes, so its later due date is a fact of
-- its own beside it: once per invoice, never earlier than the date on the invoice, and immutable.
CREATE TABLE invoice_due_extensions (
  invoice_id uuid PRIMARY KEY REFERENCES invoices(id),
  due_at timestamptz NOT NULL,
  created_by text NOT NULL CHECK (length(created_by) > 0),
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE FUNCTION invoice_due_extensions_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM invoices WHERE id=NEW.invoice_id AND status='issued' AND due_at<=NEW.due_at) THEN
    RAISE EXCEPTION 'invoice_due_extension_invalid';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER invoice_due_extensions_insert BEFORE INSERT ON invoice_due_extensions FOR EACH ROW EXECUTE FUNCTION invoice_due_extensions_guard();
CREATE TRIGGER invoice_due_extensions_guard BEFORE UPDATE OR DELETE ON invoice_due_extensions FOR EACH ROW EXECUTE FUNCTION commercial_immutable();
