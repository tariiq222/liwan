-- Platform API: the capability `backups.start` (back up one workspace now) joins the names schema_103 allows, in the grants and in the
-- per-call audit rows alike. Existing rows keep their capability, and nobody is granted the new one here.
ALTER TABLE platform_actors DROP CONSTRAINT platform_actors_capability_check;
ALTER TABLE platform_actors ADD CONSTRAINT platform_actors_capability_check CHECK (capability IN ('workspaces.read', 'workspaces.suspend', 'workspaces.deletion.withdraw', 'workspaces.admin_contact.manage', 'operations.manage', 'releases.read', 'backups.read', 'backups.start', 'health.read', 'ai_provider.manage', 'audit.read'));
ALTER TABLE platform_audit_events DROP CONSTRAINT platform_audit_events_capability_check;
ALTER TABLE platform_audit_events ADD CONSTRAINT platform_audit_events_capability_check CHECK (capability IN ('workspaces.read', 'workspaces.suspend', 'workspaces.deletion.withdraw', 'workspaces.admin_contact.manage', 'operations.manage', 'releases.read', 'backups.read', 'backups.start', 'health.read', 'ai_provider.manage', 'audit.read'));
