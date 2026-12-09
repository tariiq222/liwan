-- Telephony cell cleanup: purges the deleted tenant's state from pbx-agent (cell-db rows and cache, SQLite sessions and
-- event/upload queue, local recordings, and live FreeSWITCH gateways) after the point of no return and before object storage
-- and database removal.
ALTER TABLE tenant_deletion_steps DROP CONSTRAINT tenant_deletion_steps_step_check;
ALTER TABLE tenant_deletion_steps
  ADD CONSTRAINT tenant_deletion_steps_step_check CHECK(step IN ('preflight','stop_access','unbind_relay','clean_telephony','commit','delete_cards','remove_storage','drop_database',
    'remove_filestore','remove_restore_copies','purge_local_backups','purge_offsite','remove_side_files','clean_registry_rows','finish','anonymise_contacts','reinstate'));
