-- Sales team in the vendor console: the customer_success role becomes sales_manager (stored grants carry forward), and the
-- website's contact requests become a worked leads inbox (status, assignee, linked customer, edit revision).
ALTER TABLE vendor_account_roles DROP CONSTRAINT vendor_account_roles_role_check;
UPDATE vendor_account_roles SET role = 'sales_manager' WHERE role = 'customer_success';
ALTER TABLE vendor_account_roles
  ADD CONSTRAINT vendor_account_roles_role_check CHECK (role IN ('owner','sales_manager','finance','product','operations','support'));

ALTER TABLE public_contact_requests
  ADD COLUMN status text NOT NULL DEFAULT 'new' CHECK (status IN ('new','contacted','qualified','won','lost')),
  ADD COLUMN assigned_to bigint REFERENCES vendor_accounts(id) ON DELETE SET NULL,
  ADD COLUMN customer_id uuid REFERENCES customers(id) ON DELETE SET NULL,
  ADD COLUMN revision integer NOT NULL DEFAULT 1 CHECK (revision >= 1),
  ADD COLUMN updated_at timestamptz;
UPDATE public_contact_requests SET updated_at = created_at;
ALTER TABLE public_contact_requests ALTER COLUMN updated_at SET NOT NULL, ALTER COLUMN updated_at SET DEFAULT now();
CREATE INDEX public_contact_requests_status_idx ON public_contact_requests(status, created_at DESC);
CREATE INDEX public_contact_requests_assignee_idx ON public_contact_requests(assigned_to) WHERE assigned_to IS NOT NULL;
