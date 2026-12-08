-- One backup format (`odoo-pg-bucket-v2`, deploy/backup/manifest.py): the one-value `format` column goes.
-- Console artifacts written before it used the removed two-file layout that nothing reads any more, so their
-- records are retired in the purged shape (schema_066.sql). Their directories under `<stateDir>/backups/` are
-- removed on the server as a separate operator step. The purge guard only lets a committed tenant deletion purge
-- a record, so it is disabled for this one statement; the migration runs in one transaction.
ALTER TABLE shared_backups DISABLE TRIGGER shared_backups_immutable;
UPDATE shared_backups b SET purged_at = clock_timestamp(), artifact_path = NULL, snapshot = '{}'::jsonb
  FROM shared_odoo_backups m WHERE m.backup_id = b.id AND b.purged_at IS NULL;
ALTER TABLE shared_backups ENABLE TRIGGER shared_backups_immutable;
ALTER TABLE shared_odoo_backups DROP COLUMN format;
