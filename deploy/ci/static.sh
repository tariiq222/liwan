#!/usr/bin/env bash
# CI stage: static checks (lint, policies, Python and Node unit tests), in six independent parts.
#   deploy/ci/static.sh            run every part in order (the local full check)
#   deploy/ci/static.sh <part>     run one part: policies | deploy | deploy-restore | deploy-restore-upgrade | deploy-slow | tests
# The workflow runs the parts as the matrix of one `static` job, so the stage passes only when every part passes.
# CI_BASE_REF is the commit the change is compared with; the workflow supplies it.
set -euo pipefail
cd "$(dirname "$0")/../.."
BASE_REF="${CI_BASE_REF:-origin/main}"
PARTS=(policies deploy deploy-restore deploy-restore-upgrade deploy-slow tests)
# The shell locale tests (deploy/utf8_locale.py) run in several parts; on CI one that cannot run fails instead of skipping.
if [ "${GITHUB_ACTIONS:-}" = true ]; then export LIWAN_REQUIRE_UTF8_LOCALE=1; fi

DEPENDENCIES_INSTALLED=false
install_dependencies() {
  # The setup action has already run `npm ci --ignore-scripts` on the runner; only a local caller needs it here,
  # and once for all the parts it runs.
  if [ "${GITHUB_ACTIONS:-}" != true ] && [ "$DEPENDENCIES_INSTALLED" = false ]; then
    npm ci --ignore-scripts
    DEPENDENCIES_INSTALLED=true
  fi
}

install_python_packages() {
  # The third-party modules the Python unit tests import: PyYAML parses Compose files, deploy/tiktok_webhook.py uses
  # requests (the version of deploy/odoo/requirements-python312-linux.txt). CI uses the interpreter prepared by the
  # setup action; local callers supply both in their own test environment.
  if [ "${GITHUB_ACTIONS:-}" = true ]; then
    python3 -m pip install --quiet pyyaml==6.0.3 requests==2.34.2
  fi
}

# The deploy/test_*.py files that take minutes have parts of their own: deploy-restore, deploy-restore-upgrade and deploy-slow each
# run one group. The deploy part runs every other file the glob finds, so a new file runs without an entry here. The first glob
# leaves out the names that begin with a `u` after `restore_`: the upgrade file has a group to itself.
DEPLOY_RESTORE_TESTS=(deploy/test_workspace_restore_[!u]*.py deploy/test_restore_original.py)
DEPLOY_RESTORE_UPGRADE_TESTS=(deploy/test_workspace_restore_upgrade.py)
DEPLOY_SLOW_TESTS=(
  deploy/test_ci_stages.py
  deploy/test_commercial_edge.py
  deploy/test_edge_rate_limit.py
)

# Leaves in DEPLOY_TESTS the deploy/test_*.py files of no group. Fails on an entry that is no such file (a renamed
# file, or a glob that matched nothing and so stayed as written) and on a file that two groups have.
split_deploy_tests() {
  DEPLOY_TESTS=(deploy/test_*.py)
  local grouped index
  for grouped in "${DEPLOY_RESTORE_TESTS[@]}" "${DEPLOY_RESTORE_UPGRADE_TESTS[@]}" "${DEPLOY_SLOW_TESTS[@]}"; do
    for index in "${!DEPLOY_TESTS[@]}"; do
      if [ "${DEPLOY_TESTS[$index]}" = "$grouped" ]; then
        unset "DEPLOY_TESTS[$index]"
        continue 2
      fi
    done
    echo "static.sh: $grouped of the deploy test groups is no deploy/test_*.py file, or is listed twice" >&2
    return 1
  done
}

# The Python unit tests of the deploy and release code, without the files of the groups.
deploy() {
  split_deploy_tests
  install_python_packages
  PYTHONPATH=deploy python3 -B -m unittest "${DEPLOY_TESTS[@]}"
  # The environment templates live in their own package, so `deploy/test_*.py` does not
  # match them; run it explicitly or its checks silently never execute in CI.
  PYTHONPATH=deploy python3 -B -m unittest discover -s deploy/environments -t . -p 'test_*.py'
  # The release command lives in its own package too (deploy/release/README.md).
  python3 -B -m unittest discover -s deploy/release -t . -p 'test_*.py'
  # The stack renderer and its golden captures; the cases that need the docker CLI skip when it is absent.
  python3 -B -m unittest discover -s deploy/stack -t . -p 'test_*.py'
}

# The restore commands against a real PostgreSQL server.
deploy-restore() {
  split_deploy_tests
  PYTHONPATH=deploy python3 -B -m unittest "${DEPLOY_RESTORE_TESTS[@]}"
}

# The upgrade of a restored copy. It needs pgvector (the workflow's "Postgres extensions" step), node and the docker CLI, and fails on CI
# without one of them.
deploy-restore-upgrade() {
  split_deploy_tests
  PYTHONPATH=deploy python3 -B -m unittest "${DEPLOY_RESTORE_UPGRADE_TESTS[@]}"
}

# The stage scripts themselves and the real edge proxy.
deploy-slow() {
  split_deploy_tests
  install_python_packages
  PYTHONPATH=deploy python3 -B -m unittest "${DEPLOY_SLOW_TESTS[@]}"
}

# Python lint, repository policies, the Node and remaining Python unit tests, and the web type check.
policies() {
  ruff check odoo-addons
  install_python_packages
  python3 -B -m unittest tools/shared_saas_lifecycle/test_*.py
  python3 -B tools/catalog_check.py
  python3 -B tools/migration_guard.py --base "$BASE_REF"
  python3 -B tools/git_policy.py --base "$BASE_REF"
  python3 -B tools/arch_policy.py --base "$BASE_REF"
  python3 -B tools/undeclared_imports.py
  # The generated API files are checked in every pull request: the branch that changes a route regenerates them.
  python3 -B tools/api_surface.py --check
  python3 -B tools/semgrep_gate.py --base "$BASE_REF"
  # The retired product name stays out of the tree. The local checkout path keeps its folder name.
  python3 -B tools/forbidden_terms.py --terms tools/retired_terms.txt --exceptions tools/retired_terms_exceptions.txt \
    --allow-string /code/webvue
  # Report form, not `--check`: an unpublished liwan-* digest is the owner's pending registry decision, so
  # only that is reported here; a tag-only, drifted, missing or stale pin still fails, and this line starts
  # failing on unpublished entries too the moment production-images.json claims a registry account.
  python3 -B deploy/image_pins.py
  install_dependencies
  # Dependency advisories gate only a change to the dependency set; new advisories against an
  # unchanged set are reported by the daily audit workflow instead of failing unrelated PRs.
  if ! git diff --quiet "$(git merge-base "$BASE_REF" HEAD)" HEAD -- package.json package-lock.json ':(glob)**/package.json'; then
    npm run check:audit
  fi
  # Every deploy/shared/*.test.mjs runs (a new one is picked up by the glob); the isolation acceptance files that need a
  # built Nuxt server (isolation-matrix, operational-ssr, build-mode) run in the e2e-mock stage (deploy/ci/lib/tenancy-isolation.sh).
  node --test tools/test_frontend_benchmark.mjs
  node --import tsx --test deploy/demo/lab/guards.test.ts deploy/demo/lab/build.test.mjs
  node --test deploy/shared/*.test.mjs \
    tools/shared_isolation_acceptance/ssr-boundary.test.mjs tools/shared_isolation_acceptance/acceptance.test.mjs \
    tools/shared_isolation_acceptance/known-regressions.test.mjs tools/shared_isolation_acceptance/t17-image-negative.test.mjs
  PYTHONPATH=deploy/shared python3 -B -m unittest deploy/shared/test_odoo_config.py deploy/shared/test_assets.py deploy/shared/test_dbselect.py
  # The control-plane runtime tests drive the local-runtime scripts with fake docker/lsof/npm/curl and the Node on PATH (no Docker, database or fixed port).
  # The host monitor grant tests also start a private cluster from the runner's PostgreSQL 16; on CI missing binaries fail instead of skipping.
  if [ "${GITHUB_ACTIONS:-}" = true ]; then export LIWAN_TEST_PG_BIN=/usr/lib/postgresql/16/bin; fi
  python3 -B -m unittest deploy/control-plane/test_*.py
  PYTHONPATH=tools/documents_acceptance python3 -B -m unittest tools/documents_acceptance/test_acceptance.py
  # The telephony package: the agent's tests (they put their own src on sys.path) and the renderer's. Neither tests
  # folder is a package, so each is discovered from its own directory rather than from the repository root.
  # On GitHub Actions, install apps/pbx-agent/requirements-dev.txt into an isolated temp venv so its pins cannot
  # overwrite ruff or collide with semgrep in the shared CI Python environment. The ubuntu-24.04 runner image already
  # ships PostgreSQL 16 (the workflow's "Postgres extensions" step only adds pgvector for another test); it runs the
  # hours upgrade test, and CI fails that test instead of skipping it.
  if [ "${GITHUB_ACTIONS:-}" = true ]; then
    (
      export PBX_REQUIRE_POSTGRES=1
      pbx_venv="$(mktemp -d)"
      trap 'rm -rf "$pbx_venv"' EXIT
      python3 -m venv "$pbx_venv"
      "$pbx_venv/bin/pip" install --quiet --require-hashes -r apps/pbx-agent/requirements-dev.txt
      PATH="$pbx_venv/bin:$PATH" python3 -B -m unittest discover -s apps/pbx-agent/tests -p 'test_*.py'
    )
  else
    python3 -B -m unittest discover -s apps/pbx-agent/tests -p 'test_*.py'
  fi
  python3 -B -m unittest discover -s deploy/telephony/tests -p 'test_*.py'
  # The shared edge snippet; its Caddy probe builds the pinned proxy image and skips when docker cannot.
  python3 -B -m unittest discover -s deploy/telephony/edge -p 'test_*.py'
  # The web app type check (vue-tsc --build) over the Nuxt types that `nuxt prepare` generates.
  npm -w apps/web run postinstall
  # The cold vue-tsc --build reached ~8.2 GB (heap out of memory, exit 250) at the old 8 GB cap, so the cap is 12 GB, the value local lanes use; the workflow adds a swapfile on top of the runner's RAM.
  NODE_OPTIONS=--max-old-space-size=12288 npm -w apps/web run lint
}

# `npm test` and the contracts type check: the tools tests and every workspace's unit tests. Web browser tests drive Chromium, so only this part installs it.
tests() {
  install_dependencies
  npm -w apps/web run postinstall
  npm -w apps/vendor-admin run postinstall
  npx playwright install chromium
  if [ "${GITHUB_ACTIONS:-}" = true ]; then
    # tools/test_addon_readme_rst.py (run by npm test) renders the addon READMEs the way Odoo does; the version is the pin of deploy/odoo/requirements-python312-linux.txt.
    python3 -m pip install --quiet docutils==0.23.1
  fi
  npm -w packages/contracts run build
  NODE_OPTIONS=--max-old-space-size=4096 npm test
}

part="${1:-all}"
case "$part" in
  all) for each in "${PARTS[@]}"; do "$each"; done ;;
  policies | deploy | deploy-restore | deploy-restore-upgrade | deploy-slow | tests) "$part" ;;
  *) echo "usage: static.sh [policies|deploy|deploy-restore|deploy-restore-upgrade|deploy-slow|tests]" >&2; exit 2 ;;
esac
