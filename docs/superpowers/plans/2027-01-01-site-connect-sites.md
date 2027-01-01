# Site connection foundation (PR2) Implementation Plan

> **For agentic workers:** Use the subagent-driven-development skill, task by task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give each customer website one site record with one publishable key, whose enabled components decide what the key may do, and move the CRM lead form onto it with the existing keys kept alive.

**Architecture:** `liwan_integrations_sa` owns `liwan.integration.site`, its component rows, the site key, the read and write budgets and one write guard. The site's component rows are the only source of a site key's scopes (its `scopes` column is NULL), so a component is switched without touching the key. Applications describe their components in a registry and add their per-site fields to the site by `_inherit`; CRM adds named forms that map to intakes. Contracts, server and UI land in one PR.

**Tech Stack:** Odoo 19 Community (Python, PostgreSQL), zod in `packages/contracts`, Nuxt 4 + Nuxt UI + `@tanstack/vue-query` in `apps/web`, vitest, Storybook.

**Spec:** `docs/superpowers/specs/2027-01-01-site-connection-foundation-design.md`. The spec is binding.

Prefixes: S = `odoo-addons/liwan_integrations_sa`, C = `odoo-addons/liwan_crm`, W = `apps/web`. This plan starts from a branch that already contains PR1 (`docs/superpowers/plans/2027-01-01-site-connect-turnstile-move.md`): S at `19.0.1.7.0`, C at `19.0.1.16.0`, `verify_human` in `S/controllers/human_check.py`.

## Global Constraints

- Four checks (spec section 6):
  1. Options as settings: per company, which sites exist, their domains (on the key), enabled components, human-check connection, visitor limit (1-60, default 5); per application, its per-site fields (CRM: forms). Structured fields only; default closed (no site, nothing enabled); editor `integrations.manage`, plus the component's `manage_capability`; no effect on existing data but the lead-form move.
  2. Links: S (rank 3) owns sites, keys, budgets and the guard. Each application (rank 4) registers scopes, components and per-site fields in its own addon. No application import, no bridge, no application component in the integrations pages (R3).
  3. Base and modules: sub-feature `integrations.sites` (parent `integrations.enabled`, owner `liwan_integrations_sa`), checked by every site settings route and by publishable-key auth, hidden in the UI when off. Each component also needs its application's feature. Not priced apart.
  4. Architecture: every file has one owner (tasks below). The intake-bound browser path is replaced, not kept. The next component is a registry entry, fields and a route in its application, with no edit to S.
- Versions: S `19.0.1.7.0` -> `19.0.1.8.0` (`migrations/19.0.1.8.0/`: `pre-bucket-budget.py`, `post-grant-sites-feature.py`, `end-publishable-keys-site-bound.py`). C `19.0.1.16.0` -> `19.0.1.17.0` (`migrations/19.0.1.17.0/`: `pre-intake-bucket-kind.py`, `post-sites-from-web-forms.py`). Every script starts with `if not version: return`, is idempotent and raises on an ambiguous state.
- Exact values: visitor write limit default 5, max 60; key write limit default 60, max 600; write visitor rows 50 a minute; read visitor limit 120; read key limit 600; read visitor rows 200; a count stops at its limit + 1; origins 1 to 20 per key; form name `^[a-z][a-z0-9_-]{0,31}$`, default `default`; read answers `Cache-Control: private, max-age=60`, `Vary: Origin, Authorization`; refusals and 429s `Cache-Control: no-store`.
- Names: models `liwan.integration.site`, `liwan.integration.site.component`, `liwan.crm.site.form`; component key `crm.lead_form`; feature `integrations.sites`; provider capability `human_check`.
- Security: no `sudo()` added; every refusal of an integration route is the same 404 and refusals do equal work; the machine identity gets read rows only; rotation has no overlap; `FIXED_FIELDS` of the key stays as it is.
- R8: everything works in `saas` and `non_saas`. Lists are `{items, total}`. Serializers, Odoo fields and zod match exactly.
- Replace, do not layer: no `kind` branch left for publishable keys in `/keys`, no `human_check` or `per_client_limit_per_minute` on the intake, no `overflow` kind in CRM.
- Sensitive path: clean independent review and a tester pass before push. Implementers do not commit; each task ends by reporting changed files. Odoo tests run only through `npm run test:odoo`; web type check is `npm -w apps/web run lint`.
- User-facing strings use `t()` in the owning locale namespace (`integrations.json`, `crm.json`), Arabic and English together. UI follows `DESIGN.md`: the create form is a route-backed panel, a site is a page.

Planner's calls inside the architect's decisions (flagged in the hand-back report):
- Row columns need a `text` type (the form's slug); spec 9.3 lists none.
- The site's `active` is the only on/off switch; the site key's own `active` is not exposed.
- Today's rule is kept: a component with a scope that is not `*.read` cannot be enabled without a human-check connection.
- Demo visitors are fenced from `sites` and `site-components` as they are from `keys`.

## Review Focus

1. A component switched off and on again while a deployed site keeps its key: requests answer the single 404 while off and work again with the same value. Test in Task B2 (`test_switching_a_component_off_and_on_keeps_the_key_value`).
2. A site key naming a form another site owns, or a site of another company: the single 404, never another intake. Tests in Task C (`test_a_form_of_another_site_is_the_single_404`, `test_another_companys_site_key_never_reaches_this_companys_intake`).
3. A read route's preflight in a tenant suspended for non-payment passes while a write route's preflight is refused; a CORS route declared with mixed methods is refused at declaration. Tests in Task B4.
4. More than 50 distinct visitors in a minute on a write route: they share one budget of the key's size, charged before the human check, and reads never spend it. Tests in Tasks B1, B4 and C.
5. Upgrade of a database with a live `liwan_pk_` key: the same value still creates a lead with no `form`, the human check still runs, the visitor limit is copied, a second run changes nothing, and a key whose intake is missing or `server` stops the upgrade naming the key. Tests in Task C (`test_crm_site_migration.py`).

---

## Order and parallelism

| Task | Owner files | Waits for | Why |
| --- | --- | --- | --- |
| A contracts | `packages/contracts/src/integrations/*`, `crm/intake.ts` | nothing | everyone codes against it |
| B1 budgets | S counters | nothing | may start beside A; it uses none of A's code |
| B2 site, registry, feature, scope rule | S models, catalog | B1 | shares `integration_key.py`, `constants.py`, `ir_http.py`, manifest |
| B3 settings routes | S controllers, serializers, demo policy | B2 | serves B2's models |
| B4 preflight, budgets in auth, guard | `S/models/ir_http.py`, `S/controllers/integration.py`, `site_guard.py` | B1, B2, B3 | needs budgets and component rows; B3 only because S has one writer |
| C CRM | C, then two deletions in `S/controllers/integration.py` | B4 | consumes the guard and the registry |
| D1 web: sites and keys | W integrations pages, `integrations.json` | A | parallel with B1-B4 and C |
| D2 web: CRM intake cards | W CRM components, `crm.json` | D1 | imports D1's composable; both edit `docs/design-system/components.md` |
| E rule files, OpenAPI | orchestrator files | B4, C, D2 | documents the final routes |

B1 to B4 and C are one Odoo writer in sequence. D1 and D2 are one web writer (`frontend-theme`) in sequence, in parallel with the Odoo writer. After Task A and until D1 ends, `npm -w apps/web run lint` is red; after B2 and until C ends, the CRM tests are red. Both are expected inside the lane and must be green before review.

### Task A: Contracts

**Profile:** layer contracts; owner `packages/contracts/src/integrations/` and `crm/intake.ts`. Capability and feature: none (schemas). Settings: the wire shape of the site settings. Schema change, locale keys, story: none.

**Files:**
- Create: `packages/contracts/src/integrations/sites.ts`
- Modify: `packages/contracts/src/integrations/index.ts`, `keys.ts`, `keyScopes.ts`, `packages/contracts/src/crm/intake.ts`
- Test: create `integrations/__tests__/sites.test.ts`; modify `integrations/__tests__/schemas.test.ts`, `keyScopes.test.ts`, `crm/__tests__/intake.test.ts`, `crm/__tests__/salesRequest.test.ts`

**Interfaces:**
- Consumes: nothing.
- Produces (all strict objects, exported with their types from `@liwan/contracts`):
  - `IntegrationSiteOriginSchema` (the regex moves here from `keys.ts`), `IntegrationSiteKeyValueSchema` (`/^liwan_pk_[A-Za-z0-9_-]{43}$/`), `INTEGRATION_SITE_VISITOR_LIMIT_DEFAULT = 5`.
  - `IntegrationSiteFieldTypeSchema = z.enum(['boolean', 'integer', 'selection', 'text', 'relation', 'relations', 'rows'])`.
  - `IntegrationSiteFieldSchema`: `{name, type, label, required, columns?}`; `columns` only on `rows`, and a column is never `rows` or `relations`.
  - `IntegrationSiteComponentDefinitionSchema`: `{key, owner, scopes: string[], manage_capability, label, fields, can_manage: boolean}`; `...ListSchema`.
  - `IntegrationSiteOptionListSchema`: `{items: {id: number | string, name: string}[], total}`.
  - `IntegrationSiteSchema`: `{id, company_id, name, active, revision, created_at, human_check_connection: {id, label, site_key} | null, visitor_limit_per_minute, key: {prefix, allowed_origins, rate_limit_per_minute, last_used_at, rotated_at}, components: {key, enabled, values}[]}`. A read value is `boolean | number | string | null | {id, name} | {id, name}[] | Row[]`, a `Row` being `{id, [column]: boolean | number | string | null | {id, name}}`.
  - `IntegrationSiteListSchema`; `IntegrationSiteWithValueSchema`: `{site, value}`.
  - `IntegrationSiteCreateSchema`: `{name, allowed_origins (1..20), human_check_connection_id = null, visitor_limit_per_minute = 5 (1..60), rate_limit_per_minute = 60 (1..600)}`.
  - `IntegrationSiteUpdateSchema`: `{revision, name?, active?, allowed_origins?, human_check_connection_id?, visitor_limit_per_minute?, rate_limit_per_minute?}`, at least one field beside `revision`.
  - `IntegrationSiteComponentUpdateSchema`: `{revision, enabled, values?}`; a written value is `boolean | number | string | null | number[] | Record<string, boolean | number | string | null>[]` (a relation is its id; rows replace the whole list).
  - `keys.ts` becomes secret-only: `kind` and `allowed_origins` leave `IntegrationKeySchema`, the create and the update schemas; `IntegrationKeyKindSchema`, `BROWSER_SAFE_SCOPES` and the publishable branch of `checkKindRules` go; `IntegrationKeyValueSchema` is `/^liwan_sk_[A-Za-z0-9_-]{43}$/`. `keyScopes.ts`: `browser_safe` leaves `IntegrationKeyScopeOptionSchema`.
  - `index.ts`: `'human_check'` joins `IntegrationProviderCapabilitySchema`; `export * from './sites'`.
  - `crm/intake.ts`: `human_check`, `human_check_available`, `turnstile_site_key`, `per_client_limit_per_minute`, `CrmIntakeHumanCheckSchema` and `CRM_INTAKE_PER_CLIENT_LIMIT_DEFAULT` go (the refine keeps only the sales-request rule); `CrmSiteFormNameSchema = z.string().regex(/^[a-z][a-z0-9_-]{0,31}$/)`; `CrmLeadIntakeRequestSchema` gains `form: CrmSiteFormNameSchema.optional()`, refused together with `sales_request`.

The settings routes these shapes travel on (served by Task B3, called by Task D1), all under `/api/v1/integrations`, feature `integrations.sites`:

| Route | Capability | Body -> answer |
| --- | --- | --- |
| `GET /sites` | `integrations.read` | -> `IntegrationSiteList` |
| `POST /sites` | `integrations.manage` | `IntegrationSiteCreate` -> 201 `IntegrationSiteWithValue` |
| `GET /sites/<id>` | `integrations.read` | -> `IntegrationSite` |
| `PATCH /sites/<id>` | `integrations.manage` | `IntegrationSiteUpdate` -> `IntegrationSite`; stale revision 409 `conflict` |
| `POST /sites/<id>/rotate` | `integrations.manage` | `{}` -> `IntegrationSiteWithValue` |
| `DELETE /sites/<id>` | `integrations.manage` | -> 204 |
| `PUT /sites/<id>/components/<key>` | `integrations.manage` and the definition's `manage_capability` | `IntegrationSiteComponentUpdate` -> `IntegrationSite` |
| `GET /site-components` | `integrations.read` | -> definitions list |
| `GET /site-components/<key>/options/<path>` | `integrations.manage` | -> options list; `path` is `field` or `field.column` |

- [ ] **Step 1: Write the failing tests**

```ts
// sites.test.ts
it('parses a site with a rows value and refuses an unknown key')            // strict
it('defaults the visitor limit to 5 and refuses 0, 61 and 21 origins')
it('refuses an origin with a path, a wildcard or http')
it('needs a revision and one more field on update')
it('allows columns on rows only and never a rows column')
// schemas.test.ts / keyScopes.test.ts
it('a key has no kind and no origins; a liwan_pk_ value is refused')
it('a scope option has no browser_safe')
// crm intake.test.ts / salesRequest.test.ts
it('an intake has no human_check and no per_client_limit_per_minute')       // strict parse refuses them
it('a lead body takes form "pricing" and refuses "Pricing!" and form with sales_request')
```

- [ ] **Step 2: Run them and see them fail**

Run: `npm -w packages/contracts run test` -> FAIL (`./sites` not found).

- [ ] **Step 3: Write the schemas as the Interfaces block gives them**
- [ ] **Step 4: Run the checks**

Run: `npm -w packages/contracts run test` -> all pass. Run: `npm -w packages/contracts run build` -> exit 0.

- [ ] **Step 5: Report changed files**

Intended commit subject: `feat(api): add the website contracts and make keys secret-only`

### Task B1: Counters by budget

**Profile:** layer Odoo, shared service S. Capability and feature: none (internal counters). Settings: none. Schema: column `budget` on `liwan_integration_key_bucket`, new unique index; S `19.0.1.8.0`, `pre-bucket-budget.py`. Locale keys, story: none.

**Files:**
- Modify: `S/models/constants.py`, `S/models/integration_key_usage.py`, `S/models/integration_key.py`, `S/models/ir_http.py` (call site only), `S/controllers/integration.py` (`integration_client_requests` body only), `S/__manifest__.py`
- Create: `S/migrations/19.0.1.8.0/pre-bucket-budget.py`
- Test: create `S/tests/test_integration_key_budgets.py`; modify `S/tests/test_integration_keys_auth.py` (the counter tests at lines 317-349)

**Interfaces:**
- Consumes: nothing.
- Produces:
  - Constants: `BUDGET_REQUESTS = 'requests'`, `BUDGET_READS = 'reads'`, `KEY_BUDGETS`, `SITE_VISITOR_LIMIT_DEFAULT = 5`, `SITE_VISITOR_LIMIT_MAX = 60`, `SITE_WRITE_VISITOR_ROWS_MAX = 50`, `SITE_READ_VISITOR_LIMIT = 120`, `SITE_READ_KEY_LIMIT = 600`, `SITE_READ_VISITOR_ROWS_MAX = 200`. `KEY_CLIENT_COUNT_CAP` and `KEY_CLIENT_ROWS_MAX` go.
  - `integration_key_usage.py`: `Budget(name, visitor_limit, key_limit, rows_max)` (frozen dataclass); `VisitorCount(requests: int, shared: bool)`; `charge_key(cr, key, now, budget_name) -> int`; `count_visitor(cr, key, now, bucket, budget) -> VisitorCount` (replaces `count_client`): an own row stops at `visitor_limit + 1`; past `rows_max` rows the shared row counts, stopping at `key_limit + 1`, and `shared` is True.
  - Bucket model: `budget = fields.Selection(..., required=True, default='requests')`; unique index on `(key_id, budget, minute, COALESCE(client_ip, ''))`.
  - Key model: `_liwan_record_use(now, *, budget, charge, client_ip=None) -> tuple[int, VisitorCount | None]`; `_liwan_charge_request(budget_name=BUDGET_REQUESTS, limit=None, now=None) -> int` (`limit` defaults to `rate_limit_per_minute`).
  - `IntegrationAuth.visitor: VisitorCount | None` replaces `client_requests`. `integration_client_requests()` keeps its old answer (the count, or None when shared) until Task C deletes it. In this task auth still passes one budget: `Budget('requests', 60, key.rate_limit_per_minute, 50)`.

- [ ] **Step 1: Write the failing tests**

```python
def test_reads_and_requests_count_apart(self):           # 3 reads + 1 request of one visitor -> rows (reads, 3), (requests, 1)
def test_a_visitor_count_stops_one_above_its_limit(self): # visitor_limit 5, 8 calls -> last VisitorCount(6, False); row holds 6
def test_visitors_past_the_row_maximum_share_one_row(self): # rows_max 2, third visitor -> VisitorCount(1, True); the row is 'overflow'
def test_the_shared_row_stops_one_above_the_key_limit(self): # key_limit 3 -> the shared count never exceeds 4
def test_the_key_read_budget_has_its_own_row(self):      # charge_key(..., 'reads') leaves the 'requests' key row untouched
def test_the_migration_empties_the_buckets_and_drops_the_old_index(self):
    # old layout: no budget column, old index; migrate(cr, '19.0.1.7.0') -> table empty, old index gone; second run no error; None runs nothing
```

- [ ] **Step 2: Run them and see them fail**

Run: `npm run test:odoo -- --addons liwan_integrations_sa --no-dependents` -> FAIL (`ImportError: Budget`).

- [ ] **Step 3: Implement the budgets**

`pre-bucket-budget.py` deletes every bucket row (a past minute's counters mean nothing after an upgrade) and drops the old unique index by name; the model then adds the column and the new index. The SQL of `_bump_bucket` gains the budget in its insert and its conflict target.

- [ ] **Step 4: Run the checks**

Run: `npm run test:odoo -- --addons liwan_integrations_sa --no-dependents` -> exit 0, `0 failed, 0 error(s) of N tests`, N > 0.

- [ ] **Step 5: Report changed files**

Intended commit subject: `feat(api): count integration key requests per budget`

### Task B2: Site, component registry, key rules, the scope rule and the feature

**Profile:** layer Odoo, shared service S (plus the catalog and one rank-1 policy file it must keep consistent). Capability: `integrations.read` / `integrations.manage` rows in the ACL. Feature: registers `integrations.sites`. Settings added: the site record (company scope; default none; editor `integrations.manage`). Schema: two new tables, `scopes` nullable with a CHECK, one unique index; S `19.0.1.8.0`, `post-grant-sites-feature.py`, `end-publishable-keys-site-bound.py`. Locale keys, story: none.

**Files:**
- Create: `S/models/integration_site.py`, `S/models/site_registry.py`, `S/migrations/19.0.1.8.0/post-grant-sites-feature.py`, `S/migrations/19.0.1.8.0/end-publishable-keys-site-bound.py`
- Modify: `S/models/__init__.py`, `S/models/constants.py`, `S/models/integration_key.py`, `S/models/key_registry.py`, `S/models/registry.py`, `S/models/feature_registry.py`, `S/models/ir_http.py` (the scope test only), `S/security/ir.model.access.csv`, `S/security/integrations_rules.xml`
- Modify (catalog): `deploy/catalog/solutions/platform_v5.json` (core tier: `"boolean:integrations.sites"`, and `feature_modules` `"integrations.sites": {"parent": "integrations.enabled"}`), `deploy/demo/seed_demo.py` (lines 74, 155 pattern), `deploy/test_demo_seed.py:79`, `packages/commercial-contracts/src/__tests__/commercial-entitlements.test.ts:19`, `apps/control-plane/src/shared/catalog-features.test.ts:55`
- Test: create `S/tests/test_integration_sites_model.py`, `S/tests/test_site_component_registry.py`, `S/tests/test_sites_feature_migration.py`; modify `S/tests/test_integration_keys_settings.py`, `S/tests/test_integration_keys_auth.py` (`make_publishable` and the `test_keys.bound` scope now go through a test site and a test component)

**Interfaces:**
- Consumes: Task B1's constants.
- Produces:
  - Constants: `SITE_MODEL = 'liwan.integration.site'`, `SITES_FEATURE = 'integrations.sites'`.
  - `liwan.integration.site` (`_liwan_scope = 'company'`): `name`, `company_id` (fixed after create), `active`, `human_check_connection_id` (Many2one connection, `ondelete='restrict'`; same company; its provider declares `human_check`), `visitor_limit_per_minute` (CHECK 1..60, default 5), `component_ids`, `revision` (CHECK > 0). Methods: `_liwan_create_site(values, *, allowed_origins, rate_limit_per_minute) -> (site, value)` (creates the site and its key through `_liwan_create_key`); `_liwan_key() -> liwan.integration.key`; `_liwan_rotate_key() -> str`; `_liwan_set_component(key, enabled, values) -> None`; `_liwan_enabled_components() -> tuple[str]`; `unlink()` deletes the key with its audit row.
  - `liwan.integration.site.component`: `site_id` (cascade), `component` (Selection from the registry), `company_id` (related, stored); `UNIQUE(site_id, component)`; a row means enabled.
  - Registry (`_inherit = 'liwan.integration.registry'`): `_liwan_site_component_definitions() -> tuple[dict]` (base `()`), each `{'key', 'owner', 'scopes', 'manage_capability', 'label', 'fields'}`, a field `{'name', 'type', 'label', 'required'}` plus `'columns'` on `rows`; `_liwan_site_component_map() -> dict` (validated: key `^[a-z][a-z_]*\.[a-z][a-z_]*$`, every scope registered and `browser_safe`, no scope in two components, every field a real field of the site whose Odoo type fits the declared type, every column a real field of the rows' model); `_liwan_site_scope_components(scope) -> tuple[str]`; `_liwan_site_component_options(component_key, path) -> list[{'id', 'name'}]` (base: a selection's own values, else `[]`; the owner answers through `super()`).
  - Key rules: `scopes` is not required; CHECK `(scopes IS NULL) = (COALESCE(bound_model, '') = 'liwan.integration.site')`; unique index on `(bound_res_id) WHERE bound_model = 'liwan.integration.site'`; a publishable key is site-bound with origins and no customer; a secret key is never site-bound. `key_registry.py`: a browser-safe scope needs no customer; `binding_model` describes the secret key, and the site model there means browser-only.
  - Auth (`ir_http.py`, request and preflight): a site key holds a scope when an enabled component row of its site lists it; a secret key keeps `scope in key.scopes`. The lookup is one search on `liwan.integration.site.component` and runs on every path, also for secret, unknown and missing keys. It goes in with the key rules because a site key has no scopes of its own.
  - `registry.py`: `CAPABILITY_FUNCTIONS['human_check'] = 'verify'`; Turnstile declares `'capabilities': ('human_check',)`; `_liwan_connection_uses` adds `turnstile.human_check` for a connection a site names.
  - Feature: a literal entry `{'key': 'integrations.sites', 'type': 'boolean', 'owner': 'liwan_integrations_sa', 'module': 'liwan_integrations_sa', 'parent': 'integrations.enabled', 'label_ar': 'ربط المواقع', 'label_en': 'Website connection', 'off_warning_ar': ..., 'off_warning_en': 'Connected websites stop at once: every request made with a site key is refused until this is switched back on.'}`.
  - ACL: reader read, manager full, machine identity read, on both new models; company rules `[('company_id', 'in', company_ids)]`.

- [ ] **Step 1: Write the failing tests**

```python
# test_integration_sites_model.py
def test_a_site_is_created_with_one_publishable_key_without_scopes(self):   # key.kind 'publishable', key.scopes falsy, bound to the site
def test_a_second_key_for_the_site_is_refused(self):                        # IntegrityError on the unique index
def test_a_publishable_key_must_be_site_bound_and_a_secret_key_never_is(self):
def test_scopes_are_null_exactly_for_a_site_key(self):                      # SQL update either way violates the CHECK
def test_deleting_a_site_deletes_its_key_and_leaves_an_audit_row(self):
def test_the_human_check_connection_is_of_the_same_company_and_a_human_check_provider(self):
def test_a_connection_a_site_names_is_in_use(self):                         # 'turnstile.human_check' in _liwan_connection_uses
def test_the_visitor_limit_is_1_to_60(self):
def test_enabling_twice_keeps_one_row_and_disabling_keeps_the_field_values(self):
def test_the_machine_identity_reads_sites_and_components_and_writes_neither(self):
# test_integration_keys_auth.py (the publishable helper now makes a site with the test component enabled)
def test_a_site_key_reaches_a_route_of_an_enabled_component_only(self):      # a scope of no enabled component -> the single 404
def test_switching_a_component_off_and_on_keeps_the_key_value(self):         # 200, off -> 404, on -> 200, same value
def test_an_archived_site_and_a_site_of_another_company_are_the_single_404(self):
#   test_every_refusal_does_the_same_queries and test_every_preflight_refusal_does_the_same_queries gain the site-key cases
# test_site_component_registry.py (a test component and a test Boolean field patched in)
def test_a_component_with_an_unregistered_or_not_browser_safe_scope_is_refused(self):
def test_a_scope_listed_by_two_components_is_refused(self):
def test_a_field_the_site_does_not_have_or_of_another_type_is_refused(self):
def test_the_components_of_a_scope(self):                                   # _liwan_site_scope_components('test_keys.bound') == ('test_keys.form',)
# test_sites_feature_migration.py
def test_the_sites_feature_follows_integrations_in_the_three_lists(self):   # features, post_trial_features, retained_read_features
def test_a_stored_value_is_never_replaced_and_a_second_run_changes_nothing(self):
def test_a_publishable_key_left_on_another_model_stops_the_upgrade(self):   # the end script raises naming the key id
```

- [ ] **Step 2: Run them and see them fail**

Run: `npm run test:odoo -- --addons liwan_integrations_sa --no-dependents` -> FAIL (`KeyError: 'liwan.integration.site'`).

- [ ] **Step 3: Implement models, registry, rules, feature, catalog and the two migrations**

`post-grant-sites-feature.py` uses the three statements of `odoo-addons/liwan_inbox/migrations/19.0.1.35.0/post-grant-channel-and-team-modules.py` with `used` fixed to true. Find every list of core feature keys with `rg -l "payments\.buy_links" deploy packages apps/control-plane tools` and add `integrations.sites` beside `integrations.enabled` in each.

- [ ] **Step 4: Run the checks**

Run: `npm run test:odoo -- --addons liwan_integrations_sa --no-dependents` -> exit 0, `0 failed, 0 error(s) of N tests`.
Run: `python3 -B -m unittest discover -s tools -p 'test_catalog_*.py'` -> `OK`. Run: `python3 -B -m unittest deploy/test_demo_seed.py` -> `OK`.
Run: `npm -w packages/commercial-contracts run test` -> all pass.

- [ ] **Step 5: Report changed files**

Intended commit subject: `feat(api): add website records, their components and the sites feature`

### Task B3: Site settings routes

**Profile:** layer Odoo, shared service S (plus the demo fence in `liwan_platform`, a pure code change with no version bump). Capability: `integrations.read` for reads, `integrations.manage` for writes, and the component's `manage_capability` on the component route. Feature: `integrations.sites` on every route (`operation='read'` or `'write'`). Settings: exposes Task B2's. Schema, locale keys, story: none.

**Files:**
- Create: `S/controllers/sites.py`, `S/serializers/site.py`
- Modify: `S/controllers/__init__.py`, `S/controllers/keys.py`, `S/serializers/key.py`, `odoo-addons/liwan_platform/models/demo_policy.py` (`SENSITIVE_PARTS` gains `sites`, `site-components`)
- Test: create `S/tests/test_integration_sites_api.py`; modify `S/tests/test_integrations_keys_api.py`, `deploy/test_demo_policy.py`

**Interfaces:**
- Consumes: Task A's route table and shapes; Task B2's model methods and registry.
- Produces: the nine routes of Task A's table. `dump_site(site) -> dict` and `dump_component_definition(definition) -> dict` in `S/serializers/site.py`. `/keys` lists, creates and edits secret keys only: `kind`, `allowed_origins` and `browser_safe` leave its bodies and answers; `/key-scopes` leaves out browser-only scopes.
- Rules of the component route, in this order: unknown key or owner feature closed -> 404 `not_found`; caller without the `manage_capability` -> 403 `forbidden`; stale revision -> 409 `conflict`; unknown field, wrong type, a relation outside the options, a required field left empty -> 422 `invalid` naming `values.<field>`; enabling a component with a scope that does not end in `.read` while the site has no human-check connection -> 422 naming `human_check_connection_id`. `PATCH` refuses clearing the connection while such a component is enabled, with the same 422. Values are validated and written through the site's own `_fields` as the session user, no elevation.

- [ ] **Step 1: Write the failing tests**

```python
def test_create_answers_the_value_once_and_the_serialized_shape(self):      # 201; value matches liwan_pk_; GET never shows it; parses as Task A's shape
def test_reads_need_integrations_read_and_writes_integrations_manage(self): # 403 forbidden each
def test_every_route_is_closed_when_the_sites_feature_is_off(self):
def test_a_site_of_another_company_is_not_found(self):
def test_patch_changes_origins_limits_and_active_and_bumps_the_revision(self):
def test_a_stale_revision_is_a_conflict(self):                              # 409, also on the component route
def test_rotate_kills_the_old_value_at_once(self):
def test_delete_removes_the_site_and_its_key(self):                         # 204, then 404
def test_a_component_needs_both_capabilities(self):                         # manager without the test capability -> 403; with it -> 200
def test_a_component_of_a_closed_application_is_not_found_and_not_listed(self):
def test_component_values_are_validated_with_the_field_named(self):
def test_a_writing_component_needs_a_human_check_connection(self):          # enable -> 422; clear the connection while enabled -> 422
def test_options_come_from_the_owner_hook(self):
def test_the_keys_routes_are_secret_only(self):                             # POST kind -> 422 field 'kind'; a site key is absent from GET /keys
def test_both_commercial_modes(self):
# deploy/test_demo_policy.py
#   GET and POST /api/v1/integrations/sites and GET /api/v1/integrations/site-components are refused to a demo visitor
```

- [ ] **Step 2: Run them and see them fail**

Run: `npm run test:odoo -- --addons liwan_integrations_sa --no-dependents` -> FAIL (404 on `/api/v1/integrations/sites`).

- [ ] **Step 3: Implement the routes and serializers**

Decorator order `route`, `api_handler`, `requires_feature`, `requires_capability`; the second capability through `require_capabilities(definition['manage_capability'])` in the handler. `can_manage` in a definition is the caller's hold of that capability in the current company.

- [ ] **Step 4: Run the checks**

Run: `npm run test:odoo -- --addons liwan_integrations_sa --no-dependents` -> exit 0, `0 failed, 0 error(s) of N tests`.
Run: `python3 -B -m unittest deploy/test_demo_policy.py` -> `OK`. Run: `python3 -B -m unittest discover -s tools -p 'test_route_gate_policy.py'` -> `OK`.

- [ ] **Step 5: Report changed files**

Intended commit subject: `feat(api): serve the website settings routes`

### Task B4: Sites feature gate, preflight, read budget, caching and the write guard

**Profile:** layer Odoo, shared service S. Capability: none (machine identity). Feature: `integrations.enabled`, `integrations.sites` for a publishable key, and the scope owner's feature. Settings, schema, locale keys, story: none.

**Files:**
- Create: `S/controllers/site_guard.py`
- Modify: `S/models/ir_http.py`, `S/controllers/integration.py`, `S/controllers/__init__.py`
- Test: create `S/tests/test_integration_site_auth.py`; modify `S/tests/test_integration_keys_auth.py` (its test routes `charged` and `replayed` use the guard), `S/tests/test_integrations_human_check.py` (site-bound key)

**Interfaces:**
- Consumes: B1's budgets, B2's site and scope rule, PR1's `verify_human(key, token, connection)`.
- Produces:
  - `integration_route(route, *, scope, methods, cors=False, cache=True)`: a `cors` route whose methods mix `GET`/`HEAD` with others raises `ValueError` when declared. A 200 of a CORS read carries `Cache-Control: private, max-age=60` (`no-store` when `cache=False`) and `Vary: Origin, Authorization`; the refusal and every 429 carry `Cache-Control: no-store`; a publishable 429 carries the CORS headers.
  - Auth: the route's read-or-write class comes from its declared methods and decides the preflight's lifecycle and feature check. A publishable key also needs `integrations.sites` open, checked on every path. An accepted publishable read is charged by auth to the `reads` budget (visitor 120, key 600, 200 rows) and answers 429 there; an accepted publishable write only has its visitor counted in `requests` with the site's limit. `IntegrationAuth` gains `site_id: int`; `RATE_LIMITED` carries the origin.
  - `site_guard.py`: `integration_site() -> liwan.integration.site` (the key's site in the key's company; `IntegrationRefused` for a secret key); `site_write_guard(token: str) -> None`, the one write order: the visitor (`IntegrationRateLimited` when its count is over the site's limit, or when a shared count is over the key's limit), then `verify_human(key, token, site.human_check_connection_id)`, then the key's own limit (charged once per request, replays included). A secret key is a `TypeError`.
  - `charge_publishable_key` and `integration_client_requests` stay in `integration.py`, untouched, only because `liwan_crm` still imports them; Task C deletes both.

- [ ] **Step 1: Write the failing tests**

Test routes in the file: a CORS read (`GET /api/v1/integration/test/site/items`, scope `test_keys.items`), a CORS write (`POST .../site/forms`, scope `test_keys.bound`, calls `site_write_guard`), both listed by one test component.

```python
def test_a_site_key_is_refused_when_the_sites_feature_is_off(self):          # a secret key still passes
def test_every_refusal_is_the_same_404_and_does_the_same_queries(self):      # the feature-off case joins the two query-count tests
def test_a_read_preflight_passes_in_a_suspended_tenant_and_a_write_preflight_does_not(self):
def test_a_cors_route_mixing_reads_and_writes_is_refused_at_declaration(self):  # ValueError
def test_no_two_scopes_share_a_url(self):                                    # over the whole routing map, post_install
def test_reads_spend_the_read_budget_and_never_the_write_budget(self):       # 121st read of a visitor -> 429 with CORS headers, no-store; a write still passes
def test_a_read_answer_is_privately_cacheable_and_a_no_store_route_is_not(self):
def test_the_guard_runs_visitor_then_human_check_then_key(self):             # over the visitor limit -> 429 and verify not called; failed check -> 422 and the key row unchanged
def test_visitors_past_fifty_share_a_budget_of_the_key_size(self):           # shared count over key limit -> 429 before verify
def test_a_site_without_a_connected_human_check_fails_closed(self):          # 422 human_check; never 200
def test_a_replayed_write_is_counted_and_charged_once(self):
def test_the_guard_refuses_a_secret_key(self):                               # TypeError
```

- [ ] **Step 2: Run them and see them fail**

Run: `npm run test:odoo -- --addons liwan_integrations_sa --no-dependents` -> FAIL (`ModuleNotFoundError: ...controllers.site_guard`).

- [ ] **Step 3: Implement auth, route options and the guard**

Keep the shape of `_liwan_integration_request`: compute every input first, decide once, write counters only for an accepted request.

- [ ] **Step 4: Run the checks**

Run: `npm run test:odoo -- --addons liwan_integrations_sa --no-dependents` -> exit 0, `0 failed, 0 error(s) of N tests`.
Run: `python3 -B tools/sudo_gate.py --base origin/main` -> exit 0. Run: `ruff check odoo-addons/liwan_integrations_sa` -> `All checks passed!`

- [ ] **Step 5: Report changed files**

Intended commit subject: `feat(api): guard website reads and writes with their own budgets`

### Task C: CRM site forms, the lead route on the site key, and the key migration

**Profile:** layer Odoo, application C; its last step deletes two functions in S that only C still imported (same writer as B4). Capability: `crm.settings.manage` as the component's `manage_capability`; `crm.settings.read` / `crm.settings.manage` on the intake routes as today. Feature: `crm.enabled` (scope and routes). Settings added: per-site forms (`liwan.crm.site.form`: company scope through the site; default none; editor needs `integrations.manage` and `crm.settings.manage`); the intake loses `human_check` and `per_client_limit_per_minute`. Schema: new table, two intake columns and the bucket's `kind` dropped; C `19.0.1.17.0` with `pre-intake-bucket-kind.py` and `post-sites-from-web-forms.py`. Locale keys: none in web here; new Python strings go into `C/i18n/ar.po`. Story: none.

**Files:**
- Create: `C/models/crm_site_form.py`, `C/migrations/19.0.1.17.0/pre-intake-bucket-kind.py`, `C/migrations/19.0.1.17.0/post-sites-from-web-forms.py`
- Modify: `C/models/__init__.py`, `C/models/integration_registry.py`, `C/models/crm_lead_intake.py`, `C/models/crm_lead_intake_bucket.py`, `C/controllers/lead_intake.py`, `C/controllers/intakes.py`, `C/serializers/intake.py`, `C/security/ir.model.access.csv`, `C/security/crm_settings_rules.xml`, `C/__manifest__.py`, `C/i18n/ar.po`
- Modify (S, last step): `S/controllers/integration.py` (delete `integration_client_requests` and `charge_publishable_key`, and fix the module docstring's example)
- Test: create `C/tests/test_crm_site_forms.py`, `C/tests/test_crm_site_migration.py`; modify `C/tests/test_crm_lead_intake.py`, `C/tests/test_crm_sales_request.py`

**Interfaces:**
- Consumes: `integration_site()`, `site_write_guard(token)` (B4); `_liwan_site_component_definitions`, `_liwan_site_component_options` (B2); `site._liwan_create_site(...)` and the component row model in the migration.
- Produces:
  - `liwan.crm.site.form`: `site_id` (required, cascade), `name` (slug, required), `intake_id` (required, `ondelete='restrict'`), `company_id` (related, stored); `UNIQUE(site_id, name)`; constraint: the intake is of the site's company and of mode `web_form`, the name matches `^[a-z][a-z0-9_-]{0,31}$`.
  - On the site (`_inherit`): `crm_form_ids = One2many('liwan.crm.site.form', 'site_id')`; `_liwan_crm_form_intake(name) -> crm.lead.intake` (the active `web_form` intake of the form, or `IntegrationRefused`).
  - Component definition: `{'key': 'crm.lead_form', 'owner': 'liwan_crm', 'scopes': ('crm.leads.create',), 'manage_capability': 'crm.settings.manage', 'label': 'integrations.sites.component.crm.lead_form.label', 'fields': ({'name': 'crm_form_ids', 'type': 'rows', 'label': 'integrations.sites.component.crm.lead_form.forms', 'required': True, 'columns': ({'name': 'name', 'type': 'text', 'label': 'integrations.sites.component.crm.lead_form.formName', 'required': True}, {'name': 'intake_id', 'type': 'relation', 'label': 'integrations.sites.component.crm.lead_form.intake', 'required': True})},)}`. Options for `crm_form_ids.intake_id`: the active `web_form` intakes of the current company. Binding options of the two secret scopes: `server` intakes only.
  - Lead route: a publishable key resolves `integration_site()._liwan_crm_form_intake(body.get('form', 'default'))`; a secret key with `form` in its body is `IntegrationRefused`, otherwise it keeps `_liwan_require_bound` and must meet a `server` intake. Order after that: body, business email, phone, `site_write_guard(token)` for a publishable key, the intake's own limit, submit. The answer shapes do not change.
  - Intake: fields `human_check`, `per_client_limit_per_minute`, both CHECK constraints, `HUMAN_CHECKS`, `PER_CLIENT_LIMIT_RANGE` and `_liwan_turnstile_connection` go, with their serializer fields and route checks. Bucket: `kind` and `OVERFLOW` go; `UNIQUE(intake_id, minute)`; `_liwan_charge(intake, now=None)`.
  - ACL: the row `access_liwan_integration_connection_crm_settings_reader` goes. New rows on the form model: CRM settings reader read, CRM settings manager full, integrations reader read, machine identity read; a company rule as the intake's.
  - `post-sites-from-web-forms.py`: for every publishable key still bound to `crm.lead.intake`: raise naming the key id and name when the intake row is missing or not `web_form`; create a site (name and company of the key, `active` of the key, visitor limit from the intake's `per_client_limit_per_minute`, the company's lowest-id `connected` Turnstile connection or none), the `crm.lead_form` row and the `default` form; then one SQL update sets the key's `bound_model`, `bound_res_id`, `scopes = NULL`, `active = true`. Last, it drops the two intake columns. `pre-intake-bucket-kind.py` empties the intake buckets and drops `kind`.

- [ ] **Step 1: Write the failing tests**

```python
# test_crm_site_forms.py
def test_the_lead_form_component_is_registered_with_its_rows_field(self):
def test_a_form_names_a_web_form_intake_of_the_sites_company(self):           # server intake, other company, bad slug -> ValidationError
def test_a_site_key_creates_a_lead_through_the_default_form(self):            # 202 {'status': 'received'}, no lead_id, CORS headers
def test_a_named_form_sends_the_lead_to_its_own_intake(self):                 # form 'pricing' -> that intake's source and tags
def test_an_unknown_or_malformed_form_is_the_single_404(self):
def test_a_form_of_another_site_is_the_single_404(self):
def test_another_companys_site_key_never_reaches_this_companys_intake(self):
def test_an_archived_intake_behind_a_form_is_the_single_404(self):
def test_a_secret_key_sending_form_is_the_single_404_and_without_it_works_as_before(self):
def test_the_component_switched_off_stops_the_form_and_on_again_resumes_it(self):
def test_the_visitor_limit_of_the_site_applies_before_the_human_check(self):  # 6th request -> 429, verify called 5 times
def test_the_intake_limit_applies_after_the_key_limit_to_every_kind_of_key(self):
def test_an_integrations_manager_without_crm_settings_cannot_change_the_forms(self):  # PUT component -> 403
def test_the_machine_identity_reads_forms_of_its_company_only(self):
def test_everything_works_in_both_commercial_modes(self):
# test_crm_site_migration.py (old layout rebuilt by SQL: the two intake columns, an intake-bound publishable key with scopes)
def test_a_publishable_key_becomes_a_site_with_the_same_hash(self):          # site, component row, 'default' form; value_hash unchanged; scopes NULL
def test_the_visitor_limit_and_the_lowest_connected_turnstile_are_copied(self):
def test_a_disabled_key_gives_an_inactive_site_and_an_active_key(self):
def test_a_key_of_a_missing_or_server_intake_stops_the_upgrade_naming_it(self):
def test_a_second_run_changes_nothing_and_a_fresh_install_runs_nothing(self):
def test_the_old_value_still_creates_a_lead_after_the_migration(self):       # HTTP call with the pre-migration value, no 'form'
def test_the_intake_columns_and_the_bucket_kind_are_gone(self):
```

In `C/tests/test_crm_lead_intake.py`: the publishable helper makes a site, a form and a site key; the three overflow tests (lines 903-960) are replaced by the shared-budget test above; the intake settings tests lose `human_check`, `human_check_available`, `turnstile_site_key` and `per_client_limit_per_minute` (lines 1194-1296, 1335-1360).

- [ ] **Step 2: Run them and see them fail**

Run: `npm run test:odoo -- --addons liwan_crm --no-dependents` -> FAIL (`KeyError: 'liwan.crm.site.form'`).

- [ ] **Step 3: Implement the model, the registry entries, the route and the intake clean-up**
- [ ] **Step 4: Write the two migrations**
- [ ] **Step 5: Delete the two replaced helpers from `S/controllers/integration.py`**

Run: `rg -n "integration_client_requests|charge_publishable_key|per_client_limit_per_minute|_liwan_turnstile_connection|OVERFLOW" odoo-addons` -> no match outside `C/migrations/19.0.1.17.0/`.

- [ ] **Step 6: Run the checks**

Run: `npm run test:odoo -- --addons liwan_integrations_sa,liwan_crm` (dependents included) -> exit 0, `0 failed, 0 error(s) of N tests`, N > 0.
Run: `ruff check odoo-addons` -> `All checks passed!`
Run: `python3 -B tools/arch_policy.py --base origin/main` -> exit 0. Run: `python3 -B tools/sudo_gate.py --base origin/main` -> exit 0.

- [ ] **Step 7: Report changed files**

Intended commit subject: `feat(crm): take website leads through site forms`

### Task D1: Web: Websites under Settings > Integrations, secret-only keys

**Profile:** layer web; owners `W/app/pages/settings/integrations/`, `W/app/components/settings/Integration*`, implemented by `frontend-theme`. Capability: `integrations.read` to see, `integrations.manage` to change; a component's switch and fields also need its definition's `can_manage`. Feature: the `sites` part carries `feature: 'integrations.sites'`. Settings: the site page edits Task B2's settings. Schema: none. Locale keys: `integrations.sites.*` added; `integrations.keys.kind`, `keys.kindHint`, `keys.form.kind`, `keys.form.origins`, `keys.form.originsHint` and the origin and browser-safe entries of `keys.errors` removed; both `ar` and `en`. Stories: one per new component, and the three key stories updated.

**Files:**
- Create: `W/app/pages/settings/integrations/sites/new.vue`, `W/app/pages/settings/integrations/sites/[id].vue`, `W/app/components/settings/IntegrationSitesCard.vue`, `IntegrationSiteForm.vue`, `IntegrationSiteDetails.vue`, `IntegrationSiteComponents.vue`, `IntegrationSiteComponentFields.vue`, `W/app/composables/useIntegrationSites.ts`, `W/app/utils/integrationSites.ts`, `W/stories/settings/IntegrationSitesCard.stories.ts`, `IntegrationSiteForm.stories.ts`, `IntegrationSiteDetails.stories.ts`, `IntegrationSiteComponents.stories.ts`, `IntegrationSiteComponentFields.stories.ts`
- Modify: `W/app/pages/settings/integrations.vue`, `W/app/composables/nav/settingsSections.ts`, `W/app/components/settings/IntegrationKeyForm.vue`, `IntegrationKeyDetails.vue`, `IntegrationKeysCard.vue`, `W/app/composables/useIntegrationKeys.ts`, `W/app/utils/integrationKeys.ts`, `W/stories/settings/IntegrationKey*.stories.ts`, `W/stories/settings/integrationFixtures.ts`, `W/i18n/locales/ar/integrations.json`, `W/i18n/locales/en/integrations.json`, `W/server/utils/demoRequestPolicy.ts` (line 75: `sites`, `site-components`), `docs/design-system/components.md` (and the generated catalog)
- Test: create `W/app/utils/__tests__/integrationSites.test.ts`; modify `W/app/utils/__tests__/integrationKeys.test.ts`, `W/app/pages/__tests__/settingsIntegrations.test.ts`, `W/app/components/settings/__tests__/IntegrationKeysCustomer.test.ts`, `W/server/utils/__tests__/demoSafety.wire.test.ts`

**Interfaces:**
- Consumes: Task A's schemas and route table; existing `useIntegrationConnections`, `useIntegrationProviders`, `IntegrationKeyValueReveal.vue`.
- Produces:
  - `useIntegrationSites.ts`: `integrationSiteKeys`, `useIntegrationSites(enabled?)`, `useIntegrationSite(id, enabled?)`, `useIntegrationSiteComponents(enabled?)`, `useIntegrationSiteOptions(componentKey, path)`, `useCreateIntegrationSite()`, `useUpdateIntegrationSite()`, `useRotateIntegrationSite()`, `useDeleteIntegrationSite()`, `useSetIntegrationSiteComponent()`. Each mutation replaces the cached site with the server's answer; the one-time value is never cached.
  - `integrationSites.ts`: `siteCreateBodyFor(draft) -> {body} | {errors}`, `siteUpdateBodyFor(site, draft) -> {body | null} | {errors}`, `componentUpdateBodyFor(site, component, draft) -> {body} | {errors}`, `siteFieldErrors(error)`, `componentWrites(definition) -> boolean` (any scope not ending in `.read`), `integrationSiteSnippet({origin, siteKey}) -> string`, `siteLabel(key, t, te) -> string` (the locale text of a registry label, or the key itself).
  - Page behaviour: the `sites` part sits first in the developers tab (`#sites`), capability `integrations.read`, feature `integrations.sites`. `sites/new` is a `SharedActionModal` over the integrations page and shows the key once. `sites/[id]` is a `SharedRecordPage`: state and actions (enable or disable, rotate, delete), settings (name, domains, visitor limit, key limit, human-check connection chosen among connected connections of providers with the `human_check` capability), components (a switch and generic fields per definition, disabled without `can_manage`), and the copyable connection snippet. Rotate confirms with the warning that the deployed site stops until the new key is placed. Enabling a writing component without a connection shows the server's 422 beside the connection field.
  - Keys: the card, the form and the key page lose kind and origins; `integrationKeyPrefixLabel(prefix)` shows `liwan_sk_`; `scopesForKind` and `BROWSER_SAFE_SCOPES` uses go.

- [ ] **Step 1: Write the failing tests**

```ts
// integrationSites.test.ts
it('builds a create body with parsed origins and the default limits')
it('names the field of a bad origin, of 21 origins and of a visitor limit of 61')
it('sends only what changed, with the revision, and null when nothing did')
it('turns a rows draft into column values with relation ids')
it('says a component writes when one of its scopes is not a read')
it('shows a label key as text when the locale has it and as the key when not')
it('puts the origin and the Turnstile site key in the snippet and never a key value')
// integrationKeys.test.ts
it('builds a secret key body without kind and origins')
// settingsIntegrations.test.ts
it('has integrations.sites in both locales with the same keys')
// demoSafety.wire.test.ts: GET /api/v1/integrations/sites and /site-components are refused to the demo visitor
```

- [ ] **Step 2: Run them and see them fail**

Run: `npm -w apps/web run test -- app/utils/__tests__/integrationSites.test.ts` -> FAIL (module not found).

- [ ] **Step 3: Build the composable and the helpers, then the components with their stories, then the pages and the nav part**
- [ ] **Step 4: Make the keys surface secret-only and update its stories**
- [ ] **Step 5: Register the components in `docs/design-system/components.md` and regenerate the catalog (`node tools/ui_catalog.mjs`)**
- [ ] **Step 6: Run the checks**

Run: `npm -w apps/web run test -- app/utils app/pages/__tests__/settingsIntegrations.test.ts app/components/settings server/utils/__tests__/demoSafety.wire.test.ts` -> all pass.
Run: `python3 -B tools/ui_policy.py`, `python3 -B tools/ui_inventory.py --check`, `node tools/ui_catalog.mjs --check` -> each exit 0.
(`npm -w apps/web run lint` is run at the end of Task D2, when the CRM components no longer use removed exports.)

- [ ] **Step 7: Report changed files**

Intended commit subject: `feat(web): manage connected websites in the integrations settings`

### Task D2: Web: CRM intake cards after the move

**Profile:** layer web; owner `W/app/components/crm/settings/` and the CRM intake pages, implemented by `frontend-theme`, after D1. Capability: `crm.settings.read` / `crm.settings.manage` as today; the sites card needs `integrations.read`. Feature: `crm.enabled` (page), `integrations.sites` for the sites card. Settings: the intake form loses the human check and the per-visitor limit. Schema: none. Locale keys (both languages): add `integrations.sites.component.crm.lead_form.{label,forms,formName,intake}` to `integrations.json` (the website pages load only that namespace) and, in `crm.json`, `crm.settings.intakes.sites.{title,hint,empty,emptyHint,open,create,forbidden,form}`; remove `crm.settings.intakes.form.{humanCheck,humanCheckHint,turnstileMissing,turnstileMissingHint,turnstileReady,turnstileNeeded,connectTurnstile,perClientLimit,perClientLimitHint}` and `crm.settings.intakes.keys.hintPublishable`. Stories: `CrmIntakeSitesCard` new; the four intake stories updated.

**Files:**
- Create: `W/app/components/crm/settings/CrmIntakeSitesCard.vue`, `W/stories/crm/settings/CrmIntakeSitesCard.stories.ts`
- Modify: `W/app/components/crm/settings/CrmIntakeForm.vue`, `CrmIntakeKeysCard.vue`, `CrmIntakeSnippetCard.vue`, `W/app/utils/crmIntake.ts`, `W/app/pages/settings/apps/crm/intakes/[id]/edit.vue`, `W/stories/crm/settings/CrmIntake*.stories.ts`, `crmIntakeFixtures.ts`, `W/i18n/locales/ar/crm.json`, `W/i18n/locales/en/crm.json`, `docs/design-system/components.md` (rows 630-633)
- Test: modify `W/app/utils/__tests__/crmIntake.test.ts`, `W/app/components/crm/settings/__tests__/crmIntakeForm.test.ts`, `W/app/pages/__tests__/crmSettingsPage.test.ts`

**Interfaces:**
- Consumes: `useIntegrationSites` and `integrationKeyPrefixLabel(prefix)` (D1); Task A's `CrmIntake` and `IntegrationKey` without the removed fields.
- Produces:
  - `crmIntake.ts`: `crmIntakeSiteForms(sites, intakeId) -> {siteId, siteName, formName, turnstileSiteKey}[]` (rows of `crm.lead_form`'s `crm_form_ids` whose intake is this one); `crmIntakeSnippet({origin, siteKey, formName, labels})` adds `form` to the posted body unless it is `default`; `CRM_INTAKE_TURNSTILE_CONNECT`, `humanCheckOf` and the per-client draft field go.
  - Intake page: a `server` intake shows the form and `CrmIntakeKeysCard` (secret keys, as today). A `web_form` intake shows the form, `CrmIntakeSitesCard` (each site and form that sends here, linking to `/settings/integrations/sites/<id>`; empty state with a button to `/settings/integrations/sites/new`) and `CrmIntakeSnippetCard` for the chosen form.

- [ ] **Step 1: Write the failing tests**

```ts
it('lists the site forms that send to this intake and no other')
it('adds form to the snippet body for a named form and omits it for default')
it('builds an intake body without human_check and per_client_limit_per_minute')
it('a web form page shows the sites card and no keys card; a server page the reverse')
```

- [ ] **Step 2: Run them and see them fail**

Run: `npm -w apps/web run test -- app/utils/__tests__/crmIntake.test.ts` -> FAIL (`crmIntakeSiteForms` is not exported).

- [ ] **Step 3: Implement the helpers, the new card, the three edited components and the page**
- [ ] **Step 4: Run the checks**

Run: `npm -w apps/web run test` -> all pass.
Run: `npm -w apps/web run lint` -> exit 0 (in a lane, prepare the Nuxt types first as `docs/parallel-work.md` says).
Run: `python3 -B tools/ui_policy.py`, `python3 -B tools/ui_inventory.py --check`, `node tools/ui_catalog.mjs --check` -> each exit 0.
Run: `rg -n "human_check_available|turnstile_site_key|per_client_limit|BROWSER_SAFE_SCOPES" apps/web packages/contracts/src` -> no match.

- [ ] **Step 5: Report changed files**

Intended commit subject: `feat(web): show an intake's websites instead of its browser keys`

### Task E: Rule files, documents and the API surface (orchestrator)

**Profile:** shared files, owned by the orchestrator, after B4, C and D2. No capability, feature, setting, schema, locale key or story of its own.

**Files:**
- Modify: `AGENTS.md` (the "no backward-compatibility obligation" paragraph near line 94 gains the website-routes exception of spec 5.4.7, owner-approved 2027-01-01; the "Publishable keys" contract near lines 341-343 names the site binding, the site's components and the write-only human check), `REVIEW.md` (line 68, same rewording), `docs/superpowers/specs/2026-12-21-integration-keys-and-events-contract.md` (the site-key exception to scopes fixed at create and the site binding of publishable keys), `odoo-addons/liwan_integrations_sa/README.md`, `odoo-addons/liwan_crm/README.md`, `tools/route_gate_allowlist.json` (the reason of `POST /api/v1/integration/crm/leads` names the site form for a publishable key), `docs/migrations.md` (pre-release checks for S `19.0.1.8.0` and C `19.0.1.17.0`: the query of spec 9.6, what stops the upgrade and how to clear it, and that a stored policy without `integrations.sites` must be granted again), `docs/operations/environment-bringup.md` (the lead-intake row near line 712: the key belongs to a website record), `docs/api/openapi.json`, `docs/api/route-capabilities.json` (generated)

**Interfaces:**
- Consumes: the final routes and contracts. Produces: nothing.

- [ ] **Step 1: Edit the rule files and documents, each summary together with its owning reference**
- [ ] **Step 2: Regenerate the API documents**

Run: `python3 -B tools/api_surface.py`, then `python3 -B tools/api_surface.py --check` -> exit 0.

- [ ] **Step 3: Run the whole-PR checks**

Run: `npm test` -> exit 0.
Run: `npm run test:odoo -- --addons liwan_integrations_sa,liwan_crm` -> exit 0, `0 failed, 0 error(s) of N tests`.
Run: `python3 -B tools/arch_policy.py --base origin/main` and `python3 -B tools/sudo_gate.py --base origin/main` -> both exit 0.
Run: `python3 -B tools/docs_policy.py` -> exit 0.

- [ ] **Step 4: Commit each task's files, then hand the PR to the independent review and the tester**

Intended commit subject: `docs(docs): record the site binding of publishable keys`
