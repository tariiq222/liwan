# Turnstile and human-check move (PR1) Implementation Plan

> **For agentic workers:** Use the subagent-driven-development skill, task by task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move the Turnstile provider, its use, the machine identity's access rows and rules and the human-check helper from `liwan_crm` to `liwan_integrations_sa`, without changing what the lead form does.

**Architecture:** The shared service becomes the owner. `providers/turnstile.py` joins `providers.MODULES`, so the service's generic probe serves it and CRM's probe override goes. The provider and the use are defined in the service's own registry. The four security records keep their database rows: an `liwan_integrations_sa` pre-migration takes their xml ids over before its data files load. CRM still chooses the connection (`_liwan_turnstile_connection`) and the order of its checks; PR2 replaces both.

**Tech Stack:** Odoo 19 Community (Python), `hand_over_xml_ids` of `liwan_api`, vitest for one locale test.

**Spec:** `docs/superpowers/specs/2027-01-01-site-connection-foundation-design.md` (sections 8 item 5, 9.5, 9.9).

Prefixes below: S = `odoo-addons/liwan_integrations_sa`, C = `odoo-addons/liwan_crm`. Lane: `/Users/tariq/code/liwan/.worktrees/flow-board`, branch `api-site-connect`.

## Global Constraints

- Four checks (spec section 6), as they apply to this PR:
  1. Options as settings: nothing varies; this PR adds no setting.
  2. Links: S (rank 3) owns the provider, the use and the rows; C (rank 4) depends on S directly; no bridge, no application import.
  3. Base and modules: no new module. The use's feature becomes `integrations.enabled` (was `crm.enabled`).
  4. Architecture: one owner per file; C keeps no copy of the provider, the use, the rows or the helper; no alias for the old use key.
- Names: provider code `turnstile`; use key `turnstile.human_check` (was `crm.turnstile`); owner `liwan_integrations_sa`.
- Versions: S `19.0.1.6.0` -> `19.0.1.7.0` with `migrations/19.0.1.7.0/pre-take-over-turnstile-access.py`; C `19.0.1.15.0` -> `19.0.1.16.0` with `migrations/19.0.1.16.0/README.md` (one sentence: its Turnstile rows and rules went to `liwan_integrations_sa`, which took their xml ids over).
- The four xml ids keep their names and rows: `access_liwan_integration_connection_integration_key`, `access_liwan_integration_secret_integration_key`, `rule_liwan_integration_connection_turnstile_integration_key`, `rule_liwan_integration_secret_turnstile_integration_key`.
- Connection rows do not change. No `sudo()` is added. The human check fails closed. Every refusal of the lead route stays the same 404.
- Accepted visible changes (spec 9.5): Turnstile is offered to a tenant with integrations on and CRM off; the use's label no longer names CRM.
- Sensitive path: clean independent review and a tester pass before push (`docs/agents/integration-rules.md`).
- Implementers do not commit; each task ends by reporting changed files. Every Python file starts with the Odoo licence line. Odoo tests run only through `npm run test:odoo` on a scratch database, never on `liwan_dev` or `odoo19`.

## Review Focus

1. A database where `liwan_crm` never held the four xml ids (CRM not installed, or the migration runs twice): the upgrade must pass and leave one row per record. Test in Task 1 (`test_running_it_again_changes_nothing`, `test_nothing_to_take_over_is_not_an_error`).
2. The machine identity after the rows move: it must still read no Meta, Twilio or other provider's connection or secret, and no Turnstile connection in state `error` or `disabled`. Test in Task 1 (`test_the_identity_reads_only_the_connected_turnstile_connection_of_its_company`).
3. A caller still using the old use key `crm.turnstile`: it must get the "not registered" error, not a silent pass. Test in Task 1 (`test_the_old_use_key_is_gone`).
4. Odoo replays a lead request after a serialization failure: Cloudflare is asked once and a failed verdict stays failed. The passed-verdict replay is tested in C by `test_a_replayed_request_asks_cloudflare_and_charges_the_intake_once` (`odoo-addons/liwan_crm/tests/test_crm_lead_intake.py`), and the refused-verdict replay in S by `test_a_replayed_request_keeps_a_refused_verdict` (`odoo-addons/liwan_integrations_sa/tests/test_integrations_human_check.py`). Both must pass unchanged but for the patched path.
5. A tenant with CRM off and integrations on connects Turnstile: the connection test must reach Cloudflare through the generic probe. Test in Task 1 (`test_the_generic_probe_serves_turnstile`).

---

## Order

- Task 1 -> Task 2: same writer, both edit `C/controllers/lead_intake.py`.
- Task 3 runs in parallel with Tasks 1 and 2 (web files only; it needs only the use key name above).
- Task 4 waits for Task 1 (it names the moved file's new path).

### Task 1: Provider, use and access rows move to the shared service

**Profile:** layer Odoo; owners S (shared service) and C (application), one writer for both. Capability checked: none new (`integrations.manage` on the existing connection routes). Feature key: the use moves to `integrations.enabled`. Settings added: none. Schema: four xml ids change owner; S `19.0.1.7.0` pre-migration, C `19.0.1.16.0` README. Locale keys: none here (Task 3). Story: none.

**Files:**
- Move: `C/providers/turnstile.py` -> `S/providers/turnstile.py` (content unchanged)
- Delete: `C/providers/__init__.py`, `C/models/integration_connection.py`
- Create: `S/migrations/19.0.1.7.0/pre-take-over-turnstile-access.py`, `C/migrations/19.0.1.16.0/README.md`
- Modify (S): `providers/__init__.py`, `models/constants.py`, `models/registry.py`, `security/ir.model.access.csv`, `security/integrations_rules.xml`, `__manifest__.py`, `README.md`
- Modify (C): `models/__init__.py`, `models/integration_registry.py`, `models/crm_lead_intake.py`, `controllers/lead_intake.py`, `security/ir.model.access.csv` (rows 28-29 go), `security/crm_settings_rules.xml` (lines 25-39 go), `__manifest__.py`, `README.md`
- Test: create `S/tests/test_integrations_turnstile.py`, `S/tests/test_turnstile_handover_migration.py`; modify `S/tests/test_integration_keys_auth.py` (the granted-models list at line 686), `C/tests/test_crm_lead_intake.py`

**Interfaces:**
- Consumes: `hand_over_xml_ids(env, source, target, names)` from `odoo.addons.liwan_api.models.removed_addons`.
- Produces:
  - `S/models/constants.py`: `TURNSTILE_PROVIDER = 'turnstile'`, `HUMAN_CHECK_USE = 'turnstile.human_check'`.
  - `odoo.addons.liwan_integrations_sa.providers.turnstile`: `verify(secret_key, token, remote_ip=None) -> {'success', 'hostname', 'error_codes'}`, `probe(external_id, credentials) -> str`; registered as `providers.MODULES['turnstile']`.
  - Provider definition in `S/models/registry.py`: the CRM dict unchanged but `'owner': OWNER`. Use definition: `{'key': HUMAN_CHECK_USE, 'provider': TURNSTILE_PROVIDER, 'owner': OWNER, 'feature_key': FEATURE, 'scopes': (), 'webhook_path': None}`.
  - `C/models/crm_lead_intake.py` keeps `_liwan_turnstile_connection()` (unchanged result), importing `TURNSTILE_PROVIDER` from S; its own `TURNSTILE_PROVIDER` and `TURNSTILE_USE` constants go.

- [ ] **Step 1: Write the failing tests in S**

`S/tests/test_integrations_turnstile.py` (class on `LiwanIntegrationsCase`, tags `post_install`, `-at_install`, `liwan`; `VERIFY = 'odoo.addons.liwan_integrations_sa.providers.turnstile.verify'`):

```python
def test_turnstile_is_a_provider_and_a_use_of_this_service(self):
    provider = registry._liwan_provider_map()['turnstile']
    assert (provider['auth'], provider['secrets'], provider['owner']) == ('keys', ('secret_key',), 'liwan_integrations_sa')
    use = registry._liwan_use_map()['turnstile.human_check']
    assert (use['provider'], use['owner'], use['feature_key']) == ('turnstile', 'liwan_integrations_sa', 'integrations.enabled')
    assert connection._liwan_access('turnstile.human_check')['secret_key'] == SECRET_KEY

def test_the_old_use_key_is_gone(self):
    assert 'crm.turnstile' not in registry._liwan_use_map()
    with self.assertRaises(UserError): connection._liwan_access('crm.turnstile')

def test_the_generic_probe_serves_turnstile(self):
    # pending connection; verify patched: error_codes ('invalid-input-response',) -> connected, label 'Cloudflare Turnstile';
    # ('invalid-input-secret',) -> state 'error'; ProviderError -> _liwan_test() is False

def test_a_manager_connects_turnstile_through_the_connection_route(self):
    # POST /api/v1/integrations/connections {'provider': 'turnstile', ...} -> 201, state 'connected', secret absent from the body

def test_the_identity_reads_only_the_connected_turnstile_connection_of_its_company(self):
    # as the machine user pinned to one company: search([]) == its Turnstile connection; a Meta connection, another
    # company's Turnstile connection and this one in state 'error' are absent; secrets.connection_id == the connection
```

`S/tests/test_turnstile_handover_migration.py` (pattern of `S/tests/test_integrations_migration.py`; `PREVIOUS = '19.0.1.6.0'`):

```python
def test_the_four_xml_ids_change_owner_and_keep_their_rows(self):
    # give the four ir.model.data rows back to module 'liwan_crm', remember res_id, run migrate(cr, PREVIOUS):
    # each env.ref('liwan_integrations_sa.<name>').id equals the remembered res_id; 'liwan_crm' holds none
def test_running_it_again_changes_nothing(self): ...
def test_nothing_to_take_over_is_not_an_error(self): ...   # rows already owned by S
def test_a_fresh_install_runs_nothing(self): ...           # migrate(cr, None) with rows under 'liwan_crm' leaves them
```

In `S/tests/test_integration_keys_auth.py` rename `test_the_addon_grants_the_identity_keys_counters_and_modules_only` to `test_the_addon_grants_the_identity_keys_counters_modules_and_turnstile` and add `liwan.integration.connection` and `liwan.integration.secret` to the expected list.

- [ ] **Step 2: Run them and see them fail**

Run: `npm run test:odoo -- --addons liwan_integrations_sa --no-dependents`
Expected: FAIL, the new tests error on `KeyError: 'turnstile.human_check'` and the missing migration file.

- [ ] **Step 3: Move the provider and register it in S**

`git mv` the provider file; add `turnstile` to `providers/__init__.py` (`MODULES`); add the two constants, the provider definition and the use definition as the Interfaces block gives them. Delete `C/models/integration_connection.py` with its import, and the provider and use methods of `C/models/integration_registry.py` (the two key scopes and the binding options stay). Point `C/controllers/lead_intake.py` and `C/models/crm_lead_intake.py` at the S module and constants.

- [ ] **Step 4: Move the two ACL rows and the two rules, with the migration**

Rows and rules go into S's own files under the same ids (ACL `name` texts and rule names drop the "CRM" wording; model refs become local `model_liwan_integration_connection`, `model_liwan_integration_secret`; group `group_integration_key`; domains unchanged). `pre-take-over-turnstile-access.py`: licence line, `if not version: return`, one `hand_over_xml_ids(env, 'liwan_crm', 'liwan_integrations_sa', NAMES)` call. Bump both manifests; write the C README.

- [ ] **Step 5: Update the C tests and both READMEs**

In `C/tests/test_crm_lead_intake.py`: `VERIFY` and the `turnstile` import point at S; delete the four tests S now owns (`test_the_machine_identity_reads_the_turnstile_connection_of_its_company_only`, `test_turnstile_is_a_registered_provider_with_one_secret`, `test_the_connection_test_asks_cloudflare_whether_the_secret_is_accepted`, the connection half of `test_a_manager_of_integrations_connects_turnstile_through_the_connection_route`; its key-scope half stays under a name that says so). READMEs: the Turnstile paragraphs move from C (lines 51-57, 106-111) to S.

- [ ] **Step 6: Run the checks**

Run: `npm run test:odoo -- --addons liwan_integrations_sa,liwan_crm`
Expected: exit 0, result line `0 failed, 0 error(s) of N tests` with N > 0.
Run: `ruff check odoo-addons/liwan_integrations_sa odoo-addons/liwan_crm` -> `All checks passed!`
Run: `rg -n "crm\.turnstile|liwan_crm\.providers|liwan_crm/providers" odoo-addons` -> no match.

- [ ] **Step 7: Report changed files**

Intended commit subject: `refactor(api): move the Turnstile provider and access to integrations`

### Task 2: Human-check helper moves to the shared service

**Profile:** layer Odoo; owners S and C, same writer as Task 1. Capability: none (machine route). Feature: `integrations.enabled` through `_liwan_access(HUMAN_CHECK_USE)`. Settings, schema, locale keys, story: none.

**Files:**
- Create: `S/controllers/human_check.py`
- Modify: `S/controllers/__init__.py`, `C/controllers/lead_intake.py`
- Test: create `S/tests/test_integrations_human_check.py`; modify `C/tests/test_crm_lead_intake.py` (logger name in `test_the_human_check_fails_closed`)

**Interfaces:**
- Consumes: Task 1's `HUMAN_CHECK_USE` and `providers.turnstile.verify`; `once_per_request` of `S/models/ir_http.py` and `client_address(httprequest)` of `odoo-addons/liwan_api/models/client_address.py`.
- Produces: `verify_human(key, token, connection) -> None` in `odoo.addons.liwan_integrations_sa.controllers.human_check`. It raises `ApiError(422, 'invalid', 'the human check failed', field='human_check')` unless Cloudflare accepts `token` for a host of `key.allowed_origins`. The verdict is asked once per request (`once_per_request('liwan_integration_human_check', key.id, ...)`). It fails closed on: an empty token, an empty `connection`, a `UserError` from `_liwan_access`, a `ProviderError`, and any other exception (logged at WARNING by class name on logger `odoo.addons.liwan_integrations_sa.controllers.human_check`).

- [ ] **Step 1: Write the failing tests**

`S/tests/test_integrations_human_check.py`, with a test route in the file as `S/tests/test_integration_keys_auth.py` does (`/api/v1/integration/test/human/<int:record_id>`, scope `test_keys.bound`, `cors=True`, body `{'token': ...}`, calls `verify_human(key, token, <the company's connected Turnstile connection>)`):

```python
def test_a_passed_check_for_an_allowed_host_lets_the_request_through(self): ...   # 200
def test_a_hostname_outside_the_allowed_origins_fails(self): ...                  # 422, field 'human_check'
def test_no_token_no_connection_and_a_down_provider_fail_closed(self): ...        # each 422; verify not called without a token
def test_an_unexpected_failure_is_logged_by_class_only(self): ...                 # assertLogs(<S logger>, 'WARNING'); 422
def test_the_check_passes_the_secret_the_token_and_the_client_address(self): ...  # verify.assert_called_once_with(SECRET_KEY, 'tok', <address>)
```

- [ ] **Step 2: Run them and see them fail**

Run: `npm run test:odoo -- --addons liwan_integrations_sa --no-dependents`
Expected: FAIL with `ModuleNotFoundError: ...controllers.human_check`.

- [ ] **Step 3: Implement `verify_human` and switch C to it**

Move the bodies of `_human_verdict` and `_verify_human` out of `C/controllers/lead_intake.py`; the connection becomes a parameter. C deletes `_invalid_human_check`, `_human_verdict`, `_verify_human`, `HUMAN_CHECK_SLOT`, the logger and the imports only they used; `_check_limits` calls `verify_human(key, token, request.env[INTAKE_MODEL]._liwan_turnstile_connection())` in the same place of the order (client, human check, key, intake).

- [ ] **Step 4: Run the checks**

Run: `npm run test:odoo -- --addons liwan_integrations_sa,liwan_crm`
Expected: exit 0, `0 failed, 0 error(s) of N tests`, N > 0.
Run: `python3 -B tools/arch_policy.py --base origin/main` -> exit 0. Run: `python3 -B tools/sudo_gate.py --base origin/main` -> exit 0.

- [ ] **Step 5: Report changed files**

Intended commit subject: `refactor(api): move the human-check helper to integrations`

### Task 3: Locale key of the renamed use

**Profile:** layer web; owner `apps/web/i18n/locales/{ar,en}/integrations.json` (integrations namespace); implemented by `frontend-theme`. Capability, feature, settings, schema, story: none. Locale keys: delete `integrations.use.crm.turnstile`; add `integrations.use.turnstile.human_check` (en: `Human check of website forms`; ar: `التحقق البشري لنماذج الموقع`).

**Files:**
- Modify: `apps/web/i18n/locales/ar/integrations.json`, `apps/web/i18n/locales/en/integrations.json`
- Test: `apps/web/app/pages/__tests__/settingsIntegrations.test.ts` (lines 175 and 179)

**Interfaces:**
- Consumes: the use key `turnstile.human_check` (Global Constraints). `integrationUseLabel` builds `integrations.use.<key>` unchanged.
- Produces: nothing other tasks use.

- [ ] **Step 1: Change the test first**

```ts
expect(Object.keys(locale.integrations.use.turnstile)).toEqual(['human_check'])
expect(locale.integrations.use.crm).toBeUndefined()
```
and the comment at line 179 names `odoo-addons/liwan_integrations_sa/models/registry.py`.

- [ ] **Step 2: Run it and see it fail**

Run: `npm -w apps/web run test -- app/pages/__tests__/settingsIntegrations.test.ts`
Expected: FAIL on `locale.integrations.use.turnstile` undefined.

- [ ] **Step 3: Move the key in both locale files**

- [ ] **Step 4: Run the checks**

Run: `npm -w apps/web run test -- app/pages/__tests__/settingsIntegrations.test.ts` -> PASS.
Run: `npm -w apps/web run lint` -> exit 0.

- [ ] **Step 5: Report changed files**

Intended commit subject: `refactor(web): name the Turnstile use after the integrations service`

### Task 4: Path mentions and whole-PR checks (orchestrator)

**Profile:** shared files, owned by the orchestrator. No capability, feature, setting, schema, locale key or story.

**Files:**
- Modify: `docs/operations/odoo-egress.md` (line 43), `tools/test_odoo_egress.py` (line 39, comment only): both name `odoo-addons/liwan_integrations_sa/providers/turnstile.py`.

**Interfaces:**
- Consumes: Task 1's new path. Produces: nothing.

- [ ] **Step 1: Edit the two mentions**
- [ ] **Step 2: Run the checks**

Run: `python3 -B -m unittest discover -s tools -p 'test_odoo_egress.py'` -> `OK`.
Run: `python3 -B tools/docs_policy.py` -> exit 0.
Run: `python3 -B tools/arch_policy.py --base origin/main` and `python3 -B tools/sudo_gate.py --base origin/main` -> both exit 0.
Run: `rg -n "liwan_crm/providers/turnstile" --glob '!docs/archive/**' --glob '!docs/superpowers/**' .` -> no match.

- [ ] **Step 3: Commit each task's files, then hand the PR to review**

Intended commit subject: `docs(docs): point the Turnstile egress host at its new owner`
