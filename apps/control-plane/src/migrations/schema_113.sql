-- Run after prior-service deliveries have settled. A pending form was accepted under narrower consent: never cancel it silently or
-- export its name/company through the new protocol. Hold all three writers while checking, then alter in the same transaction.
LOCK TABLE demo_requests,demo_quotes,commercial_outbox IN ACCESS EXCLUSIVE MODE;
DO $$ BEGIN
  IF EXISTS(SELECT 1 FROM commercial_outbox WHERE kind IN ('demo.intake','demo.quote') AND status='pending')
    OR EXISTS(SELECT 1 FROM demo_requests WHERE intake_state='pending') THEN
    RAISE EXCEPTION 'demo sales upgrade requires all pending registration and quote deliveries to settle';
  END IF;
END $$;
-- Historical receipts and live demos stay intact. Free-text requests cannot be exported by the new service.
ALTER TABLE demo_quotes DROP COLUMN message,
  ADD COLUMN structured boolean NOT NULL DEFAULT false,
  ADD COLUMN company text CHECK (char_length(company) BETWEEN 1 AND 120),
  ADD COLUMN activity text CHECK (char_length(activity) BETWEEN 1 AND 120),
  ADD COLUMN contact text CHECK (contact IN ('registered','alternate')),
  ADD COLUMN contact_name text CHECK (char_length(contact_name) BETWEEN 1 AND 120),
  ADD COLUMN contact_mobile text CHECK (contact_mobile ~ '^\+[1-9][0-9]{7,14}$'),
  ADD CONSTRAINT demo_quotes_details_complete CHECK (
    (company IS NULL AND activity IS NULL AND contact IS NULL AND contact_name IS NULL AND contact_mobile IS NULL) OR
    (company IS NOT NULL AND activity IS NOT NULL AND contact IS NOT NULL AND
      ((contact='registered' AND contact_name IS NULL AND contact_mobile IS NULL) OR
       (contact='alternate' AND contact_name IS NOT NULL AND contact_mobile IS NOT NULL))));
-- Old receipts may contain several attempts. The durable structured marker distinguishes newly consented sales requests and keeps
-- their one-per-demo uniqueness guard after the personal details are purged. No contact data is copied into historical receipts.
CREATE UNIQUE INDEX demo_quotes_structured_request ON demo_quotes(request_id) WHERE structured;
