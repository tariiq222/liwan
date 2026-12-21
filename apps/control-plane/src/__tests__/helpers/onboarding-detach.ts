/**
 * Remedy B of runbook 4.1.5 (docs/operations/saas-commercial-runbook.md), the statement written there with `$1` for `'<request_id>'`:
 * clears the customer's owner of a reserved onboarding only while nothing of it ever left the reservation, and anonymises that
 * onboarding's administrator in the same statement, so the anonymising cannot run without the detach. The deletion run reaches
 * onboardings only through the customer's current tenant, so it would never anonymise a detached one later.
 */
export const DETACH_RESERVED_ONBOARDING = `WITH detached AS (
  UPDATE customers SET enrollment_request_id = NULL
  WHERE enrollment_request_id = $1::uuid AND tenant_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM subscriptions s WHERE s.customer_id = customers.id AND s.tenant_id IS NOT NULL)
    AND EXISTS (SELECT 1 FROM shared_onboardings o WHERE o.request_id = customers.enrollment_request_id AND o.job_id IS NULL)
    AND NOT EXISTS (SELECT 1 FROM shared_jobs j WHERE j.control_tenant_id = customers.enrollment_request_id)
  RETURNING $1::uuid AS request_id
)
UPDATE shared_onboardings o SET admin_name = NULL, admin_login = NULL
FROM detached d WHERE o.request_id = d.request_id
RETURNING o.request_id;`
