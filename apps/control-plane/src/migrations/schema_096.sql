-- A tenant asks for a subscription change instead of making one: its request is a lead in the sales inbox, under its customer.
-- The website's contact requests and these share one table; `source` says which, and `customer_id` ties a lead to the customer
-- (set on a tenant request, set by sales on a website lead).
-- The idempotency key and a digest of the body make a retried submit the same lead; a different body under the same key is a conflict.
ALTER TABLE public_contact_requests
  ADD COLUMN source text NOT NULL DEFAULT 'website' CHECK (source IN ('website','tenant_change')),
  ADD COLUMN customer_id uuid REFERENCES customers(id) ON DELETE CASCADE,
  ADD COLUMN request jsonb,
  ADD COLUMN idempotency_key uuid,
  ADD COLUMN request_digest text,
  ADD CONSTRAINT public_contact_requests_tenant_change_check CHECK (
    source <> 'tenant_change' OR (customer_id IS NOT NULL AND request IS NOT NULL AND idempotency_key IS NOT NULL AND request_digest IS NOT NULL)),
  ADD CONSTRAINT public_contact_requests_idempotency_key UNIQUE (customer_id, idempotency_key);
CREATE INDEX public_contact_requests_customer_idx ON public_contact_requests(customer_id, created_at DESC) WHERE customer_id IS NOT NULL;
