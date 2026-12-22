-- Platform API (/v1/platform/*): the Liwan instance calls the control plane for its own staff, and the control plane decides what each
-- Liwan user may do. Grants are keyed by Liwan user id alone, and user ids are reused: replacing or restoring the Liwan instance database
-- requires revoking every platform grant first.
-- platform_actors: which Liwan user (res.users id) holds which capability. A grant is ended by setting its three revoke columns, once;
--   the row is kept as history and nothing else about it changes.
-- platform_audit_events: one structured row per authenticated platform call (done, refused or failed), kept apart from audit_events
--   (free-text rows keyed by subject) so the console can filter by actor, capability and result. An action first writes an
--   `authorized` row (no status yet) and only then runs, so an action never goes unrecorded; its outcome row follows.
CREATE TABLE platform_actors (
  id uuid PRIMARY KEY,
  user_id bigint NOT NULL CHECK (user_id > 0),
  capability text NOT NULL CHECK (capability IN ('workspaces.read', 'workspaces.suspend', 'workspaces.deletion.withdraw', 'operations.manage', 'releases.read', 'backups.read', 'health.read', 'ai_provider.manage', 'audit.read')),
  granted_at timestamptz NOT NULL DEFAULT now(),
  granted_by text NOT NULL,
  grant_reason text NOT NULL,
  revoked_at timestamptz,
  revoked_by text,
  revoke_reason text,
  CHECK ((revoked_at IS NULL) = (revoked_by IS NULL) AND (revoked_at IS NULL) = (revoke_reason IS NULL))
);
CREATE UNIQUE INDEX platform_actors_active ON platform_actors (user_id, capability) WHERE revoked_at IS NULL;

CREATE FUNCTION platform_actors_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'platform_actors_immutable'; END IF;
  IF OLD.revoked_at IS NOT NULL OR NEW.revoked_at IS NULL
    OR to_jsonb(NEW) - 'revoked_at' - 'revoked_by' - 'revoke_reason' IS DISTINCT FROM to_jsonb(OLD) - 'revoked_at' - 'revoked_by' - 'revoke_reason' THEN
    RAISE EXCEPTION 'platform_actors_immutable';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER platform_actors_guard BEFORE UPDATE OR DELETE ON platform_actors
  FOR EACH ROW EXECUTE FUNCTION platform_actors_guard();

CREATE TABLE platform_audit_events (
  id uuid PRIMARY KEY,
  actor_user_id bigint NOT NULL,
  capability text NOT NULL CHECK (capability IN ('workspaces.read', 'workspaces.suspend', 'workspaces.deletion.withdraw', 'operations.manage', 'releases.read', 'backups.read', 'health.read', 'ai_provider.manage', 'audit.read')),
  method text NOT NULL,
  route text NOT NULL,
  target text,
  result text NOT NULL CHECK (result IN ('authorized', 'succeeded', 'refused', 'failed')),
  status integer,
  code text,
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK ((result = 'authorized') = (status IS NULL))
);
CREATE INDEX platform_audit_events_created ON platform_audit_events (created_at DESC);
CREATE INDEX platform_audit_events_actor ON platform_audit_events (actor_user_id, created_at DESC);
CREATE TRIGGER platform_audit_events_guard BEFORE UPDATE OR DELETE ON platform_audit_events
  FOR EACH ROW EXECUTE FUNCTION commercial_immutable();
