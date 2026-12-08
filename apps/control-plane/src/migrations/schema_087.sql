-- Runtime grants (database audit 01). The API, the workers and the admin CLI connect as `liwan_control_app`, a role that owns
-- nothing: it reads and writes rows and cannot create, alter or drop a table, disable a trigger, replace a guard function or
-- write `schema_migrations`. The roles are cluster objects created beforehand (deploy/control-plane/control-roles.sql, run by
-- ensure-roles.sh); this file runs as the role that owns the database (control-migrate) and records the same ACL in every
-- database the migrations build, test, rehearsed and served alike.
--
-- Not granted on purpose: TRUNCATE (it skips row triggers), REFERENCES and TRIGGER. `schema_migrations` is read-only for the
-- app: a service that could write it could forge the version a start-up gate trusts.
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO liwan_control_app, liwan_control_health;

-- Tables and sequences that exist now ...
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO liwan_control_app;
REVOKE INSERT, UPDATE, DELETE ON schema_migrations FROM liwan_control_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO liwan_control_app;

-- ... and the functions: PostgreSQL grants EXECUTE to PUBLIC on every new function, so that is revoked here and, globally, for
-- the functions this role creates later (a default privilege confined to one schema cannot remove a PUBLIC default). The app
-- gets EXECUTE explicitly; the host alert timer's role gets the one function it reads (docs/operations/environment-bringup.md A6.3).
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO liwan_control_app;
GRANT EXECUTE ON FUNCTION service_health_states(timestamptz) TO liwan_control_health;

-- Objects that later migrations create get the same grants, without each migration repeating them.
ALTER DEFAULT PRIVILEGES REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO liwan_control_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE ON SEQUENCES TO liwan_control_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT EXECUTE ON FUNCTIONS TO liwan_control_app;
