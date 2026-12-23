-- On-demand workspace backups, asked for on the platform API.
-- The capability `backups.start` (back up one workspace now) joins the names schema_103 allows, in the grants and in the per-call audit rows
-- alike. Existing rows keep their capability, and nobody is granted the new one here.
ALTER TABLE platform_actors DROP CONSTRAINT platform_actors_capability_check;
ALTER TABLE platform_actors ADD CONSTRAINT platform_actors_capability_check CHECK (capability IN ('workspaces.read', 'workspaces.suspend', 'workspaces.deletion.withdraw', 'workspaces.admin_contact.manage', 'operations.manage', 'releases.read', 'backups.read', 'backups.start', 'health.read', 'ai_provider.manage', 'audit.read'));
ALTER TABLE platform_audit_events DROP CONSTRAINT platform_audit_events_capability_check;
ALTER TABLE platform_audit_events ADD CONSTRAINT platform_audit_events_capability_check CHECK (capability IN ('workspaces.read', 'workspaces.suspend', 'workspaces.deletion.withdraw', 'workspaces.admin_contact.manage', 'operations.manage', 'releases.read', 'backups.read', 'backups.start', 'health.read', 'ai_provider.manage', 'audit.read'));

-- One running job per workspace, except that a running `capture` stands beside another job: it is the scheduled backup run now, which never
-- held a workspace's jobs back. The claim of a `capture` allows one at a time over all workspaces.
DROP INDEX shared_jobs_one_running;
CREATE UNIQUE INDEX shared_jobs_one_running ON shared_jobs(control_tenant_id) WHERE state = 'running' AND payload->>'operation' IS DISTINCT FROM 'capture';

-- `service_health_states` as schema_077 defines it, with one difference: a running `capture` job (the on-demand backup) gives the scheduler
-- no long grace. The worker runs it beside its loop, so the scheduler still ticks and is stale after 5 minutes without a beat; any other
-- shared job holds the loop and still gives 2 hours. Replacing the function keeps its owner and the EXECUTE grant of schema_087.
CREATE OR REPLACE FUNCTION service_health_states(at timestamptz) RETURNS TABLE(component text, state text, since timestamptz, last_beat_at timestamptz, detail jsonb, down boolean)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  WITH known(component, beat, worker_adapter, stale_after) AS (VALUES
    ('shared_worker', true, false, interval '2 minutes'),
    ('commercial_scheduler', true, false, CASE WHEN EXISTS (SELECT 1 FROM shared_jobs WHERE state = 'running' AND lease_until > at AND payload->>'operation' IS DISTINCT FROM 'capture') THEN interval '2 hours' ELSE interval '5 minutes' END),
    ('payment_adapter', false, true, NULL::interval),
    ('mail_adapter', false, true, NULL::interval),
    ('alert_channel', false, true, NULL::interval),
    ('api_payment_adapter', false, false, NULL::interval)
  ), states AS (
    SELECT k.component, k.worker_adapter, h.started_at AS since, h.beat_at AS last_beat_at, h.detail,
      CASE WHEN h.component IS NULL THEN 'never_seen'
        WHEN k.beat THEN CASE WHEN at - h.beat_at > k.stale_after THEN 'stale' ELSE 'ok' END
        WHEN h.detail->>'available' = 'true' THEN 'ok' ELSE 'unavailable' END AS state
    FROM known k LEFT JOIN service_heartbeats h ON h.component = k.component
  )
  SELECT s.component, s.state, s.since, s.last_beat_at, s.detail,
    s.state IN ('stale', 'unavailable') AND (NOT s.worker_adapter OR (SELECT w.state FROM states w WHERE w.component = 'shared_worker') = 'ok') AS down
  FROM states s
$$;
REVOKE ALL ON FUNCTION service_health_states(timestamptz) FROM PUBLIC;
