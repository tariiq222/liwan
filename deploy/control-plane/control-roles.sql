-- The control database's roles (database audit 01). Run by ensure-roles.sh as the bootstrap superuser, in database `postgres`,
-- before every migration; safe to repeat. Roles are cluster objects, so this file touches no database content.
--
--   liwan_control_owner   owns the database and every object in `public`; used only by control-migrate and the restore session.
--   liwan_control_app     what control-api, control-worker, liwan-shared-worker and control-admin connect as: login, owns nothing.
--   liwan_control_health  what the host alert timer reads service_health_states with. NOLOGIN here: the operator gives it a
--                         password and LOGIN once (docs/operations/environment-bringup.md A6.3); this file never resets that.
--
-- No role is a superuser, creates databases or roles, replicates or bypasses row security, and none belongs to another role.
-- The passwords arrive as the psql variables `owner_password` and `app_password`, set by ensure-roles.sh on standard input:
-- never on a command line.
SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'liwan_control_owner') AS owner_exists \gset
\if :owner_exists
  ALTER ROLE liwan_control_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS PASSWORD
    :'owner_password';
\else
  CREATE ROLE liwan_control_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS PASSWORD
    :'owner_password';
\endif
SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'liwan_control_app') AS app_exists \gset
\if :app_exists
  ALTER ROLE liwan_control_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS PASSWORD
    :'app_password';
\else
  CREATE ROLE liwan_control_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS PASSWORD
    :'app_password';
\endif
SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'liwan_control_health') AS health_exists \gset
\if :health_exists
  ALTER ROLE liwan_control_health NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
\else
  CREATE ROLE liwan_control_health NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
\endif

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.member
             WHERE r.rolname IN ('liwan_control_owner', 'liwan_control_app', 'liwan_control_health')) THEN
    RAISE EXCEPTION 'a control database role belongs to another role: it must be a member of nothing';
  END IF;
END
$$;
