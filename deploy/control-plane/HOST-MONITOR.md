# Host monitoring database grants

Run grants only against databases owned by the selected [host role](../../docs/operations/environment-bringup.md#liwan-topology).
Primary CP monitoring belongs to ARM's protected CP services; customer database probes belong to production x86 and test
probes to isolated staging. A monitor receives only its role's scoped credentials, never cross-host administrative access.
Host health alone does not prove encrypted Riyadh backups or recovery of DB/files/config; record artifact freshness and
restore evidence separately. These grants do not implement the approved control/executor split.

`host_monitor_grants.py` is an operator action for the existing dedicated
`liwan_host_monitor` login on PostgreSQL 16. It supports the fixed probes in
`deploy/alerts.py` without changing them. It never provisions a login or password,
changes another role or PUBLIC, grants tenant-table writes, or touches business rows.

The committed grants are CONNECT on `postgres` and the
enabled, non-retired published workspace databases, USAGE on `public` and (when present) `liwan_ai`,
and SELECT on these exact columns. The monitor is a member of no role:

| Relation | Columns |
| --- | --- |
| `public.ir_cron` | `active`, `nextcall`, `first_failure_date` |
| `public.liwan_tenant_export` | `state`, `write_date` |
| `liwan_ai.ai_knowledge_queue` (optional) | `created_at` |
| `public.payment_transaction` (optional) | `provider_id`, `operation`, `source_transaction_id`, `provider_reference`, `state`, `create_date` |
| `public.payment_provider` (required when transactions exist) | `id`, `code` |
| `public.liwan_login_code_alert` (once the workspace holds `purpose`) | `day`, `purpose`, `level` |

These column grants permit reading those operational values, not only their
aggregates. The connection probe counts sessions from columns every role may
read, so it needs no membership; parallel workers are counted too.
No SELECT on another column, table, sequence or default privilege is granted.
There is no future-table grant. Re-run after registry/schema changes, and once
after a release on a host provisioned with an earlier helper (step 1 below).

A workspace not yet upgraded to `liwan_core` 19.0.1.28.0 has the SMS budget alert
table without `purpose` and `level`. The helper skips that table there and still
grants every other workspace. Its `sms_budget_high` checks report `check_failed`,
never a clean result, until it is upgraded and the helper is run again.

The runtime roles `odoo` and `liwan_ai` own the probed tables. The probe session
refuses a view or a row policy in place of a table and resolves functions and
operators in `pg_catalog` only, but no session option stops an expression in an index or in
extended statistics, or an owner-defined cast of a column type: that code still
runs as the monitor. This residual risk is accepted because the monitor holds
only the columns above, so such code can read those operational values of the
same workspace, and no query text of another role's session. Never give the
monitor `pg_read_all_stats` or another membership: that code would inherit it.
The table owner can also falsify its own counts.

The helper removes only the dedicated monitor's obsolete `pg_monitor`,
`pg_read_all_data` and `pg_read_all_stats` memberships, and refuses the change if
one granted by another role remains. It refuses unexpected memberships/ownership,
a non-inheriting monitor login, user-table/column ACLs through PUBLIC,
unexpected direct table/column grants, user security-definer functions executable
by the monitor, effective workspace CREATE/schema CREATE or explicit monitor TEMP, RLS/views in the
probe relations, missing required columns, and effective CONNECT to any
database other than built-in template0/template1 outside `postgres` and the published registry. It preserves
all other existing grants. A refusal requires inspecting the named condition;
do not remove PUBLIC or another role's privileges merely to pass this helper.
Existing TEMP through PUBLIC is preserved on maintenance and workspace databases;
it permits temporary session objects. Any explicit TEMP grant to the monitor is
refused. The helper sets only this monitor's role defaults to
`default_transaction_read_only=on` and `search_path=pg_catalog`. The monitor
can override those session defaults; tenant business-table ACLs enforce the tested
table-read and table-write boundary.

This is not a guarantee against every persistent write. PostgreSQL 16's default
built-in large-object function privileges allow an ordinary login to create and
read its own private persistent large objects after overriding the read-only
default. The gate does not remove that built-in capability or audit every
built-in privilege. It does not establish access to existing tenant business
records. PUBLIC and unrelated roles remain unchanged. Built-in template databases
are not treated as workspace databases.

## Staging operator procedure

1. Independently review the helper and run its isolated exercise below. Use the
   approved checkout; do not replace the deployed release or its probe scripts.
   The helper and the installed `deploy/alerts.py` must come from the same
   release. Serve the release first, then run that release's helper once on every
   host that was provisioned with an earlier helper. Until then the monitor keeps
   `pg_read_all_stats` and no check reports it. An older `alerts.py` needs the
   membership and the search path this helper removes: most of its checks then
   report `check_failed`, but its checkout check finds no payment table and reports
   nothing. After a rollback, repeat this procedure with the older release's helper.
   A helper without the SMS budget grant refuses that column ACL as unexpected:
   first revoke `SELECT (day, purpose, level)` on `public.liwan_login_code_alert`
   from `liwan_host_monitor` in each workspace that still holds those columns
   (only `day` where the rollback removed the other two).
2. Freeze workspace provisioning/retirement and schema changes for this operation;
   capture the published registry and database/role ACLs in the private operator
   evidence location. Verify the snapshot belongs to this staging PostgreSQL
   cluster. The helper intentionally accepts no arbitrary database argument and
   uses the existing trusted registry resolver. Disabled and retired workspaces, demos and templates receive no new grants.
3. In the staging host's administrator shell, set `PGHOST`, `PGPORT`, `PGUSER` and
   `PGPASSFILE` for that cluster's bootstrap administrator; use an existing private
   pgpass file. Never put a password in an argument or repository file.
4. Check first (all trial GRANTs roll back):

   ```sh
   python3 -B deploy/control-plane/host_monitor_grants.py --registry /srv/liwan-staging/state/registry/registry.json
   ```

5. After a clean check and the authorized staging approval, repeat with `--apply`.
   Every workspace is checked before the first committed change. Each database
   batch commits independently; PostgreSQL cannot make cross-database grants one
   atomic transaction. A concurrent DDL/ACL change or lost connection can leave a
   partial narrow application. Keep the freeze, inspect the failure, and repeat
   only after fixing its actual cause. Successful repetition is idempotent.
6. Compare ACL evidence, then run the installed host-checks unit once with its
   existing monitor pgpass/environment. Confirm every registered workspace probe
   succeeds, unrelated tenant business-table/column reads and tenant table writes
   remain denied, and no unknown
   database gained CONNECT. Observe the timer's following run before unfreezing.
   Report staging evidence separately from local test success. Production is
   outside this action's authorization.

## Isolated exercise

```sh
LC_ALL=C LIWAN_TEST_PG_BIN=/opt/homebrew/opt/postgresql@16/bin python3 -B -m unittest deploy/control-plane/test_host_monitor_grants.py
python3 -B -m unittest deploy.test_host_checks deploy.test_alerts
```

The first test initializes its own temporary PG16 data directory, random loopback
port and private socket, then stops/removes only that cluster. It executes the
production probe SQL against synthetic tables, verifies check-only rollback,
idempotence and privilege denials, preserves an unrelated role's grant, supports
absent optional modules, and refuses partial modules, PUBLIC data grants,
unregistered CONNECT and unexpected memberships. It also plants code as the table
owners and proves that the probe refuses it, does not use it, or, for an index
expression, that the code sees no query of another role. The normal unit run skips this
exercise unless `LIWAN_TEST_PG_BIN` is supplied, as CI does. Never point it at a shared DB.

The existing host-checks loop currently also probes disabled non-retired bindings; this helper intentionally grants only enabled non-retired workspaces under the bounded owner instruction. It does not change that runtime loop or silently grant access to closed workspaces. A genuinely disabled workspace can therefore still report a monitoring permission failure, which is a separate runtime scope decision.
