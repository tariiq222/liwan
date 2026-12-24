-- `tenant-adopt` and `tenant-hosting` publish a tenant's move in the registry as the host operator, the actor `hostOperatorActor()`
-- returns: issuer 'operator', uid 0 (as schema_101 allowed for a shared job's requests). Every other actor keeps a positive uid.
ALTER TABLE shared_registry_audit DROP CONSTRAINT shared_registry_audit_actor_uid_check;
ALTER TABLE shared_registry_audit ADD CONSTRAINT shared_registry_audit_actor_uid_check CHECK(actor_uid > 0 OR (issuer = 'operator' AND actor_uid = 0));
