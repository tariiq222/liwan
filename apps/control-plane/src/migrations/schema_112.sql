-- Support entry is independently grantable. Expand the grant and audit catalogs only;
-- no actor, administrator or existing platform grant receives this capability automatically.
ALTER TABLE platform_actors DROP CONSTRAINT platform_actors_capability_check;
ALTER TABLE platform_actors ADD CONSTRAINT platform_actors_capability_check CHECK (capability IN ('workspaces.read', 'workspaces.suspend', 'workspaces.deletion.withdraw', 'workspaces.admin_contact.manage', 'workspaces.support.enter', 'operations.manage', 'releases.read', 'backups.read', 'backups.start', 'health.read', 'ai_provider.manage', 'audit.read'));
ALTER TABLE platform_audit_events DROP CONSTRAINT platform_audit_events_capability_check;
ALTER TABLE platform_audit_events ADD CONSTRAINT platform_audit_events_capability_check CHECK (capability IN ('workspaces.read', 'workspaces.suspend', 'workspaces.deletion.withdraw', 'workspaces.admin_contact.manage', 'workspaces.support.enter', 'operations.manage', 'releases.read', 'backups.read', 'backups.start', 'health.read', 'ai_provider.manage', 'audit.read'));
