# Odoo and API rules

Layer-specific rules for `odoo-addons/`, the `/api/v1` routes and Odoo test runs. The
architecture rules R1-R10, authorization and Git workflow are in `AGENTS.md`.

## Odoo addon and API rules

- Every Python file starts with `# Part of Odoo. See LICENSE file for full
  copyright and licensing details.` Addon manifests use `'license': 'LGPL-3'`,
  author `Tariq Alwalidi`, and a new addon starts at version `19.0.1.0.0` (later bumps follow
  `docs/migrations.md`). Do not add Enterprise dependencies; OCA dependencies only from the
  pinned repositories of `deploy/oca-addons.json` (owner decision 2026-10-18). Keep `ruff check odoo-addons` clean.
- Routes use `@http.route('/api/v1/...', type='json2', auth='user',
  methods=[...], readonly=<bool>)` and `@api_handler`. Errors use
  `{"code": "<snake_case>", "message": "<human>", "field"?: "<name>"}`
  with a real HTTP status: 403 `forbidden` or `transition_forbidden`, 404
  `not_found`, and 422 `invalid`. Never use `type='http'` for JSON or
  `auth='bearer'` for browser traffic. Never use `sudo()` to dodge an access
  error; fix the group or record rule.
  The public namespace `/api/v1/public/` is a documented exception (owner decision D3, 2026-10-28):
  routes for anonymous visitors, `auth='public'` and `save_session=False`, authorized by a
  per-document access token or a gateway signature, never by a session (the Nuxt proxy
  forwards them without cookies); gateway callbacks there may be `type='http'`. Each is
  listed with its reason in `tools/route_gate_allowlist.json`.
  The existing Inbox callbacks are a separate exception (owner decision 2026-11-10).
  `GET` and `POST` on `/api/v1/inbox/hooks/whatsapp` and `POST` on
  `/api/v1/inbox/hooks/tiktok` use `type='http'`, `auth='inbox_hook'` and `save_session=False`.
  WhatsApp `GET` checks the provider verification token. Both `POST` operations verify the
  provider signature. The callbacks run as the dedicated hook identity without session
  authentication. The allowlist records the reason for each callback.
  The integration namespace `/api/v1/integration/*` is a further exception (owner decision F, 2026-12-21):
  its routes use `auth='integration_key'` and `save_session=False`, run as a dedicated machine identity with
  its own ACLs and no `sudo()` path, and a scoped key may be bound to one record. Every refusal is the same
  404, each route is listed in `tools/route_gate_allowlist.json`, and the browser never calls it with a
  session. A publishable key (decision G) is the only browser caller, from another origin, with the key as a
  bearer token and no cookie, limited to the browser-safe scopes of its website's enabled components and the
  key's origin allowlist, with the site's human check on writes (reads have none).
- An application registers its capabilities by extending `liwan.access.service`
  through `super()`: `_liwan_capability_definitions` (with `owner` set to the
  addon, and `feature` naming the sub-feature its routes need when the key does not begin with it), `_liwan_permission_dependencies`
  (a permission is listed only while its own features and those of every permission it requires are readable), `_liwan_builtin_role_grants`, and when
  needed `_liwan_legacy_capability_keys`, `_liwan_record_company`,
  `_liwan_customer_actor_keys` and `_liwan_legacy_admin_roles`. An application that
  scopes permissions to its own records (PMO: `project`) registers that context kind in
  `_liwan_scope_kinds` (its contextual permissions and contextual roles) and decides them in
  `_liwan_contextual_capability` and `_liwan_contextual_role_held`; the foundation knows no
  kind by name, and a context kind is never assignable. Its data declares
  its groups, permission records and role, then calls
  `_liwan_configure_permission_dependencies` and `_liwan_repair_builtin_role_grants`.
  Moving an xml id between addons needs a `pre-` migration that renames the
  `ir_model_data` row.
- Serializers whitelist fields explicitly: shared shapes belong in
  `liwan_api/serializers`, PMO shapes in `liwan_pmo/serializers`, and HR shapes
  in `liwan_hr/serializers`. Never send a raw ORM `read()` result. Every write
  returns the full detail shape.
- Task state names on the wire are
  `in_progress | changes_requested | approved | waiting | done | cancelled`,
  mapped to Odoo `01_in_progress | 02_changes_requested | 03_approved |
  04_waiting_normal | 1_done | 1_canceled`. Write and approve capabilities
  and record-specific allowed actions decide transitions; do not infer them
  from a legacy role label.
- Plans («باقة») are what customers buy; bundles («حزمة», managed only in the LiwanOS vendor administration, `apps/vendor-admin`) are
  the app groups inside them. Every
  application of the release is installed in every shared-SaaS tenant, and a
  policy or compiled entitlement carries every key of every release application
  (closed: `false` / `0`; catalog `deploy/catalog/solutions/platform_v5.json`, `commercial-compiler/5`).
  `_liwan_validate_features` stays strict; operator scripts complete a target with
  `_liwan_close_unlisted_features`, and `liwan.tenant.profile._register_hook`
  registers a newly installed application's keys closed. Usage is collected per
  limit key; removing an application is not a downgrade below usage.
  Meetings, documents, operations and the AI assistant belong to the always-included
  platform base (catalog tier `core`, owner decision 2026-11-05), not to a bundle; their
  limits (`ai.messages.monthly`, `ai.tool_calls.per_run`) are platform limits every plan sets
  explicitly (`null` is unlimited). The `projects` tier is PMO only.
- Branding source of truth is `res.company`; `deploy/branding.json` seeds it.
  The public branding response is cached. The customer UI edits and sends only
  `primary_color`, and ignores stored secondary colour for rendering. The API
  retains optional `secondary_color` compatibility; it rejects identity fields
  and mixed identity/color requests before any write.
- PMO project management uses record-scoped `_liwan_can_manage` and checked
  private mutation helpers. Task writes, approvals, archive, dependency edits
  and attachment mutations preserve their dedicated capability/visibility gates.
- Elevated operations (`sudo()`, `with_user`, `env.su`): the single registry is
  `tools/arch_documented_sudo.json`, listed per file with a `count`, a `kind`
  (`acl_gap | own_design | temporary | public_entry | required`) and a `reason`. Do not copy its
  cases into prose; read the registry. Rule R7 in `AGENTS.md` is enforced by `tools/sudo_gate.py`
  (inside `npm test`): a site beyond its file's documented cases or the `tools/arch_baseline.json`
  count fails, every reason must name the elevating call and the blocking ACL or record rule, and a
  missing or unknown `kind` fails. With `--base` the gate also rejects a rise in the fixable total
  (`acl_gap` + `own_design` + `temporary`) and a fixable case relabelled non-fixable with its reason
  unchanged; diff review remains the human gate on whether the `kind` and the reason are true. An
  elevated read keeps the caller's authorization in front of it (for notifications, rows are
  first restricted to the current partner's inbox, and the owning application decides in the
  caller's ordinary environment what is still readable; meeting-only access must not reveal
  task/digest notifications). Never add a case to dodge an access error; fix the group or rule first.
- Project creation uses the existing route-backed `SharedActionModal` and one
  create request; core objectives and success criteria are independent of the
  charter. The charter editor remains a governance-only stepper, with the
  project type's optional steps and `draft | submitted | approved` states.
  Live company tool policies (`enabled | optional | disabled`) govern all
  current/new projects; only optional preferences are project-writable.
  DESIGN.md owns presentation. Enabling a tool does not implicitly require
  approval, and tool policies never bypass capabilities or entitlements.
- Task comments are one conversation per task family: `/tasks/{id}/timeline`
  returns the comments of the topmost readable ancestor and every readable
  descendant (each carries `task`), while tracking entries stay per task. The
  answer is one page of the list contract (`docs/api/pagination.md`), newest
  first; `kind=comment|tracking` keeps one branch alone, so `items` hold it and
  `total` counts it. A comment is stored on the task it was posted from.
  `POST .../comments` takes
  plain-text `body` plus optional `mentions` (user ids, the `/people`
  population) and `task_refs` (family task ids from `.../thread-tasks`); the
  server marks up only declared `@name` / `/task name` tokens present in the
  text. A mention sends one `mention` notification, only to a person who can
  read the task, and replaces that person's `comment` row.
- Task attachment uploads accept PDF, PNG, JPEG, text, DOCX and XLSX up to
  10 MiB decoded, with exact binary task linkage and ordinary attachment ACLs.
  The validator is `liwan_api/serializers/attachment.py`, shared by task,
  meeting and chat uploads; HR documents keep their own parser.
  Dependency edits require project management, same active project, positive
  unique IDs and no cycles. Restores require a readable active parent project.
- A new application starts from `python3 -B tools/new_app.py <app> --name-ar <ar>
  --name-en <en> [--route SLUG] [--dry-run]` and the `liwan-new-app` skill. It creates the
  application's own folders (addon, web pages/components, contracts namespace) from `tools/new_app_templates`,
  with the application's AI agent, one read tool and the access test inside the addon (registered in the
  `liwan_api` registries, no AI bridge). Outside those folders it edits exactly three registration files:
  `tools/arch_layers.json` (the application at rank 4 and its `web_apps` entry),
  `deploy/catalog/solutions/platform_v5.json`, the active release catalog that `tools/new_app.py::current_solution`
  resolves (an unsold tier with module `liwan_<app>` and feature `boolean:<app>.enabled`, put on sale when the application
  is released) and
  `packages/contracts/src/index.ts` (one export line). It then runs
  `python3 -B tools/catalog_check.py --sync-release-copies`, which rewrites the release module
  lists in `deploy/check_isolated.py`, `deploy/OPERATIONS.md`,
  `deploy/verification-checks.json`, `tools/liwan_cli/operator.py` and the other copies named in
  `RELEASE_COPIES` of `tools/catalog_check.py`. Nothing is written when any target exists or a check fails.
  It edits the active catalog file in place, also after that catalog was published: the catalog is versioned by the
  release tag that publishes it (`deploy/release/release.py::sync_catalog`, `release-` plus the tag), not by the number
  in the file name. An in-place edit has conditions at release time:
  [the catalog check in integration-rules.md](integration-rules.md#release-numbers). A managed dedicated target pins the
  catalog bytes in its descriptor (`release_ref.catalog_sha256`, resolved in `tools/liwan_cli/managed_runtime.py`), so an
  in-place edit makes its preflight, inspect and health operations refuse; settle this before a real dedicated customer is
  enrolled (today the adapter accepts only scratch databases and the production control plane runs in shared mode).
  The tree holds the current catalog alone (today
  `deploy/catalog/solutions/platform_v5.json`): the earlier pre-release catalogs were removed,
  not kept as parallel copies. A published catalog row pins the sha256 of the bytes it was
  imported from, so every file that may answer a pinned digest is listed in both
  `KNOWN_SOURCES` registries (`apps/control-plane/src/shared/catalog-source.ts` and
  `tools/liwan_cli/catalog_source.py`); a digest none of them carries is refused as
  `catalog_source_unavailable`.


## Odoo development

- Before any Odoo change, trace the real source in `/Users/tariq/code/odoo` and cite
  `file:line` for the behavior you rely on, instead of relying on memory of Odoo 18 or older.
- Runtime: Odoo **19.0**, read-only core `/Users/tariq/code/odoo`, custom addons
  in this checkout's `odoo-addons/`. `.claude/odoo.json` is machine-local and
  already gitignored; it pins `odoo_version`, `odoo_root`, `addons` (a JSON
  array), and `python`, deliberately without a live config or `dev_db`.
- Never run against named/live databases (including `odoo19`); use an explicitly
  isolated throwaway database and scratch-only config, data directory and logs.
  Odoo tests run only through the Check commands below or `npm run test:odoo`, never against a named or live database.
- Manifests: Odoo copyright header, `LGPL-3`, author `Tariq Alwalidi`,
  `category: Hidden`, `installable: True`, `application: False`; versions use
  `19.0.X.Y.Z` (the current numbers are in each manifest). Follow
  `docs/migrations.md` for schema/data version bumps and migrations.
- Declare real dependencies, read from each addon manifest (core uses `base` only;
  shared services such as `liwan_notify` and `liwan_directory` depend on `liwan_api` and stock
  modules and know no application; a bridge such as `liwan_meetings_pmo` is `auto_install` and
  depends on exactly its two sides, either two ranked LiwanOS modules or one ranked module and one stock
  module its `auto_install` names, as `liwan_api_account` does on `liwan_api` and `account`). Do not copy a
  dependency list into prose. Ranks are in
  `tools/arch_layers.json`. Preserve pillar direction:
  shared `liwan_api` and the shared services never import a pillar, and one
  application never imports another; only a bridge imports both. A bridge links two addons of the same layer, and
  an application reaches a foundation or shared-service addon from inside its own addon (R3 in `AGENTS.md` owns the rule).
- Keep `models/`, `security/`, `data/`, `tests/`; API pillars additionally use
  `controllers/` and whitelist-based `serializers/`; addons with user-facing strings have `i18n/`, and
  `migrations/` follow `docs/migrations.md`; `liwan_meetings` has `report/` (the meeting report moved there). Import Python modules through their `__init__.py` files;
  list every XML/CSV file in manifest `data` in the required dependency order.
- Every `/api/v1` route has `api_handler`, a feature gate and a capability gate:
  `@requires_capability('<key>', ..., match='all')` from `liwan_api/controllers/common.py`
  (403 `forbidden`; `match='any'` accepts one of the keys; decorator order is `route`,
  `api_handler`, `requires_feature`, `requires_capability`; it cannot grant a record-contextual
  capability), or a top-level `require_capability` call (or a refusing `if not has_capability`) in
  the handler or a helper it calls before it returns data. A route intentionally without a capability (own-account,
  recipient-owned rows, model-level checks) is listed with its reason in
  `tools/route_gate_allowlist.json`; `tools/route_gate_policy.py` (also run by
  `tools/test_route_gate_policy.py` in `npm test`) fails on any other route and on a
  `request.env[<non-constant>]`. The route to gate matrix (route-capabilities.json beside openapi.json in docs/api), generated by
  `tools/api_surface.py` (the branch that changes a route regenerates it), lists every operation's gate.
- New models use dotted `liwan.*` names and `LiwanOS*` classes; extend stock models
  with `_inherit`, not copies. Model files and local XML ids use snake_case
  (`permission_access_users_read`, `liwan_hr_document_company_rule`); qualify
  cross-addon ids. ACLs live in `security/ir.model.access.csv` (PMO also has
  suffixed ACL CSVs), with `access_*` ids and `model_<dots_as_underscores>` refs.
- Tests live in `tests/test_*.py`. First-party `tests/__init__.py` files call
  `import_all_tests(__name__)` from `liwan_core.testing`, so new test files are
  discovered automatically. The vendored OCA addon `base_tier_validation` is the
  sole exception allowed to import tests explicitly; `tools/test_addon_test_imports.py`
  enforces this boundary.
  Model tests use `TransactionCase`; HTTP tests use `LiwanApiCase(HttpCase)` via
  `LiwanHrCase` / `LiwanPmoCase`. Mirror existing `liwan` / `liwan_access` tags and
  `post_install`, `-at_install` selection where appropriate.
- Arabic: every addon with user-facing server strings ships `i18n/ar.po` (for example `liwan_hr`);
  an addon without such strings (for example `liwan_core`, most bridges) has no `i18n/` directory.
  Core capability data has explicit `name_ar` / `name_en` fields. Keep shipped
  PO filenames; make new UI strings extractable and update Arabic translations.
- Lint: `ruff check odoo-addons` uses root `ruff.toml` (upstream Odoo rules;
  imports: stdlib, third-party, `odoo`, `odoo.addons`). No pylint-odoo
  configuration exists; the optional local git hooks come from `npm run hooks:install`
  (`tools/hooks.py`). Do not introduce another convention.
- Authorized module tests. The normal local path is `npm run test:odoo` (`tools/odoo_test.py`): it
  clones a cached template database that has every release module installed, runs `-u` of the
  changed addons and their dependents, takes a free HTTP port from 8170-8199 and a unique
  `liwan_scratch_*` database per run, drops it afterwards, and queues through `tools/test_slot.py`.
  Options: `--addons a,b`, `--all`, `--base`, `--dry-run`, `--keep-db`, `--shards N`.
  `--shards N` (up to 4, default 1) splits the tests of the selected addons over N clones that run at
  the same time, each updating the full set and running only its own addons' tests; the run still
  holds one test slot. The runner's `-u` run sees a partial
  registry for low-rank `at_install` tests, so tests touching later modules are tagged
  `post_install` (see `docs/testing.md` section 1). The full fresh `-i` block under **Check commands**
  below is the release/CI-equivalent check; use it with `deploy/ci/odoo.sh` (the **odoo** stage, including its classification fixture; the
  **odoo-app-standalone** and **odoo-bridge** matrix stages run the same shape for every
  application alone and every bridge with its two sides (one LiwanOS side and one stock side included),
  see `docs/testing.md`),
  with the selected checkout's explicit addons path, `-i` modules,
  `--test-tags /<addon>` and `--stop-after-init`. Require a nonzero test count;
  preserve isolation/cleanup. These are documented commands, not run by setup.

## Check commands (Odoo scratch database)

This is the full fresh-install (`-i`) check, equivalent to the CI **odoo** stage; for ordinary
local work prefer `npm run test:odoo`. Run Odoo checks from `/Users/tariq/code/odoo` using a fresh
scratch database and the selected LiwanOS worktree's explicit addons path. For concurrent runs take the
database name and HTTP port from the worktree's git-ignored `.env.worktree`
(`NUXT_ODOO_DB`, `ODOO_HTTP_PORT`) instead of a shared fixed name and port; the block below shows
`liwan_scratch` and 8169 only as the single-run default. Use a scratch-only
config at `/absolute/path/to/scratch-only.conf`; do not use a live config whose
`data_dir` or `logfile` points inside the read-only Odoo checkout. Keep the
temporary data and logs outside that checkout, and remove the scratch database,
temporary data, logs, and scratch-only config after the check:

```sh
export PYTHONDONTWRITEBYTECODE=1
cd /Users/tariq/code/odoo
ODOO_ROOT=/Users/tariq/code/odoo
ODOO_PYTHON="$ODOO_ROOT/.venv/bin/python"
ODOO_CONF=/absolute/path/to/scratch-only.conf
WORKTREE=/absolute/path/to/liwan-worktree
# Pinned OCA addons (deploy/oca-addons.json): fetch once, shared by every worktree (docs/oca-addons.md).
(cd "$WORKTREE" && python3 -B tools/oca_addons.py fetch)
OCA_PATH="$(cd "$WORKTREE" && python3 -B tools/oca_addons.py path)"
SCRATCH_ROOT=$(mktemp -d)
mkdir -p "$SCRATCH_ROOT/data" "$SCRATCH_ROOT/logs"
export LIWAN_COMMERCIAL_CONFIG="$SCRATCH_ROOT/odoo-classification.json"
(cd "$WORKTREE" && python3 deploy/classification.py fixture --database liwan_scratch --mode saas --output "$LIWAN_COMMERCIAL_CONFIG")
# Set PGHOST, PGPORT, PGUSER, and PGPASSWORD in the environment as needed;
# never put a password on the command line.
PGHOST=${PGHOST:-127.0.0.1}; PGPORT=${PGPORT:-5432}; PGUSER=${PGUSER:-tariq}
# The release module list is derived from the catalog, as in deploy/ci/odoo.sh.
MODULES="$(cd "$WORKTREE" && python3 -B tools/catalog_check.py --release-modules)"
TAGS="/${MODULES//,/,/}"
"$ODOO_PYTHON" "$ODOO_ROOT/odoo-bin" -c "$ODOO_CONF" \
  --addons-path="$ODOO_ROOT/odoo/addons,$ODOO_ROOT/addons,$WORKTREE/odoo-addons,$OCA_PATH" \
  --db_host="$PGHOST" --db_port="$PGPORT" --db_user="$PGUSER" \
  -d liwan_scratch --db-filter='^liwan_scratch$' \
  --data-dir="$SCRATCH_ROOT/data" --logfile="$SCRATCH_ROOT/logs/odoo.log" \
  -i "$MODULES" --test-tags "$TAGS" \
  --http-port=8169 --workers=0 --max-cron-threads=0 --stop-after-init
```


## Account contact create (R9 exception)

The access-grant capability (`group_cap_access_users_grant`) holds no `res.partner` create ACL.
`liwan.access.service._liwan_create_invitee` (called by `_liwan_invite_account`, which holds the
`access.users.grant` check; the account has no password until its holder accepts the emailed invitation) creates the one
contact of a new account inside `protected_write.marked` with `PARTNER_CREATE_MARKER` set to the caller's uid, and the `odoo-addons/liwan_core/models/res_partner.py` override of the public
`check_access` passes only the `create` operation while that marker holds the current uid; every other
operation and every other caller keeps Odoo's ACLs and record rules. No Odoo method body is copied.
Regression evidence: `test_grant_capability_creates_a_contact_only_inside_the_account_create` in
`odoo-addons/liwan_api/tests/test_access_admin.py`. Do not widen the marker to other fields or callers.

## Shared database list (R9 exception)

Stock Odoo's `odoo.service.db.list_dbs` returns only the databases the connecting role owns. In the shared stack the
runtime role `odoo` must own none (`deploy/release/tenant_postgres.py`, `database_owner_rejected`: tenant databases belong
to the cluster admin role) and holds an explicit `CONNECT` grant instead, so stock Odoo would list nothing: no host selects
a database and no cron thread starts. The one allowed module-level replacement is therefore `list_dbs`, in
`odoo.service.db` and `odoo.service.server`, done by the `post_load` hook of the server-wide module
`odoo-addons/liwan_shared_dbselect`, and only when `LIWAN_TENANCY_MODE` is `shared`. It binds two lists. The HTTP list
(`odoo.service.db.list_dbs`) holds the databases on which the current role has an explicit `CONNECT` entry in
`pg_database.datacl`: a NULL ACL is not listed (no default right counts), PUBLIC grants do not count, a database the runtime
role itself owns is never listed (with or without an explicit entry), and templates, the `postgres` database and databases
that do not allow connections stay out. The cron list (`odoo.service.server.list_dbs`, read only by `cron_database_list`) is
the HTTP list minus every database that fails the schema gate, because one database whose tables lag the code kills Odoo's
cron worker (`IrCron._process_jobs` re-raises `ProgrammingError`) and stops the cron of every tenant behind it. The gate runs
one read-only `SELECT` on `ir_module_module` per database and passes it only when no module is in a `to ...` state and every
installed module's `latest_version` equals the manifest version of the running code (`get_manifest` and `adapt_version`; a
module without a manifest fails). Any error on a database excludes it for that cycle, never escapes, and is logged at WARNING
(database name and reason category only, no data) when the excluded set changes. That read-only `SELECT` is an
owner-approved R9 exception (2026-12-14); the module runs no other SQL on Odoo tables and no write. `deploy/odoo/upgrade_smoke.py`
runs the same gate (`schema_problem`) on the tenant database after an upgrade, so a release refuses a database the cron list
would skip. The release and `deploy/ci/upgrade.sh` therefore upgrade every installed module of a tenant (`-u base`, Odoo's own
"all"; `-i` keeps the release modules so new ones install), because stock and OCA modules are never dependents of a LiwanOS
module and a list-only `-u` would leave them behind. The cost is a longer maintenance window: every installed module is
reloaded per tenant. Host selection still goes through `dbfilter = ^%h$`. The module is not installable and is
named in `server_wide_modules = base,web,liwan_shared_dbselect` of the shared and restore configs (required by
`deploy/shared/validate_odoo_config.py`). No other monkey patch of Odoo is allowed.
That list carries no `rpc`: Odoo builds its database-free router from it alone, so stock `rpc` would serve `/xmlrpc`
and `/jsonrpc` to a request whose Host selects no database, before the `ir.http` guard exists. Nothing in LiwanOS calls
them (the app and the tools use `/web/session/authenticate` and `/api/v1`), and a database that has `rpc` installed still
answers the guard's bare 404. Regression evidence: `liwan_platform/tests/test_odoo_surface.py` and `deploy/shared/test_dbselect.py`. Do not widen the replacement to another function or mode.

## Managed document engine boundaries

`liwan_document_service` uses pinned, unmodified OCA DMS in attachment mode. Its business
policy lives on `liwan.document`; native groups do not grant a second document ACL.
Only the actual Odoo operator identity passes bootstrap/migration guards. An elevated
environment retaining a customer uid and `base.group_system` are insufficient.

The scoped `odoo-addons/liwan_document_service/models/ir_binary.py` override of `ir.binary._record_to_stream` is the
required R9 exception: Odoo's `_find_record` accepts a limited-field token and elevates
before ordinary ACL checks (in the read-only Odoo 19 checkout, `models/ir_binary.py` under `addons/base`, line 23). The source calls
this an extensible hook. The adapter checks the original actor, canonical attachment,
company, feature and archive policy before delegating streaming. Every document download
response is built by `attachment_response` in `odoo-addons/liwan_api/controllers/attachment_download.py`,
which sets the download filename and the private/no-store and nosniff headers. No Odoo method body is copied.
Regression evidence: `odoo-addons/liwan_documents/tests/test_document_downloads.py` exercises real limited-field tokens,
legacy tokens, unmanaged aliases, native portal routes, HEAD/Range, authorized reads
and archive revocation. `odoo-addons/liwan_documents/tests/test_dms_boundaries.py` covers raw ORM and warm caches.

OCA's public `filtered_domain` returns all elevated records. The managed file/directory
extensions filter its result by the owned document policy so core warm-cache ACL
checks and exports cannot bypass it; non-managed resources keep their base policy.
Public read/copy guards retain original actor checks. Do not add private native
`_search`, `check_access` or `_check_access` overrides or customer `sudo` here.

The attachment-mode create adapter fills existing DMS size/checksum metadata from the
same attachment because upstream removes content before its inverse runs. It neither
copies bytes nor claims quota. `liwan_platform` remains the sole quota writer through
`ir.attachment`. A company policy fence handles stale role snapshots; lock order is
company policy, document policy fence, document, tenant profile, then file/grant writes.
Metadata operations and upload share the company/fence/profile policy locks while
each aggregate retains an exclusive document lock. Storage quota claims take no
tenant profile lock; they go through the storage ledger in `liwan_platform`.
Public routes perform one protected operation per transaction; future
multi-operation transactions need an explicit lock-upgrade design and tests.
Independent cursor tests cover parallel different-document edits, stale writers,
role/grant/feature revocation and competing upload capacity.

Decision 2026-11-29: a holder of `documents.items.manage` may upload with `as_version=true`; the earlier same-name file is archived inside that upload without `documents.items.archive`. Standalone archive and restore still require `documents.items.archive`. The code path is `_liwan_upload` in `odoo-addons/liwan_document_service/models/document_file.py` (line 46) and the `dms.file` write guard in `odoo-addons/liwan_document_service/models/dms_file.py` (line 112).

Document/native rules embed the owned permission SQL subquery. The existing owned
`_filtered_access` and read guard batch candidate checks; serializers batch page
permissions and registered provider labels. Never introduce a long-lived permission
result cache. Pinned OCA still discovers inherited candidates with `array_agg` and
materializes IDs on cold native rule construction; this upstream O(n) boundary is
not removed by the adapter optimization.

Document detail contains summary plus body. Files use the bounded collection
`GET /api/v1/documents/<id>/files` (default 50, maximum 200), returning
`items`, `total`, `revision`. UI requests pin the observed positive `revision`;
a mismatched revision returns 409 and restarts traversal after refreshing detail.
Mutation responses retain the complete current detail shape and invalidate file
pages. Metadata context/tag lookups search and page in the provider's normal
company/ACL environment, retaining selected values outside the current page.

## Company-scoped native ACL fence (branch policy)

`liwan_core.models.ir_rule.IrRule._compute_domain` extends Odoo 19's native
`ir.rule._compute_domain` (upstream `/Users/tariq/code/odoo/odoo/addons/base/models/ir_rule.py:141`) with
an uncached company/operation fence. Stock ACL groups are global; LiwanOS grants
are company-scoped. The fence uses the native ACL group expression from
`ir.model.access._get_access_groups` and the groups of the actor's effective
company grants; it never promotes global group membership into a branch grant.
It is ANDed after the native cached domain so a revoked delegation or inherited
role is rechecked for searches, direct reads/writes and exports. Identity/access
metadata retain their protected service checks to avoid recursive authorization;
trusted transaction markers are never accepted from client context.
Regression evidence: `liwan_core/tests/test_branch_access.py`,
`liwan_api/tests/test_branch_access.py` and
`liwan_finance/tests/test_finance_branch_access.py` cover membership-only denial,
read-only delegation, operation gates, inheritance/revocation, ordinary ORM,
exports/attachment targets and real finance HTTP requests. No stock source or
ACL is weakened and no new elevated access is introduced.

### Native identity reference reads (branch fence exception)

The branch `ir.rule._compute_domain` extension preserves Odoo 19's native
`res.partner` **read** exception for `partner_share=False` (internal-user identities).
Source: `/Users/tariq/code/odoo/odoo/addons/base/security/base_security.xml:12-19`
explains why these references remain visible across companies; `/Users/tariq/code/odoo/odoo/addons/base/models/res_partner.py:443-448`
computes the flag from internal users. The exception remains ANDed with the original native
domain and native ACLs. It does not cover ordinary business contacts, writes, creates or
unlinks. The supported `ir.attachment._inaccessible_comodel_records` target-check hook
(upstream `/Users/tariq/code/odoo/odoo/addons/base/models/ir_attachment.py:591-617`) explicitly suppresses this read exception
while checking files, so visible identity references do not authorize foreign files.
Focused regressions cover foreign internal authors, ordinary foreign contacts, native
private identity rules, writes/unlinks and linked attachment denial.

Native `_compute_domain` recursively embeds `_inherits` parent rules inside its ormcache
(upstream `/Users/tariq/code/odoo/odoo/addons/base/models/ir_rule.py:141-152`). A trusted cursor marker keeps every recursive
native computation native-only. Fresh company/operation fences for the outer model and its
stored delegated parents are applied **after** that cache, including parent ACL projections.
Identity metadata such as `res.users` intentionally keeps only native inherited rules
for ordinary identity references; attachment target checks retain the fresh user/partner
fences instead. Protected account creation may reuse a validated current-company employee contact without
granting general business-contact create rights. Tests retain foreign-contact and ordinary
contact-create denial. This prevents native child caches from retaining revoked branch grants.

The optimized native attachment search also invokes `comodel._search` directly when the
`res_model` domain names at most five models (upstream
`/Users/tariq/code/odoo/odoo/addons/base/models/ir_attachment.py:650-677`). The narrow
`ir.attachment._search` wrapper forwards the original domain, pagination and native access
flags under the same target-check context, preserving native search while suppressing the
identity-reference exception. Regression checks include direct reads, exact-target searches
and counts for private files linked to both partner and user identities.


The HR extension of `_liwan_fresh_company_domain` adds a read-only staff/own-employee
fence for `hr.leave` and `hr.leave.allocation` after the native rule cache. Approve/manage
capabilities are checked in each already scoped owning company. The existing read-only
payroll engine grant (`hr_payroll_rules.xml:162-178`) is preserved only where the actual
`hr.payroll.read` capability is held. A parent's globally unioned native staff group
cannot reveal another branch employee's leave; own requests and actual branch staff
remain readable. The allocation owner is stored `employee_company_id`, related to the
employee company (upstream `/Users/tariq/code/odoo/addons/hr_holidays/models/hr_leave_allocation.py:74-77`);
its fresh read fence also intersects the model ACL/company scope so own employee identity
cannot authorize a foreign allocation. Warm inherited grants are rechecked after opt-out. Employee/version
readers likewise filter exact capability companies, and API contract/access fields use
the employee's owning-company capability rather than the parent capability.

Capability-group synchronization reads stored memberships through
`res.users.with_context(active_test=False).company_ids`, replacing its former stock
membership-table SELECT. This preserves archived memberships without using the active-only
`_get_company_ids()` result. Inverse `res.company.user_ids` changes invalidate the native
registry company cache (matching upstream
`/Users/tariq/code/odoo/odoo/addons/base/models/res_users.py:638-643`) and the transaction
branch memo. Focused tests retain archived memberships/reactivation and revoke warmed
branch/home scopes after inverse removal.

Branch authorization itself uses stored active memberships in the rollback-cleared
transaction memo, rather than native process-cached `_get_company_ids` (upstream
`/Users/tariq/code/odoo/odoo/addons/base/models/res_users.py:725-729`). A grant computed
inside a savepoint must disappear after rollback. The helper intersects actor/target
memberships for ordinary callers and reads native identity/company metadata in a separate
empty-company context with only the attachment target marker suppressed; the service's
policy root and operation scope stay unchanged. Cold users-target file denial is tested.
Inverse membership changes also reset cached environment properties, matching native
`res.users.write(company_ids)` at `/Users/tariq/code/odoo/odoo/addons/base/models/res_users.py:625-632`.

### Branch policy self-grant guard

The branch policy writers and the membership route apply the tenant's self-grant
policy, which the assignment paths already applied. `_liwan_assert_branch_policy_self_grant` in
`liwan_core/models/access_branch.py` runs from `_liwan_write_branch_policy` (the
policy route and every preset) and from `_liwan_set_branch_strict` when a strict
scope is removed. Under the policy lock and before any write it compares the
acting user's effective capability keys in each descendant membership, before
and after the whole proposed state (mode, every branch rule and the strict
scopes). A key that would become effective outside the System Administrator and
Employee baseline raises the existing `self_grant_restricted` error, shared with
the assignment paths (`_liwan_raise_self_grant` in
`liwan_core/models/access_service.py`): 403, field `assignments`, `details` with
sorted `roles` and `permissions` and, from a branch policy refusal, `branch` as
`{id, name}` of the first refused branch, which the Arabic message also names.
`roles` lists the role keys among the actor's assignment and inherited grants in
that branch which grant a refused key, and is empty when none does. The
assignment paths pass no branch and return no `branch` key; the membership route
passes the receiving company. No rule, mode, strict row, policy version or audit
event is written.

The proposed state is read through a server-only projection frame on the cursor
(`_liwan_project_branch_policy`) that lends its grants to no live capability or
scope memo: `_liwan_branch_cache` returns the frame's own memo inside it.
Inheritance keeps one query path (`_liwan_inherited_grants`) for the live policy
and the projection, and a branch the request omits keeps its stored rule. When
the tenant root is not the current company, its row is locked and re-read before
its policy is used, and a concurrent change answers a concurrency error. No new
`sudo()`: the policy values keep their documented read.

The membership route applies the same rule to the whole change. When the caller
adds their own account, `_liwan_add_membership` in
`liwan_core/models/access_membership.py` (behind
`POST /api/v1/admin/memberships`) reads the caller's effective keys in the
receiving company, then opens a savepoint and takes these steps in order: link
the company, clear the branch cache, write the submitted roles, read the keys
again and compare (`_liwan_membership_assert_self_grant`), link the employee and
bump the policy version. The audit entry is written after the savepoint. Writing
new role rows already bumps the receiving company's policy version through the
assignment create, so a refusal takes back the company link, the role rows and
that version bump with the savepoint, and writes no audit entry.

The two reads differ on purpose. The read before the change is gated
(`_liwan_effective_capability_keys`, the helper in
`liwan_core/models/access_branch.py` that the branch policy guard also uses): it
counts a company's keys only while the live policy allows the caller there, so a
dormant assignment row cannot count as already held. The read after the change is
the live composition (`_liwan_capability_keys`): the submitted assignment's keys
in every mode, `isolated` included, inherited keys only in an allowed inheriting
branch, and the strict scopes applied. A gated second read would be empty in an
isolated branch and let a submitted elevating role through. A key gained beyond
the baseline raises the same error with `branch` as `{id, name}` of the
receiving company, for a submitted role as for an inherited one. Before this the
caller was compared on the roles named in the request only, so with no role
nothing was compared and the stored branch policy could give them a root role in
that branch.

Allowed there: adding another account, and a self-add that gives the caller
nothing new in that company (an `isolated` or `delegated` branch, which
inherits nothing, a rule for a role they do not hold at the root, a strict scope
that filters the gain), besides
a superuser environment and the `allowed` policy. `_liwan_assert_self_grant` in
`liwan_core/models/access_service.py` takes optional `branch` and `elevated`
arguments for this route: the branch names the refused company, and `elevated` is
the gain the membership path already computed, so the named roles and the refused
keys come from one set. Its other callers pass neither.

Each strict scope declares, through `_liwan_branch_strict_capabilities`, the read and write
capability its owning addon requires: `finance.setup.read`/`finance.setup.manage`
from `liwan_finance`, `hr.employees.manage` for the HR scope and
`hr.payroll.read`/`hr.payroll.config` for payroll from `liwan_hr`. The service
checks that key in the company whose policy it is, the working company, before a
scope is read or switched: before the lock, any write, the version bump and the
audit. A grant held only in a branch never authorizes its parent's switch, and a
scope no application declares keeps the access-administration requirement
(`_liwan_require_branch_admin`).

A scope is off until the company switches it on, unless its owning addon returns it
from `_liwan_branch_strict_default_scopes`: then it is on while the company has made
no choice. Today only `liwan_healthcare` declares one, `healthcare_records`, so an
inheritance rule or preset written by an access administrator carries no clinical
content into a branch until a holder of `healthcare.settings.manage` opens it. A default that is not a registered scope raises
`strict_default_scope_invalid`. A row of `liwan.access.branch.strict` is the
company's explicit choice (`enabled`, on or off) and is updated in place, never
deleted; read the scopes in effect through `_liwan_branch_strict_enabled`, not from
the rows. Changing or removing a declared default needs a migration that first writes
an explicit row for every existing company without one, because such a company follows
the default silently. The routes keep their own gate, and the raw ORM
markers on `liwan.access.branch.rule` and `liwan.access.branch.strict` are
unchanged, as is the policy's wire shape apart from the refusal's `branch` detail.

Regression evidence: `liwan_core/tests/test_branch_access.py` and
`liwan_api/tests/test_branch_access.py` cover the refused direct inheritance rule,
the refused omitted stored rule, a preset refused for every branch when one branch
self-grants, reopening an isolated branch with a dormant assignment, the kept
cases (keys already effective, a role not held at the root, a branch without a
dormant grant, a root membership granting another user a sensitive role) and the
exemptions (superuser environment, `allowed` policy).
`liwan_core/tests/test_branch_strict.py`, `liwan_hr/tests/test_branch_strictness.py`
and `liwan_finance/tests/test_branch_strictness.py` cover removing a strict scope
(refused when it restores the acting user's inheritance; allowed when the key is
already effective, the policy is `allowed` or the actor is not a member) and adding
one (`liwan_core` also covers the declared default and the explicit choice over it),
and the same three files cover the branch-only refusals from a session
working in the parent. That case lives in `liwan_hr/tests/test_branch_strictness.py`,
because a `liwan_core` test names no application scope and CI's foundation-alone
stage would go red: the writer itself checks the scope's write capability in the
policy company, so a holder granted only in the branch raises `AccessError` with
code `forbidden` and the strict row and the policy version stay unchanged. The HR,
payroll and Finance GET and PATCH routes answer 403 `forbidden` with no `enabled`
in the body; each PATCH case also asserts the stored row and the policy version
unchanged, `liwan_hr` the actor's effective capabilities too and `liwan_finance`
the companies in scope, while a GET case asserts the refusal only.
The self-grant refusals of the policy route and the presets assert the unchanged
mode, rules, policy version and audit count and `details.branch` as the `{id, name}`
of the refused branch, read from the raised rule in the `liwan_core` files and on
the JSON body in the three API files (`liwan_api` and `liwan_hr` compare the whole
`details`). The strict-scope removal refusals assert `self_grant_restricted` with
sorted `roles` and `permissions` and `details.branch`, and that the stored row
survives: the `liwan_core` case also compares the policy version and the audit
count before and after, and the `liwan_hr` helper re-reads the switch as enabled.
For the membership route, `liwan_hr/tests/test_membership_self_grant.py` covers
the refused self-add with no submitted role under an inherited branch and the
refused self-add with an elevating role into an isolated branch (each refusal
carries `details.branch`, and the company link, the assignment rows, the audit
count and both policy versions are unchanged) and the allowed cases: a self-add
with no submitted role to a delegated and to an isolated branch, a rule for a
role the caller does not hold at the root, a strict scope that filters the gain,
another account, the `allowed` policy and a superuser environment. The class lives in the `liwan_hr` package
because it reads HR roles and the payroll strict scope: an application's refs
cannot be read from a foundation test, and the `odoo-app-standalone` stage runs
the `liwan_core` tests with `liwan_api` installed alone, where those refs do not
exist. `liwan_api/tests/test_company_membership.py` compares the whole
`details`, `branch` included, for a submitted role refused on the route.
On the web, `apps/web/app/components/access/branches/__tests__/BranchCards.test.ts`
mounts the policy, preset and strictness cards: a refused save shows the
localized text naming the branch in Arabic and in English on all three and never
the server's message, the nameless text when `details.branch` is absent, and
another refusal keeps its own message.
`apps/web/app/utils/__tests__/accessErrors.test.ts` covers the helper's nameless
text and that `accessSaveError` keeps the status, code and field.
`apps/web/app/components/access/__tests__/memberAddForm.test.ts` mounts the
member-add form (`apps/web/app/components/access/users/MemberAddForm.vue`) for
both texts of its self-grant refusal: the localized text naming `details.branch`
and never the server's message, and the nameless text for a refusal that carries
no `branch`. Only the self-grant refusal of that route carries `details.branch`;
its invalid and conflict answers carry none. The form maps the refusal through
`membershipErrorMessage`. The assignment paths return no `branch`, so their
surfaces keep the nameless text.
Operator behaviour and the remaining limits are in the
[branch access policy design](../superpowers/specs/2026-10-22-branch-access-policy-design.md).
