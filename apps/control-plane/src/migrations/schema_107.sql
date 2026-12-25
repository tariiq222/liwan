-- One workspace closed for maintenance (`workspace-maintenance <tenant-id> --on|--off`): who closed it, why, the capture time of the copy it is
-- being switched to when there is one, and how it ended. While a row is open the workspace's route is published disabled and nothing but the
-- command itself opens it again. A tenant has one open row at most; the closed ones stay as its history. `trial_end_unsent`: a trial deadline
-- could not be sent while it was closed, and has not been since.
CREATE TABLE workspace_maintenance (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  control_tenant_id uuid NOT NULL REFERENCES tenants(id),
  operator text NOT NULL,
  reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 3 AND 1000),
  artifact_at timestamptz,
  opened_at timestamptz NOT NULL DEFAULT now(),
  closed_at timestamptz CHECK (closed_at >= opened_at),
  outcome text CHECK (outcome IN ('restored','reopened')),
  trial_end_unsent boolean NOT NULL DEFAULT false,
  CHECK ((closed_at IS NULL) = (outcome IS NULL)));
CREATE UNIQUE INDEX workspace_maintenance_open ON workspace_maintenance(control_tenant_id) WHERE closed_at IS NULL;
