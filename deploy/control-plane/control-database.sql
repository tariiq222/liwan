-- Hands one control database to its owner role (database audit 01). Run by ensure-roles.sh as the bootstrap superuser, inside the
-- database itself, after control-roles.sql and before every migration; safe to repeat. On a database that predates the roles (the
-- bootstrap superuser owns everything) this is the whole conversion: it moves ownership and changes no data, so the build that
-- still serves as the superuser keeps working. The grants themselves come with the runtime grants migration, run by control-migrate.
--
-- A catalog loop moves every relation and routine of `public`, because REASSIGN OWNED refuses the bootstrap role. It ends with
-- assertions, so a database that is not wholly the owner's fails here and not later as `permission denied`. A short lock_timeout
-- makes it fail, and the release retry, instead of queueing behind a long transaction of the build still serving.
SET lock_timeout = '10s';
SET search_path = pg_catalog;

DO $$
BEGIN
  EXECUTE format('ALTER DATABASE %I OWNER TO liwan_control_owner', current_database());
  EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database());
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO liwan_control_app, liwan_control_health', current_database());
END
$$;

ALTER SCHEMA public OWNER TO liwan_control_owner;

DO $$
DECLARE item record;
BEGIN
  -- Tables, views and materialized views first: ALTER TABLE ... OWNER also moves the sequences a column owns.
  FOR item IN
    SELECT format('ALTER %s %I.%I OWNER TO liwan_control_owner',
                  CASE c.relkind WHEN 'v' THEN 'VIEW' WHEN 'm' THEN 'MATERIALIZED VIEW' WHEN 'f' THEN 'FOREIGN TABLE' ELSE 'TABLE' END,
                  n.nspname, c.relname) AS statement
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'f') AND c.relowner <> 'liwan_control_owner'::regrole
  LOOP EXECUTE item.statement; END LOOP;
  -- A sequence that no column owns.
  FOR item IN
    SELECT format('ALTER SEQUENCE %I.%I OWNER TO liwan_control_owner', n.nspname, c.relname) AS statement
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'public' AND c.relkind = 'S' AND c.relowner <> 'liwan_control_owner'::regrole
       AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid AND d.deptype IN ('a', 'i'))
  LOOP EXECUTE item.statement; END LOOP;
  FOR item IN
    SELECT format('ALTER ROUTINE %s OWNER TO liwan_control_owner', p.oid::regprocedure) AS statement
      FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
     WHERE n.nspname = 'public' AND p.proowner <> 'liwan_control_owner'::regrole
  LOOP EXECUTE item.statement; END LOOP;
END
$$;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S') AND c.relowner <> 'liwan_control_owner'::regrole)
     OR EXISTS (SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
                WHERE n.nspname = 'public' AND p.proowner <> 'liwan_control_owner'::regrole) THEN
    RAISE EXCEPTION 'an object in public is not owned by liwan_control_owner';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_shdepend s WHERE s.deptype = 'o' AND s.dbid = (SELECT oid FROM pg_database WHERE datname = current_database())
             AND s.refobjid IN ('liwan_control_app'::regrole, 'liwan_control_health'::regrole)) THEN
    RAISE EXCEPTION 'the runtime or health role owns an object: it must own nothing';
  END IF;
END
$$;
