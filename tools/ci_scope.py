"""Choose the CI stages a change can affect; an added or edited path without a rule is an error.

    python3 -B tools/ci_scope.py --base <ref> [--commit <ref>] [--pull-request] [--stages | --modules]
    python3 -B tools/ci_scope.py --full [--stages]

Prints the stages selected for the files changed between the two refs and the rule behind each
changed path. With ``--stages`` it prints only the selected stage names as a JSON array, which
the ``scope`` job of ``.github/workflows/ci.yml`` feeds to the stage jobs. ``--full`` selects every
stage without reading a diff. This module is the only place the path-to-stage map lives. Every tracked
file matches a rule of ``RULES`` (tools/test_ci_scope.py); an added or edited path that matches none exits 1
and names it, so a new folder or tool gets its rule in the change that adds it. A deleted path without a rule
selects every stage, so a change can remove a file together with its rule.

``--pull-request`` narrows the selection for a pull request: the ``DEFERRED_STAGES`` are left to the
push to ``main`` and a full dispatch, except that ``image`` still runs when the change
touches a file that decides how an image builds (``feeds_image_build``), ``upgrade`` still runs when it
adds or edits a file under an addon ``migrations/`` directory (``feeds_upgrade``), and the Odoo stages reach only the release modules
the change affects (the changed addons plus every addon depending on them, and the addons whose tests read a
changed file of ``ODOO_TEST_INPUTS``; ``None`` means all of them, when any other changed path outside
``odoo-addons/`` feeds an Odoo stage). ``--modules`` prints that affected list
as comma-separated names (empty means every release module).
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from fnmatch import fnmatchcase
from pathlib import Path

import app_isolation
import odoo_shards

STAGES = ('static', 'ai-service', 'control-plane', 'vendor-admin', 'odoo',
          'odoo-app-standalone', 'odoo-bridge', 'upgrade',
          'restore-drill', 'image', 'e2e-mock', 'e2e-odoo', 'rtl-stories')
# Tools no non-static step of a pull request runs and no application code executes (checked with rg across
# `.github/`, deploy/, apps/, packages/ and odoo-addons/). The other tools have a rule of their own in RULES, and a new
# tool is refused until it is listed here or there.
STATIC_ONLY_TOOLS = (
    'tools/test_*', 'tools/ai_eval_catalog.py', 'tools/api_surface.py', 'tools/arch_baseline.json', 'tools/arch_documented_sudo.json',
    'tools/arch_facts.py', 'tools/arch_policy.py', 'tools/audit/*', 'tools/check_cp2_scratch.py', 'tools/check_fast.py',
    'tools/ci_not_run.json', 'tools/contract_fixtures.py', 'tools/contracts_jsonschema.mjs', 'tools/daily_qa.py',
    'tools/daily_qa_cases.py', 'tools/daily_qa_report.py', 'tools/dev_web.mjs',
    'tools/docs_policy.py', 'tools/documents_acceptance/*', 'tools/e2e_cron.py', 'tools/e2e_isolated.mjs',
    'tools/e2e_scenario_coverage.py', 'tools/e2e_scenario_readiness.py', 'tools/e2e_scenario_status.py', 'tools/e2e_tenant_state.py',
    'tools/finance_close_race.py', 'tools/forbidden_terms.py', 'tools/foundation_acceptance/*', 'tools/frontend_benchmark.mjs',
    'tools/git_policy.py', 'tools/hooks.py', 'tools/jev_review.mjs', 'tools/migration_guard.py', 'tools/new_app.py',
    'tools/new_app_templates/*', 'tools/no_external_refs.py', 'tools/npm-audit-ignore.txt', 'tools/npm_audit_gate.py',
    'tools/odoo_test.py', 'tools/perf/*', 'tools/project_readiness.py', 'tools/release_timings.py', 'tools/retired_terms.txt',
    'tools/retired_terms_exceptions.txt', 'tools/route_gate_allowlist.json', 'tools/route_gate_policy.py', 'tools/saas_e12/*',
    'tools/secret_guard.py', 'tools/semgrep_gate.py', 'tools/semgrep_rules.lock.json', 'tools/shared_acceptance_live/*',
    'tools/sudo_gate.py', 'tools/ts_loader.mjs', 'tools/ui_catalog.mjs', 'tools/ui_inventory.py', 'tools/ui_layer_baseline.mjs',
    'tools/undeclared_imports.py', 'tools/ui_policy.py', 'tools/ui_templates.mjs', 'tools/vendor_admin_local_check.mjs',
    'tools/worktree_lanes.py', 'tools/wt.py',
)
# The same for deploy/: operator commands, examples and drills that only the deploy tests of the static job read.
# `tools/catalog_check.py` also reads the release module lists of check_isolated.py, verification-checks.json and
# control-plane-outage/ when a control-plane test runs it; the static job runs that same check on the same files.
STATIC_ONLY_DEPLOY = (
    'deploy/test_*.py', 'deploy/ci/contract-fixtures.sh', 'deploy/ci/main-alert.sh', 'deploy/ci/publish.sh', 'deploy/ci/static.sh',
    'deploy/ci/lib/ci_gate.py', 'deploy/ci/lib/docs-static.sh', 'deploy/ci/lib/release_manifest.py',
    'deploy/ci/lib/web_candidate.py', 'deploy/ci/lib/web_qualification.py', 'deploy/ci/lib/web_publish.py',
    # The checkout/source run outside unit tests only on full staging-web dispatches, never PR/queue pass reuse.
    'deploy/ci/lib/web_checkout.py', 'deploy/ci/lib/web_evidence.py', 'deploy/ci/staging-web-source.json',
    'deploy/.env.example', 'deploy/branding.example.json', 'deploy/check_isolated.py', 'deploy/control-plane-outage/*', 'deploy/db/*',
    'deploy/demo/*', 'deploy/edge_recover.py', 'deploy/host_checks.py', 'deploy/idle_stop.py', 'deploy/loadtest/*',
    'deploy/recovery_bundle.py', 'deploy/rpo_rto_drill.py', 'deploy/seed_branding.py', 'deploy/seed_first_admin.py',
    'deploy/seed_legacy_policy.py', 'deploy/tiktok_webhook.py', 'deploy/utf8_locale.py', 'deploy/vendor-admin/env.example',
    'deploy/verification-checks.json',
)
# The recorded stock signatures of our private-method overrides are checked against the pinned Odoo checkout in the odoo
# stage only (deploy/ci/odoo.sh, shard 1); the static stage skips that test. The tool, its record and its test change
# rarely, so they run the odoo stage. Residual: `tools/arch_policy.py` changes often and stays static-only, so a change to
# the helpers the tool imports from it is checked on a pull request only by the tool's fixture tests in the static stage;
# the real-Odoo comparison then runs with the next change that reaches the odoo stage and on main.
ODOO_SIGNATURE_FILES = ('tools/odoo_override_signatures.py', 'tools/odoo_override_signatures.json',
                        'tools/test_odoo_override_signatures.py')
ISOLATION_STAGES = ('odoo-app-standalone', 'odoo-bridge')
ODOO_STAGES = ('odoo', *ISOLATION_STAGES)
# The stages that install LiwanOS on the pinned Odoo: its commit and Python packages, the pinned OCA addons, the
# commercial classification and the release list of `tools/catalog_check.py --release-modules`.
RELEASE_INSTALL_STAGES = (*ODOO_STAGES, 'upgrade', 'restore-drill', 'image', 'e2e-odoo')
# Files outside `odoo-addons/` that the tests of an addon open, with those addons. Such a file affects the tests of these
# addons alone, not of the addons that depend on them. The API recorder of `liwan_api` also opens the contract
# fixtures, but only in the contract-fixtures jobs, which run on main and in a full dispatch.
ODOO_TEST_INPUTS = (
    ('packages/commercial-contracts/fixtures/support-entry.json', ('liwan_platform',)),
    ('packages/contracts/fixtures/events/*', ('liwan_finance', 'liwan_integrations_sa', 'liwan_subscriptions')),
    ('packages/contracts/src/hr/__tests__/payroll-audit-actions.golden.json', ('liwan_hr',)),
    ('packages/contracts/src/pmo/__tests__/task-summary.golden.json', ('liwan_pmo',)),
    ('packages/contracts/src/tasks/__tests__/personal-task.golden.json', ('liwan_tasks',)),
    ('deploy/stack/odoo.conf.template', ('liwan_platform',)),
    ('docs/migrations.md', ('liwan_finance',)),  # a test runs the query the guide gives operators
)
# Slow, and about the merged result rather than one change: a pull request leaves them to the push to main.
DEFERRED_STAGES = ('upgrade', 'restore-drill', 'image')
# A pull request still builds and scans the images when it changes what decides how they build: a Dockerfile, a
# Compose file, `.dockerignore`, the image stage script, or a package lock the Dockerfiles install from.
IMAGE_BUILD_INPUTS = ('deploy/ci/image.sh', 'deploy/odoo/requirements-python312-linux.txt',
                      'apps/ai-service/requirements.txt', 'apps/ai-service/requirements-build.txt')
# `upgrade` installs the previous release and upgrades it with `-u` over every release module, so it is the only stage
# that executes a migration script. A manifest version bump must ship `migrations/<version>/` (tools/migration_guard.py),
# so the migrations path also covers a bump. The control-plane `schema_*.sql` files are not part of it; the `control-plane`
# stage runs on every change under `apps/control-plane/` and applies them to a fresh scratch database.
UPGRADE_INPUTS = ('odoo-addons/*/migrations/*',)
# The outbound scan the `ai-service` tests load from the platform addon to refuse an evaluation case (apps/ai-service/tests/evals).
AI_SERVICE_ADDON_INPUTS = ('odoo-addons/liwan_platform/outbound_terms.py', 'odoo-addons/liwan_platform/outbound_scan.py',
                           'odoo-addons/liwan_platform/data/sensitive_terms.json')
# The web and vendor-admin images build from these packages, so `image` is selected with them.
SHARED_PACKAGE_STAGES = ('control-plane', 'vendor-admin', 'image', 'e2e-mock', 'e2e-odoo', 'rtl-stories')
# The Nuxt application: its image, the mock build, the real-Odoo journeys and Storybook.
WEB_STAGES = ('image', 'e2e-mock', 'e2e-odoo', 'rtl-stories')
# The web build and its mocks parse the contracts; the control-plane tests read the event fixtures.
CONTRACT_STAGES = ('control-plane', *WEB_STAGES)
# apps/web templates, styles, locale JSON and static assets: the image bundles them and the mock build and Storybook
# render them. No control-plane test imports them. Real-Odoo journeys do render these templates; that coverage moves to
# the push to `main` (owner decision 2026-11-21). TypeScript modules in the same trees are not here: composables and
# utils import them, so they stay on the broad `apps/web/*` rule.
WEB_UI_STAGES = ('image', 'e2e-mock', 'rtl-stories')
# The Playwright specs and their support files run in the mock build, against real Odoo and on the Storybook build.
WEB_E2E_STAGES = ('e2e-mock', 'e2e-odoo', 'rtl-stories')
# The telephony package and its tenant effect: the static stage is the one that runs Python unit tests
# (`python3 -B -m unittest` in the `policies` part of deploy/ci/static.sh, and `npm test` in its `tests` part, which
# package.json points at `unittest discover -s tools`). No Odoo test, web build or browser journey reads them, and no image in
# deploy/production-images.json builds from these paths, so they never select `image` on a pull request.
TELEPHONY_STATIC = ('apps/pbx-agent/*', 'deploy/telephony/*',
                    'tools/shared_saas_lifecycle/tenant_telephony_effect.py')
UNMAPPED = '(no rule)'

# First match wins, so the paths that need every stage come first. `*` also crosses `/`, hence
# `dir/*` covers a whole tree. `static` is added to every selection and is not repeated here.
RULES = (
    # CI machinery: the workflow, its composite action, and the repository-wide inputs of every stage.
    ('.github/*', STAGES),
    ('tools/ci_scope.py', STAGES),
    ('tools/ci_stage_cache.py', STAGES),
    ('tools/ci_static_profile.py', STAGES),
    ('tools/e2e_seed.py', ('e2e-odoo',)),
    ('tools/odoo_shards.py', ODOO_STAGES),   # splits the odoo stage into its shards and an application into its parts
    # Before the static-only `tools/test_*`: the odoo stage runs these against its pinned Odoo checkout.
    *((path, ('odoo',)) for path in ODOO_SIGNATURE_FILES),
    ('tools/test_odoo_shards.py', ('odoo',)),
    ('tools/app_isolation.py', ISOLATION_STAGES),  # their matrices and isolation check
    # Its ranks name the applications and bridges of the isolation matrices, and odoo.sh takes the vendor root from it.
    ('tools/arch_layers.json', ODOO_STAGES),
    ('tools/catalog_check.py', STAGES),      # odoo, upgrade, restore-drill and image read --release-modules
    ('tools/upgrade_baseline.py', STAGES),   # the upgrade step
    ('tools/upgrade_log_guard.py', STAGES),  # the upgrade step
    ('tools/oca_addons.py', RELEASE_INSTALL_STAGES),
    # `catalog_check.py --release-modules` imports these three, so they come before the rest of the package.
    *((f'tools/liwan_cli/{name}.py', ('control-plane', *RELEASE_INSTALL_STAGES)) for name in ('__init__', 'cli', 'module_closure')),
    ('tools/liwan_cli/*', ('control-plane', 'image')),  # the control-plane image carries the package
    # The telephony package (apps/pbx-agent, deploy/telephony) and its tenant effect: `static` is the stage that runs
    # the Python unit tests (the `policies` part of deploy/ci/static.sh, and `npm test` in its `tests` part). Nothing here builds a telephony image,
    # starts Odoo, builds the web app or drives a browser. Before the lifecycle tools, which hold the effect.
    *((pattern, ()) for pattern in TELEPHONY_STATIC),
    # deploy/shared/test_dbselect.py starts its scratch PostgreSQL server with the class of this test in the odoo stage.
    ('tools/shared_saas_lifecycle/test_tenant_drop_effect.py', ('control-plane', 'odoo')),
    ('tools/shared_saas_lifecycle/*', ('control-plane',)),
    ('tools/shared_isolation_acceptance/*', ('e2e-mock',)),
    # deploy/, by the stage that reads the file. The runbook a control-plane test quotes comes before the other documents,
    # and a single file before its folder.
    ('deploy/control-plane/OPERATIONS.md', ('control-plane',)),
    ('deploy/*.md', ()),
    *((pattern, ()) for pattern in STATIC_ONLY_DEPLOY),
    ('deploy/ci/odoo*', ODOO_STAGES),
    ('deploy/ci/lib/odoo-isolation.sh', ODOO_STAGES),
    ('deploy/ci/lib/isolation-group.sh', ODOO_STAGES),
    ('deploy/ci/lib/tenancy-isolation.sh', ('e2e-mock',)),
    ('deploy/ci/lib/ai-service-audit.sh', ('ai-service',)),
    ('deploy/ci/upgrade_*_fixture.py', ('upgrade',)),
    *((f'deploy/ci/{stage}.sh', (stage,)) for stage in STAGES if stage != 'static' and stage not in ODOO_STAGES),
    *((path, RELEASE_INSTALL_STAGES) for path in (
        'deploy/classification.py', 'deploy/oca-addons.json', 'deploy/odoo/ODOO_COMMIT', 'deploy/odoo/requirements-python312-linux.txt')),
    ('deploy/odoo/*', ('upgrade', 'image')),
    ('deploy/security/*', (*ODOO_STAGES, 'image')),
    # The newest solution is the release list of every install, and the vendor admin tests read its features.
    ('deploy/catalog/solutions/*', ('control-plane', 'vendor-admin', *RELEASE_INSTALL_STAGES)),
    ('deploy/catalog/*', ('control-plane', 'image')),
    ('deploy/control-plane/*', ('control-plane', 'image')),
    ('deploy/environments/*', ('control-plane', 'image')),
    ('deploy/odoo_sizing.py', ('control-plane',)),  # imported by deploy/stack/render.py
    ('deploy/vendor-admin/Caddyfile.snippet', ('control-plane',)),  # odoo_sizing.py counts its rate limits
    ('deploy/stack/odoo.conf.template', ('control-plane', *ODOO_STAGES, 'image')),
    ('deploy/stack/*', ('control-plane', 'image')),
    ('deploy/shared/test_dbselect.py', ODOO_STAGES),
    ('deploy/shared/backup-binding.mjs', ('control-plane', 'restore-drill', 'image')),
    # The tenant isolation tests of e2e-mock put the guard in front of the built server.
    ('deploy/shared/guard.mjs', ('control-plane', 'image', 'e2e-mock')),
    ('deploy/shared/securityHeaders.mjs', ('control-plane', 'image', 'e2e-mock')),
    ('deploy/shared/*', ('control-plane', 'image')),
    # The effect gate the control-plane tests start imports these packages, and `python -m deploy.backup` is the restore drill.
    ('deploy/release/tenant_postgres.py', ('ai-service', 'control-plane', 'restore-drill')),
    *((pattern, ('control-plane', 'restore-drill')) for pattern in (
        'deploy/__init__.py', 'deploy/alerts.py', 'deploy/s3_client.py', 'deploy/backup/*', 'deploy/release/*', 'deploy/restore/*')),
    ('deploy/ai/*', ('ai-service',)),
    ('deploy/ai-egress/*', ('ai-service', 'image')),
    *((pattern, ('image',)) for pattern in (
        'deploy/image_pins.py', 'deploy/production-images.json', 'deploy/odoo-mail/*', 'deploy/proxy/*')),
    ('odoo-addons/*', STAGES),               # the Odoo steps, the image and the static ruff run
    # The vendor addon's tests run in the odoo stage beside every release module; the Odoo image copies the folder.
    ('vendor/odoo-addons/*', (*ODOO_STAGES, 'image')),
    ('vendor/web-layer/*', ('image',)),      # the vendor stage of apps/web/Dockerfile
    # Preserve each package's existing stages when adding the addon tests that read its fixtures.
    *((pattern, (*CONTRACT_STAGES, *ODOO_STAGES)) for pattern, _modules in ODOO_TEST_INPUTS if pattern.startswith('packages/contracts/')),
    *((pattern, (*SHARED_PACKAGE_STAGES, *ODOO_STAGES)) for pattern, _modules in ODOO_TEST_INPUTS if pattern.startswith('packages/commercial-contracts/')),
    ('packages/contracts/*', CONTRACT_STAGES),
    ('package.json', STAGES),
    ('package-lock.json', STAGES),
    ('.npmrc', STAGES),
    ('.nvmrc', STAGES),
    ('.dockerignore', STAGES),               # shapes the image build context
    # Two documents that tests of other stages read, before the documents only the static stage reads.
    ('docs/migrations.md', ODOO_STAGES),
    ('docs/operations/saas-commercial-runbook.md', ('control-plane',)),
    # Only the static stage reads these.
    ('*.md', ()),
    ('docs/*', ()),
    *((path, ()) for path in STATIC_ONLY_TOOLS),
    ('e2e/*', ()),
    ('e2e.config.ts', ()),
    ('.gitignore', ()),                      # no step reads it; tools/test_gitignore.py is static
    ('.claude/*', ()),                       # agent setup for local and cloud sessions; no CI step reads it
    ('ruff.toml', ('ai-service',)),          # the ai-service step lints with the nearest ruff config
    # Web paths a pull request narrows (owner decision 2026-11-21); the push to main still runs every stage. Vitest
    # runs in `static` (`npm test`), and no code outside a test folder imports `tests/` or `__tests__/`.
    ('apps/web/stories/*', ('rtl-stories',)),
    ('apps/web/e2e-rtl/*', ('rtl-stories',)),
    ('apps/web/e2e/*', WEB_E2E_STAGES),
    ('apps/web/tests/*', ()),
    ('apps/web/*/__tests__/*', ()),
    # The Nitro server is built into the image and the mock build, and the control-plane tests import it; the
    # Storybook build behind rtl-stories imports no `server/` file.
    ('apps/web/server/*', ('control-plane', 'image', 'e2e-mock', 'e2e-odoo')),
    # Presentation files only (.vue templates, styles, locale JSON, static assets). Any other file in these trees
    # (.ts, .mjs) falls through to the broad rule below.
    ('apps/web/app/components/*.vue', WEB_UI_STAGES),
    ('apps/web/app/pages/*.vue', WEB_UI_STAGES),
    ('apps/web/app/layouts/*.vue', WEB_UI_STAGES),
    ('apps/web/app/assets/*', WEB_UI_STAGES),
    ('apps/web/i18n/*.json', WEB_UI_STAGES),
    ('apps/web/public/*', WEB_UI_STAGES),
    # Configuration. The control-plane stage prepares the Nuxt types (deploy/control-plane/ci-test.sh) and a test reads
    # nuxt.config.ts; rtl-stories also runs Storybook specs on the default Playwright configuration.
    *((f'apps/web/{name}', ('control-plane', *WEB_STAGES)) for name in ('nuxt.config.ts', 'package.json', 'tsconfig.json')),
    ('apps/web/vitest.config.ts', ()),
    ('apps/web/playwright.config.ts', WEB_E2E_STAGES),
    ('apps/web/playwright.rtl.config.ts', ('rtl-stories',)),
    # Everything else (composables, middleware, plugins, shared): a composable reaches the real API.
    ('apps/web/*', WEB_STAGES),
    # Other applications and the shared packages they build from.
    # A control-plane test scans the source of the vendor console for a second spelling of the business time zone.
    ('apps/vendor-admin/app/*', ('control-plane', 'vendor-admin', 'image')),
    ('apps/vendor-admin/server/*', ('control-plane', 'vendor-admin', 'image')),
    ('apps/vendor-admin/*', ('vendor-admin', 'image')),
    ('apps/control-plane/*', ('control-plane',)),
    ('apps/ai-service/*', ('ai-service', 'image')),
    ('packages/ui/*', SHARED_PACKAGE_STAGES),
    ('packages/commercial-ui/*', SHARED_PACKAGE_STAGES),
    ('packages/commercial-contracts/*', SHARED_PACKAGE_STAGES),
)


class ScopeError(RuntimeError):
    """The changed files could not be read, or one of them has no rule."""


def matching_rule(path: str) -> tuple[str, tuple[str, ...]]:
    """The first rule of a path. One without a rule counts for every stage: a deleted file, or an input of the pass
    cache (tools/ci_stage_cache.py). ``require_rules`` refuses a path a change adds or edits."""
    for pattern, stages in RULES:
        if fnmatchcase(path, pattern):
            return pattern, stages
    return UNMAPPED, STAGES


def require_rules(paths: list[str]) -> None:
    """Refuse a change to a path no rule covers, instead of guessing the stages it needs."""
    unmapped = [path for path in paths if matching_rule(path)[0] == UNMAPPED]
    if unmapped:
        raise ScopeError(f'no rule matches {", ".join(unmapped)}; add a rule to RULES in tools/ci_scope.py '
                         'that names the stages reading it')


def stages_for(paths: list[str]) -> tuple[str, ...]:
    """The stages for a change, in pipeline order; `static` always runs."""
    selected = {'static'}.union(*(matching_rule(path)[1] for path in paths))
    return tuple(stage for stage in STAGES if stage in selected)


def odoo_test_readers(path: str) -> tuple[str, ...]:
    """The addons whose tests open this file from outside `odoo-addons/`."""
    return next((modules for pattern, modules in ODOO_TEST_INPUTS if fnmatchcase(path, pattern)), ())


def affected_modules(paths: list[str], release: list[str], addons: Path = app_isolation.ADDONS) -> list[str] | None:
    """The release modules the change can affect; None when it can affect all of them.

    A path feeding an Odoo stage from outside `odoo-addons/<addon>/` (CI machinery, deploy scripts, the
    release catalog) may affect every module, except a file only the tests of some addons read.
    """
    changed, readers = set(), set()
    for path in paths:
        if not set(matching_rule(path)[1]) & set(ODOO_STAGES):
            continue
        if modules := odoo_test_readers(path):
            readers.update(modules)
            continue
        parts = path.split('/')
        if parts[0] != 'odoo-addons' or len(parts) < 3:
            return None
        changed.add(parts[1])
    return sorted({*app_isolation.affected(changed, release, addons), *readers.intersection(release)})


def feeds_image_build(path: str) -> bool:
    """True for a file whose change can break an image build, whatever folder it sits in."""
    if any(fnmatchcase(path, pattern) for pattern in TELEPHONY_STATIC):
        return False
    name = path.rsplit('/', 1)[-1]
    return (name == 'Dockerfile' or name.startswith('Dockerfile.') or name == '.dockerignore'
            or (name.startswith(('docker-compose', 'compose')) and name.endswith(('.yml', '.yaml')))
            or any(fnmatchcase(path, pattern) for pattern in IMAGE_BUILD_INPUTS))


def feeds_upgrade(path: str) -> bool:
    """True for a file the `upgrade` stage runs: anything under an addon's `migrations/` directory."""
    return any(fnmatchcase(path, pattern) for pattern in UPGRADE_INPUTS)


def feeds_ai_service(path: str) -> bool:
    """True for an addon file the `ai-service` stage reads."""
    return path in AI_SERVICE_ADDON_INPUTS


def pull_request_stages(paths: list[str], affected: list[str] | None) -> tuple[str, ...]:
    """Keep nondeferred stages and run the Odoo test stages only when they have work.

    Addon files feed the Odoo stages and the real-Odoo browser suite before merge.
    The other stages selected by the broad addon rule run on main.
    """
    addon_files = [path for path in paths if path.startswith('odoo-addons/') and path.count('/') >= 2]
    selected = set(stages_for([path for path in paths if path not in addon_files]))
    if addon_files:
        selected.update((*ODOO_STAGES, 'e2e-odoo'))
    selected.difference_update(DEFERRED_STAGES)
    if any(feeds_image_build(path) for path in paths):
        selected.add('image')
    if any(feeds_upgrade(path) for path in paths):
        selected.add('upgrade')
    if any(feeds_ai_service(path) for path in paths):
        selected.add('ai-service')
    if affected is not None:
        runs = {'odoo': affected,
                'odoo-app-standalone': app_isolation.matrix('apps', only=affected),
                'odoo-bridge': app_isolation.matrix('bridges', only=affected)}
        selected -= {stage for stage, work in runs.items() if not work}
    return tuple(stage for stage in STAGES if stage in selected)


def changed_paths(repo: Path, base: str, commit: str, env: dict | None = None, *, deleted: bool = True) -> list[str]:
    """Files changed from base to commit; a rename counts as a delete plus an add. ``deleted=False`` leaves out the
    files commit no longer has."""
    kinds = [] if deleted else ['--diff-filter=d']
    try:
        listing = subprocess.check_output(
            ['git', '-C', str(repo), 'diff', '--name-only', '--no-renames', *kinds, '-z', base, commit],
            env=env, text=True, stderr=subprocess.PIPE)
    except (OSError, subprocess.CalledProcessError) as error:
        raise ScopeError(f'cannot list the files changed from {base} to {commit}: {error}') from error
    return sorted(filter(None, listing.split('\0')))


def merge_base(repo: Path, base: str, commit: str) -> str:
    try:
        return subprocess.check_output(['git', '-C', str(repo), 'merge-base', base, commit],
                                       text=True, stderr=subprocess.PIPE).strip()
    except (OSError, subprocess.CalledProcessError) as error:
        raise ScopeError(f'cannot find the merge base of {base} and {commit}: {error}') from error


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--base')
    parser.add_argument('--commit', default='HEAD')
    parser.add_argument('--full', action='store_true', help='select every stage without reading a diff')
    parser.add_argument('--pull-request', action='store_true',
                        help='select for a pull request: defer the slow stages, narrow the Odoo stages to the affected modules')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--stages', action='store_true', help='print only the selected stage names as a JSON array')
    output.add_argument('--modules', action='store_true',
                        help='print the affected release modules, comma-separated (empty: all); needs --pull-request')
    args = parser.parse_args(argv)
    if not args.full and not args.base:
        parser.error('--base is required unless --full is given')
    if args.full and args.pull_request:
        parser.error('--full and --pull-request exclude each other')
    if args.modules and not args.pull_request:
        parser.error('--modules needs --pull-request')
    paths = []
    if not args.full:
        try:
            # The merge brings in what commit changed since it left base, so preview from their merge base.
            base = merge_base(Path.cwd(), args.base, args.commit)
            require_rules(changed_paths(Path.cwd(), base, args.commit, deleted=False))
            paths = changed_paths(Path.cwd(), base, args.commit)
        except ScopeError as error:
            print(f'ci_scope: {error}', file=sys.stderr)
            return 1
    affected = None
    selected = STAGES if args.full else stages_for(paths)
    if args.pull_request:
        try:
            affected = affected_modules(paths, odoo_shards.tested_modules())
            selected = pull_request_stages(paths, affected)
        except (odoo_shards.ShardError, app_isolation.IsolationError) as error:
            print(f'ci_scope: {error}', file=sys.stderr)
            return 1
    if args.modules:
        print(','.join(affected or ()))
        return 0
    if args.stages:
        print(json.dumps(selected))
        return 0
    for path in paths:
        pattern, stages = matching_rule(path)
        print(f"{path}  <-  {pattern}  ->  {', '.join(('static', *stages)) if stages != STAGES else 'all'}")
    if args.pull_request:
        print(f"affected modules: {'all' if affected is None else ', '.join(affected) or 'none'}")
    print(f'{len(selected)} of {len(STAGES)} stages: {", ".join(selected)}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
