-- `hosting_model` now decides what this control plane acts on: the published registry, the registry's mutations, a tenant's deletion and its
-- entitlement source all take `shared_managed` only. Until now a registry mutation bound any SaaS tenant without reading it, so the rule of
-- schema_034 is applied again: a tenant with a binding row, enabled or not, is on the shared runtime. No workspace was moved before this
-- version, so none of them is one that `tenant-hosting` handed over. A `customer_hosted` tenant with a binding row is a contradiction: a
-- deleted one is settled by its binding like the others, and a live one, which a `deleting` one still is (a withdrawal brings it back),
-- refuses the whole run until a person has confirmed it.
DO $$
DECLARE contradictory text;
BEGIN
  SELECT string_agg(quote_literal(t.id), ', ' ORDER BY t.id) INTO contradictory FROM tenants t
    WHERE t.hosting_model = 'customer_hosted' AND t.status <> 'deleted' AND EXISTS (SELECT 1 FROM shared_registry_bindings b WHERE b.control_tenant_id = t.id);
  IF contradictory IS NOT NULL THEN
    RAISE EXCEPTION 'customer_hosted_with_shared_binding: these tenants are customer_hosted but have a shared registry binding, which is permanent, so they can enter this version only as shared_managed. Run this SQL on the control database, then migrate again: UPDATE tenants SET hosting_model = ''shared_managed'' WHERE id IN (%); If the customer really hosts one of them, record it after the migration: disable its route (POST /v1/registry/mutations), then set its hosting_model back to customer_hosted with SQL. tenant-hosting is not for it: that command hands over only a workspace that runs here.', contradictory;
  END IF;
END $$;
UPDATE tenants t SET hosting_model = 'shared_managed'
  WHERE t.hosting_model <> 'shared_managed' AND EXISTS (SELECT 1 FROM shared_registry_bindings b WHERE b.control_tenant_id = t.id);

-- `tenant-adopt` and `tenant-hosting` publish a tenant's move in the registry as the host operator, the actor `hostOperatorActor()`
-- returns: issuer 'operator', uid 0 (as schema_101 allowed for a shared job's requests). Every other actor keeps a positive uid.
ALTER TABLE shared_registry_audit DROP CONSTRAINT shared_registry_audit_actor_uid_check;
ALTER TABLE shared_registry_audit ADD CONSTRAINT shared_registry_audit_actor_uid_check CHECK(actor_uid > 0 OR (issuer = 'operator' AND actor_uid = 0));
