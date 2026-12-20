-- Optional founder quick-setup draft captured while the workspace is provisioning and scrubbed once consumed on handoff accept.
ALTER TABLE public_signups ADD COLUMN setup_draft jsonb;
