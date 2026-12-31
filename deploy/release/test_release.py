"""Tests for deploy/release/release.py with a fake command runner: no docker, git, psql or network is used."""
from __future__ import annotations

import base64
import contextlib
import errno
import fcntl
import fnmatch
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from deploy import alerts, odoo_sizing
from deploy.backup import lock as backup_lock
from deploy.backup.errors import BackupHeldError
from deploy.release import databases, demo_state, demo_template, pools, proof, release, tenant_upgrade
from deploy.stack import render as stack_render
from deploy.release.common import CommandFailed, Runner, make_log, read_env_file, sensitive_values, unsafe_shared_file
from deploy.release.test_image_prune import FakeDocker, image_id
from deploy.release.test_proof import fake_owner_lstat
from tools.shared_saas_lifecycle import tenant_drop_files

OLD = 'a' * 40
NEW = 'b' * 40
ANCIENT = '9' * 40
ANNOTATION_OBJECT = 'f' * 40
SECRET = 'db-password-never-logged'
BACKUP_SECRET = 'backup-token-never-logged'
TOKEN = 'ghcr-token-never-logged'
GITHUB_TOKEN = 'github-token-never-logged'
USER = 'release-reader'
REGISTRY = 'ghcr.io/tariiq222'
AMD64 = 'sha256:' + 'a' * 64
ARM64 = 'sha256:' + 'b' * 64
VENDOR_AMD64 = 'sha256:' + 'c' * 64  # the vendor builds have digests of their own, so a wrong pull shows
VENDOR_ARM64 = 'sha256:' + 'd' * 64
CUSTOMER_REFERENCES = ('liwan-guard', 'liwan-odoo', 'liwan-web')
VENDOR_REFERENCES = tuple(pools.VENDOR_IMAGES)
REFERENCES = CUSTOMER_REFERENCES + VENDOR_REFERENCES  # the release document lists every build, the vendor ones too
BUILDS = ''.join(f'{REGISTRY}/{name}\t{name}\t{name[6:]}\tDockerfile\t.\t\n' for name in REFERENCES) \
    + '-\tliwan-vendor-admin\tvendor-admin\tDockerfile\t.\t\n'
RELEASE_MANIFEST_IMAGE = {'odoo': 'liwan-odoo', 'web': 'liwan-web', 'guard': 'liwan-guard'}


def digests(reference):
    return ({'linux/amd64': VENDOR_AMD64, 'linux/arm64': VENDOR_ARM64} if reference in VENDOR_REFERENCES
            else {'linux/amd64': AMD64, 'linux/arm64': ARM64})


def document(commit, platforms=('linux/amd64',)):  # what publish.sh writes; other platform sets are reader coverage
    # `images` names the arm64 digest when a document lists arm64, else the amd64 one
    images = {reference: f"{REGISTRY}/{reference}@{digests(reference)['linux/arm64' if 'linux/arm64' in platforms else 'linux/amd64']}"
              for reference in REFERENCES}
    return {'schemaVersion': 1, 'commit': commit,
            'release': {'releaseId': f'r{commit[:12]}', 'liwanCommit': commit, 'odooCommit': 'd' * 40,
                        'images': {key: images[reference] for key, reference in RELEASE_MANIFEST_IMAGE.items()},
                        'assetsId': f'assets-{commit[:12]}', 'moduleVersions': {'liwan_core': '19.0.1.0', 'liwan_api': '19.0.1.0'},
                        'upgradeModules': ['liwan_core', 'liwan_api'], 'installModules': [],
                        'mode': 'infrastructure_maintenance', 'affectedServices': ['odoo'], 'aiStateVersion': '1',
                        'compatibilityEvidence': {'reviewer': 'unreviewed-ci', 'reference': 'run-1'},
                        'rollbackPolicy': {'oldWritesCompatible': False}},
            'images': images,
            'platforms': {reference: {name: digests(reference)[name] for name in platforms} for reference in REFERENCES}}


UPSTREAM_PROOF_URL = 'https://liwan-host.example/_liwan/release-proof/'
REPOSITORY = Path(release.__file__).resolve().parents[2]
RENDERED = release.RENDERED_MARKER + '\n'
POLICY = 'LIWAN_RELEASE_TAG_POLICY=highest\n'


def seed_stack(checkout):
    """The stack definition a real checkout holds: the release renders its own template, not the running code's."""
    for name in STACK_FILES:
        (checkout / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPOSITORY / name, checkout / name)
    # Distinct historical inventories: the old CP needs 109, the candidate needs 113.
    migrations = checkout / 'apps/control-plane/src/migrations'
    migrations.mkdir(parents=True, exist_ok=True)
    for version in range(1, (109 if checkout.name == OLD else 113) + 1):
        if version not in (40, 41):
            (migrations / f'schema_{version:03}.sql').write_text('SELECT 1;\n')


def seed_pre_stack(checkout):
    """A release folder made before the stack definition existed: no renderer, only its old compose files."""
    (checkout / 'deploy').mkdir(parents=True, exist_ok=True)
    (checkout / 'deploy/docker-compose.yml').write_text('services: {}\n')


def stub_renderer(checkout, marker, contract=1, require=None, manifest_name='stack.json'):
    """A renderer of its own that writes distinct markers into the bundle, as that release's code would."""
    render = checkout / 'deploy/stack/render.py'
    render.parent.mkdir(parents=True, exist_ok=True)
    for init in (checkout / 'deploy/__init__.py', checkout / 'deploy/stack/__init__.py'):
        init.write_text('')
    render.write_text(f"""import json, os, pathlib, sys
argv = sys.argv[1:]
out = pathlib.Path(argv[argv.index('--out') + 1])
env = [pathlib.Path(argv[i + 1]) for i, word in enumerate(argv) if word == '--env-file']
text = ''.join(path.read_text() for path in env)
if {require!r} and {require!r} not in text:
    sys.stderr.write('render: {require} is missing from the env file (true or false)\\n')
    raise SystemExit(1)
(out / 'compose.yml').write_text('marker {marker}\\n')
(out / 'sizing.env').write_text('SIZING_MARKER={marker}\\n')
(out / 'odoo.conf').write_text({release.RENDERED_MARKER!r} + '\\n[options]\\nmarker = {marker}\\n')
(out / {manifest_name!r}).write_text(json.dumps(dict(contract={contract!r}, compose='compose.yml', envFiles=['sizing.env'],
                                          odooConf='odoo.conf', projectDirectory='deploy')))
""")


STACK_FILES = ('deploy/__init__.py', 'deploy/odoo_sizing.py', 'deploy/release/__init__.py', 'deploy/release/common.py',
               'deploy/release/pools.py', 'deploy/stack/__init__.py', 'deploy/stack/render.py', 'deploy/stack/compose.yml',
               'deploy/stack/odoo.conf.template', 'deploy/stack/Caddyfile', 'deploy/control-plane/compose.production.yml',
               # The snippets the proxy mounts: the sizing plan reads their rate zones, so the render needs them.
               *(path.relative_to(REPOSITORY).as_posix()
                 for path in odoo_sizing.compose_commercial_caddy_snippets(REPOSITORY / 'deploy/stack/compose.yml')))


def write_smoke(checkout):
    smoke = checkout / 'deploy/odoo/upgrade_smoke.py'
    smoke.parent.mkdir(parents=True, exist_ok=True)
    smoke.write_text("print('UPGRADE_SMOKE_OK')\n")
    (checkout / release.CANARY_PROBE_SCRIPT).write_text("print('CANARY_PROBE_OK')\n")
    seed_stack(checkout)


class FakePostgres:
    """The set of existing databases; each statement fails like PostgreSQL would, and ON_ERROR_STOP stops the script."""

    SIZES = {'tenant_one': 5000, 'tenant_two': 7000, 'liwan_control': 1000}

    def __init__(self):
        self.databases = {'postgres', 'tenant_one', 'tenant_two', 'liwan_control'}
        self.restored = set()  # the tenant databases a restore made: it grants the runtime role CONNECT on each (tenant_isolation_sql)
        self.closed = set()  # databases that accept no connection
        self.tokens = None  # the rows of the table a run marks the cluster with, or no table; both services answer from this one
        self.oids = {}
        self.next_oid = 100
        self.control_versions = {}  # by database oid: swaps must move the schema with the actual database
        isolated = lambda: {'': {('TEMPORARY', False)}, 'liwan_ai': {('CONNECT', False)},  # noqa: E731
                            'odoo': {('CREATE', False), ('TEMPORARY', False), ('CONNECT', False)}}
        self.acls = {'postgres': None, 'liwan_control': None, 'tenant_one': isolated(), 'tenant_two': isolated()}

    def oid(self, name):
        if name not in self.oids:
            self.next_oid += 1
            self.oids[name] = self.next_oid
        return self.oids[name]

    def materialized(self, name):
        if self.acls.get(name) is None:
            self.acls[name] = {'': {('TEMPORARY', False), ('CONNECT', False)},
                               'odoo': {('CREATE', False), ('TEMPORARY', False), ('CONNECT', False)}}
        return self.acls[name]

    def acl_rows(self, name):
        acl = self.materialized(name) if name in self.databases else {}
        return sorted(f"{grantee}|{privilege}|{'t' if grantable else 'f'}"
                      for grantee, grants in acl.items() for privilege, grantable in grants)

    def change_acl(self, statement, names):
        acl = self.materialized(names[0])
        grantee = '' if statement.split(' WITH ')[0].endswith('PUBLIC') else names[-1]
        held = acl.setdefault(grantee, set())
        if statement.startswith('REVOKE ALL'):
            held.clear()
        elif statement.startswith('REVOKE'):
            held.discard(('CONNECT', False))
        else:
            for word in statement.split(' ON ')[0].split()[1:]:
                held.add((word.strip(','), 'WITH GRANT OPTION' in statement))
        if not held:
            del acl[grantee]

    def look_up(self, script):
        """``look_up_sql`` is one psql script: its branch on the table cannot be split into statements."""
        token, copy = (re.search(pattern, script).group(1) for pattern in (r"token = '([^']*)'", r"datname = '([^']+)'"))
        others = re.search(r"datname ~ '([^']+)'", script)
        oid = int(re.search(r'WHERE oid = ([0-9]+)', script).group(1))
        name = next((name for name in self.databases if self.oid(name) == oid), None)
        where = '' if name is None else 'copy' if name == copy else 'other' if others and re.search(others.group(1), name) else 'renamed'
        return f'{int(token in (self.tokens or ()))}\n{self.oid(copy) if copy in self.databases else ""}|{where}\n'

    def run(self, script, case):
        if '\\gset' in script:
            return 0, self.look_up(script)
        output = []
        transaction = None
        for statement in filter(None, (part.strip() for part in script.split(';\n'))):
            if statement == 'BEGIN':
                transaction = (self.databases.copy(), self.oids.copy(), self.acls.copy())
            elif statement == 'COMMIT':
                transaction = None
            error = self.apply(statement, case, output)
            if error:
                if transaction is not None:
                    self.databases, self.oids, self.acls = transaction
                return 1, '\n'.join(output + [f'ERROR: {error}'])
        return 0, '\n'.join(output) + ('\n' if output else '')

    def require(self, name, present):
        if present and name not in self.databases:
            return f'database "{name}" does not exist'
        if not present and name in self.databases:
            return f'database "{name}" already exists'
        return None

    def apply(self, statement, case, output):
        names = re.findall(r'"([^"]+)"', statement)
        if statement.startswith('CREATE DATABASE'):
            if case.stop_at_create:
                raise KeyboardInterrupt  # the process is killed here
            if case.fail_create:
                return 'source database "tenant_one" is being accessed by other users'
            error = self.require(names[1], True) or self.require(names[0], False)
            if not error:
                self.databases.add(names[0])
                self.oids.pop(names[0], None)
                self.oid(names[0])
                self.control_versions[self.oid(names[0])] = self.control_versions.get(self.oid(names[1]),
                    [version for version in range(1, 110) if version not in (40, 41)]).copy()
                self.acls[names[0]] = None
            return error
        if release.databases.COPIES_TOKEN_TABLE in statement:
            tokens = re.findall(r"'([^']+)'", statement)
            self.tokens = {'CREATE': self.tokens or set(), 'INSERT': (self.tokens or set()) | set(tokens),
                           'DELETE': (self.tokens or set()) & set(tokens)}[statement.split()[0]]
            return None
        if statement.startswith('DROP DATABASE') and names[0] in case.undroppable:
            return f'database "{names[0]}" is used by an active logical replication slot'
        if statement.startswith('DROP DATABASE IF EXISTS'):
            self.databases.discard(names[0])
            return None
        if statement.startswith('DROP DATABASE'):
            error = self.require(names[0], True)
            if not error:
                self.databases.discard(names[0])
            return error
        if 'RENAME TO' in statement:
            error = self.require(names[0], True) or self.require(names[1], False)
            if not error:
                self.databases.discard(names[0])
                self.databases.add(names[1])
                self.oids[names[1]] = self.oid(names[0])
                self.oids.pop(names[0])
                self.acls[names[1]] = self.acls.pop(names[0], None)
            return error
        if statement.startswith('DO $$') and 'privileged_or_missing_role' in statement:
            if case.runtime_role_violation:
                return 'privileged_or_missing_role: odoo'
            bound = set(re.findall(r"'([^']+)'", re.search(r'ARRAY\[(.*?)\]', statement).group(1)))
            demos = set(filter(demo_state.is_ephemeral, self.databases))  # odoo holds CONNECT on every open demo
            granted = (case.stray_databases | demos | (self.restored & self.databases)) - self.closed
            stray = sorted(granted - bound) if 'unbound_database_granted' in statement else []
            return f'unbound_database_granted: {", ".join(stray)}' if stray else None
        if statement.startswith(('GRANT', 'REVOKE')):
            return self.require(names[0], True) or self.change_acl(statement, names)
        if statement.startswith('ALTER DATABASE'):
            if 'ALLOW_CONNECTIONS' in statement:
                (self.closed.discard if statement.endswith('true') else self.closed.add)(names[0])
            return self.require(names[0], True)
        if statement.startswith('SELECT datallowconn FROM pg_database'):
            name = re.search(r"datname = '([^']+)'", statement).group(1)
            output += [] if name not in self.databases else ['f' if name in self.closed else 't']
            return None
        if statement.startswith('SELECT 1 / count(*) FROM pg_database WHERE'):
            parked, oid = re.search(r"datname = '([^']+)' AND oid = ([0-9]+)", statement).groups()
            if parked not in self.databases or self.oid(parked) != int(oid):
                return 'division by zero'
            output.append('1')
            return None
        if statement + ';\n' == demo_state.DEMO_DATABASES_SQL:
            output.extend(name for name in sorted(self.databases) if name.startswith('liwan_demo_'))
        elif 'pg_database_size' in statement:
            if 'IN (' in statement:
                for name in re.findall(r"'([^']+)'", statement):
                    output.append(f'{name}|{self.SIZES[name]}')
            else:
                output.append(str(self.SIZES['liwan_control']))
        elif statement.startswith('SELECT oid FROM pg_database'):
            name = re.search(r"datname = '([^']+)'", statement).group(1)
            if name in self.databases:
                output.append(str(self.oid(name)))
        elif 'aclexplode' in statement:
            output.extend(self.acl_rows(re.search(r"datname = '([^']+)'", statement).group(1)))
        elif 'pg_get_userbyid' in statement:
            output.append('odoo')
        return None


def ls_remote_lines(case, patterns):
    """What real git answers: a ref line per matching pattern, and the peeled ``^{}`` line of an annotated tag only
    for a pattern that matches it (a glob does, an exact tag name does not)."""
    for tag, commit in case.tags.items():
        annotated = tag in case.annotated
        for pattern in patterns:
            if fnmatch.fnmatchcase(f'refs/tags/{tag}', pattern):
                yield f'{ANNOTATION_OBJECT if annotated else commit}\trefs/tags/{tag}\n'
            if annotated and fnmatch.fnmatchcase(f'refs/tags/{tag}^{{}}', pattern):
                yield f'{commit}\trefs/tags/{tag}^{{}}\n'


class FakeRunner:
    """Answers each command from a small table and records every argv, stdin and environment it was given."""

    def __init__(self, case):
        self.case = case
        self.calls = []
        self.stdins = []
        self.envs = []
        self.timeouts = []
        self.cwds = []
        self.renders = []
        self.compose_files = []
        self.up_events = []
        self.reachable = dict.fromkeys(('proxy', 'guard', 'odoo', 'web', 'ai', 'control-api', 'vendor-console'), OLD)
        self.odoo_calls = []
        self.overlap = []
        self.edge_probe = None

    def tenant_request(self, write=False):
        if 'proxy' not in self.reachable:
            return 0
        if self.reachable['proxy'] != OLD and self.case.pool.marker.exists():
            return 503
        if {'guard', 'odoo', 'web'} <= self.reachable.keys():
            if write:
                self.odoo_calls.append(self.reachable['odoo'])
            return 200
        return 502

    def compose_runtime(self, argv):
        case = self.case
        rendered = Path(argv[argv.index('-f') + 1]).parent.name
        commit = rendered if re.fullmatch(r'[0-9a-f]{40}', rendered) else case.phase_record().get('commit', NEW)
        if 'stop' in argv:
            for service in argv[argv.index('stop') + 1:]:
                if service != 'proxy' or not case.proxy_refuses_stop:
                    self.reachable.pop(service, None)
        elif 'ps' in argv:
            return 0, 'proxy-id\n' if 'proxy' in self.reachable else ''
        elif 'up' in argv:
            first = argv.index('never') + 1
            requested = [word for word in argv[first:] if not word.startswith('-')]
            if requested == ['control-db']:  # the database alone: the role convergence's own start, not a start of the stack
                return 0, ''
            expanded = set(requested)
            dependencies = {'proxy': ('web', 'odoo', 'guard'), 'guard': ('web', 'odoo'), 'web': ('odoo',),
                            'odoo': ('db', 'odoo-egress', 'odoo-mail'), 'ai': ('db', 'ai-egress'),
                            'vendor-console': ('control-api',), 'control-api': ('control-db',)}
            visit = list(requested)
            while visit and '--no-deps' not in argv:
                for service in dependencies.get(visit.pop(), ()):
                    if service not in expanded:
                        expanded.add(service)
                        visit.append(service)
            phase = case.phase_record().get('phase')
            if phase in ('starting', 'opening') and self.reachable.get('proxy') == OLD and expanded - {'db'}:
                self.overlap.append((phase, expanded))
            if 'liwan-control' in argv and phase in ('rolling_back', 'rolled_back'):
                commit = OLD
            self.reachable.update(dict.fromkeys(expanded, commit))
            self.up_events.append((phase, requested, expanded, self.reachable.copy()))
        return 0, ''

    def __call__(self, argv, *, stdin=None, env=None, check=True, timeout=None, cwd=None, pass_fds=()):
        self.calls.append(argv)
        self.last_pass_fds = pass_fds
        self.cwds.append(cwd)
        if argv[:2] == ['docker', 'compose'] and '-f' in argv and Path(argv[argv.index('-f') + 1]).parent.parent.name == 'stack':
            self.compose_files.append((argv, Path(argv[argv.index('-f') + 1]).read_text()))  # the render each command ran on
        self.stdins.append(stdin)
        self.envs.append(env)
        self.timeouts.append(timeout)
        self.last_env = env
        code, output = self.answer(argv, stdin or '')
        if check and code != 0:
            raise CommandFailed(argv, code)
        return code, output

    def answer(self, argv, stdin):
        case = self.case
        joined = ' '.join(argv)
        if case.on_command:
            case.on_command(argv, stdin)
        if argv[-1] == 'control-migrate':
            case.postgres.control_versions[case.postgres.oid('liwan_control')] = [
                version for version in range(1, 114) if version not in (40, 41)]
        if argv[:5] == ['python3', '-B', '-m', 'deploy.backup', 'capture']:
            if '--control-plane' in argv:
                source, database = 'control-plane', 'liwan_control'
            else:
                source = argv[argv.index('--tenant') + 1]
                if case.tenant_entry is not None:
                    database = case.tenant_entry['database']
                else:
                    database = case.tenant_names[int(source[1:]) - 1]
            return 0, json.dumps({'status': 'captured', 'artifact_ref': {
                'source': source, 'scope': database, 'kind': 'hourly',
                'captured_at': '2026-11-29T123456Z', 'manifest_sha256': 'a' * 64,
            }})
        if len(argv) > 2 and argv[2].endswith('restore_control_plane.py') and '--target-db' in argv:
            target = argv[argv.index('--target-db') + 1]
            case.postgres.databases.add(target)
            return 0, json.dumps({'target_db': target, 'target_db_oid': case.postgres.oid(target), 'restore_verified': True})
        if argv[:4] == ['python3', '-B', '-m', 'deploy.stack.render']:  # the checkout's own renderer, really run
            self.renders.append((Path(self.cwds[-1]).name, argv, self.last_env['PYTHONPATH']))
            done = subprocess.run(argv, cwd=self.cwds[-1], env={**self.last_env, 'PATH': os.environ['PATH']}, text=True,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
            return done.returncode, done.stdout
        if argv[0] == 'git':
            return self.git(argv)
        if argv[0] == 'openssl':  # the proof's signer and verifier, without a real key
            if '-sign' in argv:
                if case.proof_sign_fails:
                    return 1, 'signing failed\n'
                Path(argv[argv.index('-out') + 1]).write_bytes(b'fake-signature')
                return 0, ''
            if '-outform' in argv:  # a key as DER: the same key in another encoding is the same bytes
                source = Path(argv[argv.index('-in') + 1])
                body = source.read_bytes().replace(b'\r\n', b'\n').strip()
                pinned = body if body.startswith(b'pub:') else b'pub:' + body
                Path(argv[argv.index('-out') + 1]).write_bytes(b'der:' + pinned)
                return 0, ''
            if case.proof_verify_fails:
                return 1, 'Signature Verification Failure\n'
            return 0, 'Signature Verified Successfully\n'
        if argv[0] == 'docker' and argv[1] in ('login', 'pull', 'create', 'cp', 'rm', 'rmi', 'image'):
            return self.docker(argv)
        if 'deploy/shared/validate_odoo_config.py' in joined:  # the candidate's own validator, run on the host's file
            restore = (self.last_env or {}).get('LIWAN_RESTORE_ROLE') == '1'
            return (1, 'shared_config_rejected') if (case.restore_config_invalid if restore else case.odoo_config_invalid) else (0, '')
        if 'config' in argv and '--quiet' in argv:  # the candidate's render check: silent, as the release.env it names says
            env_file = Path(argv[len(argv) - 1 - argv[::-1].index('--env-file') + 1])
            if env_file.name == 'previous.env':  # the served release's own render, with the env a rollback restores
                case.previous_renders.append((argv, env_file.read_text()))
                return (1, 'required variable LIWAN_ONLY_THE_OLD_RELEASE_NEEDS is missing a value: set it') \
                    if case.fail_previous_render else (0, '')
            case.candidate_renders.append((argv, env_file.read_text()))
            return (1, f'required variable {case.missing_required} is missing a value: set it') \
                if case.missing_required else (0, '')
        if 'config' in argv and '--format' in argv and '--output' not in argv:
            binding = case.mount_binding if Path(argv[argv.index('-f') + 1]).parent.name == NEW else 'correct'
            source = self.last_env['LIWAN_MAINTENANCE_DIR'] if binding == 'correct' else str(case.root / 'wrong')
            volumes = [] if binding == 'missing' else [dict(source=source, target='/srv/liwan-maintenance',
                                                            type='bind', read_only=binding != 'writable')]
            project = Path(argv[argv.index('--project-directory') + 1])
            volumes.append(dict(source=str(project / 'stack/Caddyfile'), target='/etc/caddy/Caddyfile',
                                type='bind', read_only=True))
            return 0, json.dumps({'services': {'proxy': {'volumes': volumes}}})
        if argv[0] == 'curl':
            if self.edge_probe:
                self.edge_probe()
            status = self.tenant_request()
            if self.reachable.get('proxy') == OLD and case.fail_previous_ingress:
                status = 502
            if not status:
                return 7, ''
            headers = ('Retry-After: 60\r\nCache-Control: no-store\r\nContent-Type: text/plain; charset=utf-8\r\n'
                       if status == 503 and case.maintenance_headers else '')
            return 0, f'HTTP/1.1 {status} response\r\n{headers}\r\n'
        if 'config' in argv and '--output' in argv and release.CONTROL_PROJECT in argv:  # what compose passes to control-api
            # The fixture's control env file read plainly: how compose parses an env file is not this command's to test.
            output = Path(argv[argv.index('--output') + 1])
            env_file = Path(argv[len(argv) - 1 - argv[::-1].index('--env-file') + 1])
            case.control_configs.append((argv, stat.S_IMODE(output.stat().st_mode), env_file.read_text()))
            if case.fail_control_config:
                return 1, 'compose could not resolve the control files\n'
            environment = read_env_file(case.control_env)
            output.write_text(json.dumps({'services': {'control-api': {'environment': environment}}}))
            return 0, ''
        if 'config' in argv and '--output' in argv:  # `compose config --output <file>`: the stack as the release.env names it
            tag = re.search(r'LIWAN_IMAGE_TAG=(\w+)', (case.state / 'release.env').read_text()).group(1)
            Path(argv[argv.index('--output') + 1]).write_text(json.dumps({'services': {}, 'imageTag': tag}))
            failing = {NEW: case.fail_render, OLD: case.fail_restore_render}
            return (1, 'render failed') if failing.get(tag) else (0, '')
        if 'demo-drain' in argv:
            return (1, 'unknown command: demo-drain') if case.fail_demo_drain else (0, '')
        if 'catalog-sync' in argv:
            return (1, 'catalog sync failed') if case.fail_catalog_sync else (0, '')
        if release.RELEASE_MODULES_SCRIPT in joined:
            return 0, 'liwan_api,liwan_core\n'
        if release.TEMPLATE_SCRIPT in joined:
            case.template_calls.append(argv)
            if argv[3] == 'build':
                return (1, 'tenant template: template_modules_not_installed\n') if case.fail_template_build else (0, 'liwan_template_x built\n')
            return (1, 'tenant template: template_command_failed\n') if case.fail_template_prune else (0, 'liwan_template_y dropped\n')
        if release.DEMO_TEMPLATE_SCRIPT in joined:
            case.demo_template_calls.append(argv)
            if case.fail_demo_template:
                return 1, 'demo template: template_lock_unavailable\n'
            return 0, 'liwan_demo_template_x built\n' if argv[3] == 'build' else 'liwan_demo_template_y dropped\n'
        if '--initialize-control' in argv:
            return (1, 'AI initialization failed') if case.fail_ai_initialization else (0, '')
        if argv[0] == 'npm':  # npm writes its hidden lockfile last, so it marks a complete install
            if case.fail_npm:
                (Path(argv[argv.index('--prefix') + 1]) / 'node_modules').mkdir(exist_ok=True)  # a half-installed tree
                return 1, 'npm ERR! network'
            marker = Path(argv[argv.index('--prefix') + 1]) / release.DEPENDENCY_MARKER
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text('{}')
            return 0, ''
        if argv[0] == 'tar':
            checkout = Path(argv[argv.index('-C') + 1])
            write_smoke(checkout)
            if case.candidate_stack is not None:
                case.candidate_stack(checkout)
            return 0, ''
        if argv[0] == 'cp':  # cp -al <filestore> <filestore>.pre
            shutil.copytree(argv[2], argv[3])
            return 0, ''
        if 'deploy/image_pins.py' in joined:
            return 0, case.external if '--print-external' in argv else case.builds
        if argv[:2] == ['systemctl', 'is-active']:
            return (0 if case.worker_ready and case.worker_running else 3), ''
        if argv[:2] == ['systemctl', 'stop']:
            case.worker_stops_with_permit.append(case.permit.exists())
            case.worker_running = False
            if case.stop_times_out:
                return release.TIMED_OUT, ''
        if argv[:2] == ['systemctl', 'show']:
            if '--property=LoadState,NeedDaemonReload,RequiresMountsFor' in argv:
                return 0, f'LoadState=loaded\nNeedDaemonReload=no\nRequiresMountsFor={case.worker_mount}\n'
            return 0, f'ActiveState={case.worker_state}\nResult={case.worker_result}\n'
        if argv[0] == 'busctl':
            conditions = [['ConditionPathExists', False, False, str(case.permit), 0]] if case.loaded_worker_fence else []
            return 0, json.dumps({'type': 'a(sbbsi)', 'data': conditions})
        if argv[:2] == ['systemctl', 'list-units']:
            return 0, ''.join(f'{unit} loaded active running Liwan effect\n' for unit in case.effect_units)
        if argv[:2] == ['docker', 'ps'] and argv[-1] == '{{.Names}}':
            if isinstance(case.docker_ps_fails, OSError):
                raise case.docker_ps_fails  # the listing could not be launched at all
            return (1, 'Cannot connect to the Docker daemon') if case.docker_ps_fails else (0, '\n'.join(case.effect_containers))
        if argv[:2] == ['systemctl', 'start']:
            case.worker_running = case.permit.exists()
            case.worker_started_after_served.append((case.state / 'served.json').exists()
                                                    and case.served_commit() == case.expected_worker_commit)
        if argv[0] == 'node' and '--databases' in argv:
            return 0, ''.join(f'{name}\n' for name in sorted(case.tenant_names + case.retired_names))
        if argv[0] == 'node':
            return 0, json.dumps([{'tenantId': f't{index}', 'database': name, 'enabled': f't{index}' not in case.suspended_tenants,
                                   'filestore': name}
                                  for index, name in enumerate(case.tenant_names, 1)]
                                 if case.tenant_entry is None else [case.tenant_entry])
        if argv[0].endswith(release.ENSURE_ROLES_SCRIPT):  # the checkout's own role script: it reaches psql through compose exec
            case.role_calls.append((argv, self.last_env, case.phase_record().get('phase')))
            return (1, 'ensure-roles: the control database refused') if case.fail_control_roles else (0, '')
        if 'psql' in argv:
            if case.db_restarting:
                return 1, 'Error response from daemon: Container abc is restarting, wait until the container is running'
            if case.db_unreachable:
                return 1, ('psql: error: connection to server at "127.0.0.1", port 15433 failed: Connection refused\n'
                           '\tIs the server running on that host and accepting TCP/IP connections?')
            if case.admin_role_missing and argv[argv.index('-U') + 1] == 'postgres':
                return 2, 'FATAL: role "postgres" does not exist'  # a volume made before the two roles existed
            if case.admin_password_wrong and argv[argv.index('-U') + 1] == 'postgres':
                return 2, ('psql: error: connection to server at "127.0.0.1", port 15433 failed: FATAL:  '
                           'password authentication failed for user "postgres"')
            if case.database_down and argv[argv.index('-U') + 1] == 'postgres':
                return 1, 'service "db" is not running'
            case.sql.append(stdin)
            if 'CONTROL_RESTART_SCHEMA' in stdin:
                versions = case.postgres.control_versions.get(case.postgres.oid('liwan_control'),
                    [version for version in range(1, 110) if version not in (40, 41)])
                return getattr(case, 'control_schema_inventory', (0, '\n'.join(map(str, versions)) + '\n'))
            if 'STAGING_TRIAL_INVENTORY' in stdin:
                return getattr(case, 'trial_inventory', (0, '0|0|0|0'))
            if 'FOUNDING_UPGRADE_SCHEMA' in stdin:
                return 0, 'absent'  # these fixtures predate founding; dedicated admission tests supply its durable rows
            return case.postgres.run(stdin, case)
        if argv[:2] == ['docker', 'compose'] and any(word in argv for word in ('up', 'ps', 'stop')):
            if 'up' in argv and argv[-1] == 'db':
                case.database_down = False
            result = self.compose_runtime(argv)
            if 'up' in argv and case.fail_health and argv[-1] == 'guard':
                case.fail_health = False  # only the new release's guard fails; the previous one starts healthy
                return 1, 'guard unhealthy'
            return result
        if '-u' in argv:
            database = argv[argv.index('-d') + 1]
            if database == case.fail_upgrade_of:
                return 1, 'odoo: upgrade failed'
            (case.filestore(database) / 'f').write_text('new')
            return 0, ''
        if 'exec' in argv and 'node' in argv:  # the sign-in probe, run in the candidate's web container
            case.sign_in_calls.append(argv)
            return {'passes': (0, 'CANARY_SIGN_IN_OK\n'), 'fails': (1, 'CANARY_SIGN_IN_FAIL status 502\n'),
                    'silent': (0, '')}[case.sign_in]
        if 'shell' in argv:
            if release.CANARY_MARKER in stdin:  # the candidate's probe script (the fake one names its marker)
                return {'passes': (0, 'CANARY_PROBE_API ok\nCANARY_PROBE_CRON ok\nCANARY_PROBE_OK\n'),
                        'fails': (1, 'CANARY_PROBE_FAIL CRON no cron run within 90 seconds\n'),
                        'silent': (0, 'Odoo shell closed\n')}[case.canary_probe]
            return 0, 'UPGRADE_SMOKE_OK\n'
        if 'deploy/alerts.py' in joined:
            case.alerts.append(argv)
            return case.alert_result
        return 0, ''

    def git(self, argv):
        case = self.case
        if 'ls-remote' in argv:
            patterns = argv[argv.index('ls-remote') + 2:]
            return 0, ''.join(ls_remote_lines(case, patterns))
        if 'merge-base' in argv:
            return (0 if (case.on_main if argv[-1] == 'refs/heads/main' else case.ancestor) else 1), ''
        if 'cat-file' in argv:
            return (0 if case.fetched else 1), ''
        if 'archive' in argv:
            Path(argv[argv.index('-o') + 1]).write_bytes(b'')
        return 0, ''

    def docker(self, argv):
        case = self.case
        if argv[1] == 'pull' and 'liwan-release' in argv[-1] and not case.published:
            return 1, 'manifest unknown'
        if argv[1] in ('pull', 'create') and '--platform' in argv and 'liwan-release' in ' '.join(argv):
            wanted = argv[argv.index('--platform') + 1]  # the carrier is a scratch image of the platforms in case.carrier_platforms
            if wanted not in case.carrier_platforms:
                return 1, f'no matching manifest for {wanted}'
        if argv[1] == 'pull' and case.pull_failures.get(argv[-1], 0) > 0:
            case.pull_failures[argv[-1]] -= 1
            return 1, 'connection reset by peer'
        if argv[1] == 'image' and argv[2] == 'inspect':
            platform = case.image_platforms.get(argv[-1], f'linux/{release.host_architecture(case.machine)}')
            return (1, 'Error: No such image') if platform is None else (0, platform + '\n')
        if argv[1] == 'create':
            return 0, 'container-1\n'
        if argv[1] == 'cp':
            # The release document as the registry published it; `document_raw` lets a test choose the exact bytes.
            raw = case.document_raw if case.document_raw is not None else json.dumps(case.document).encode()
            Path(argv[3]).write_bytes(raw)
        return 0, ''


class FakePoolRelease:
    """One pool's release as ``run_pools`` drives it: a lock in its own state directory, ``run`` and ``finish``.

    ``run`` records what the pool is left serving: the new release when it returns EXIT_OK, the one it served before
    when it fails, which is what ``Releaser.run`` does by rolling back only that pool.
    """
    def __init__(self, pool, outcome):
        self.pool = pool
        self.outcome = outcome
        self.starts = []
        self.served = 'old'

    def file(self, name):
        return self.pool.state / name

    def run(self):
        self.starts.append(self.pool.id)
        if self.outcome == release.EXIT_OK:
            self.served = 'new'
        return self.outcome

    def release_hold(self):
        """Nothing to drop: this double takes no hold."""

    def announce_unsettled(self):
        """Nothing to tell: this double keeps no copy."""

    def finish(self, code, result):
        return code


class InheritedHoldTest(unittest.TestCase):
    """The release's own captures skip the shared hold step only by inheriting the exclusive hold; real processes, real ``flock``."""

    ROOT = Path(__file__).resolve().parents[2]
    CHILD = ('import sys; sys.path.insert(0, sys.argv[1])\n'
             'from deploy.backup.errors import BackupHeldError\n'
             'from deploy.backup.lock import database_lock\n'
             'try:\n'
             '    with database_lock("tenant_one"):\n'
             '        print("ran")\n'
             'except BackupHeldError:\n'
             '    print("yielded")\n')

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.locks = Path(self.tmp.name) / 'locks'
        patcher = mock.patch.dict(os.environ, {backup_lock.LOCK_DIR_ENV: str(self.locks)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.hold = backup_lock.ReleaseHold(backup_lock.lock_directory())
        self.addCleanup(self.hold.release)
        self.assertEqual(self.hold.acquire(['tenant_one'], wait_seconds=0), [])
        self.runner = release.Runner(lambda line: None)

    def child(self, *, hold_fd=None, pass_fds=()):
        env = dict(os.environ)
        env.pop(backup_lock.RELEASE_HOLD_FD_ENV, None)
        if hold_fd is not None:
            env[backup_lock.RELEASE_HOLD_FD_ENV] = str(hold_fd)
        _code, output = self.runner([sys.executable, '-B', '-c', self.CHILD, str(self.ROOT)], env=env, pass_fds=pass_fds)
        return output.strip()

    def test_a_child_that_inherits_the_hold_descriptor_runs_and_the_hold_stays(self):
        descriptor = self.hold.descriptor('tenant_one')
        self.assertEqual(self.child(hold_fd=descriptor, pass_fds=(descriptor,)), 'ran')
        self.hold.require('tenant_one')  # the child's exit did not release it
        self.assertEqual(self.child(), 'yielded')

    def test_a_caller_with_no_variable_or_no_descriptor_meets_the_hold(self):
        descriptor = self.hold.descriptor('tenant_one')
        self.assertEqual(self.child(), 'yielded')
        self.assertEqual(self.child(hold_fd=descriptor), 'yielded')  # named, but never passed on: not open in the child

    def test_a_descriptor_of_the_same_file_opened_another_way_meets_the_hold(self):
        forged = os.open(self.locks / 'tenant_one.hold', os.O_RDONLY)
        self.addCleanup(os.close, forged)
        self.assertEqual(self.child(hold_fd=forged, pass_fds=(forged,)), 'yielded')

    def test_a_descriptor_of_another_file_is_no_bypass(self):
        other = os.open(self.locks / 'tenant_two.hold', os.O_RDONLY | os.O_CREAT, 0o644)
        self.addCleanup(os.close, other)
        self.assertEqual(self.child(hold_fd=other, pass_fds=(other,)), 'yielded')


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.root = root
        self.environment = 'staging'
        self.machine = 'x86_64'
        self.free = 10 ** 12
        patcher = mock.patch.object(release, 'free_bytes', lambda path: self.free)
        patcher.start()
        self.addCleanup(patcher.stop)
        sleeper = mock.patch.object(release.time, 'sleep')
        self.sleeps = sleeper.start()
        self.sleep_marks = []
        self.sleeps.side_effect = self.record_sleep
        self.addCleanup(sleeper.stop)
        self.now = 0.0  # a clock only a pause advances: a wait of minutes runs in no time (see `fake_clock`)
        self.on_sleep = self.on_command = None  # hooks a test sets to act at a pause, or at a command
        lock_env = mock.patch.dict(os.environ, {backup_lock.LOCK_DIR_ENV: str(root / 'backup-locks')})
        lock_env.start()  # the same directory the release is given, so a test can play the backup timer
        self.addCleanup(lock_env.stop)
        self.locks = root / 'backup-locks'  # the host's default is root's /run/liwan-backup-locks; a test names its own
        self.environ = {'PATH': '/usr/bin', 'LIWAN_GHCR_READ_USER': USER, 'LIWAN_GHCR_READ_TOKEN': TOKEN,
                        backup_lock.LOCK_DIR_ENV: str(self.locks)}
        self.paths = release.Paths(config_root=root / 'etc', state_root=root / 'state', releases=root / 'releases',
                                   current=root / 'current')
        self.plan = release.pools.plan({}, 'staging', self.paths.state_root)
        self.pool = self.plan.paths('default')
        self.state = self.pool.state
        self.tenant_names = ['tenant_one']
        for name in ('tenant_one', 'tenant_two'):
            (root / 'data/filestore' / name).mkdir(parents=True)
            (root / 'data/filestore' / name / 'f').write_text('old')
        (root / 'control-state/classifications').mkdir(parents=True)
        shared_env = root / 'shared.env'
        self.odoo_config = root / 'odoo.conf'
        self.odoo_config.write_text(RENDERED + '[options]\n')  # a config this command rendered earlier
        self.vendor_env = root / 'vendor-admin.env'
        self.vendor_env.write_text(f'NUXT_SERVICE_KEY={SECRET}\n')
        self.migrate_env = root / 'control-migrate.env'
        self.migrate_env.write_text(f'CONTROL_MIGRATION_DATABASE_URL=postgresql://owner:{SECRET}@control-db/liwan_control\n')
        self.control_env = root / 'control.env'
        self.control_env.write_text(f'CONTROL_SERVICE_KEY={SECRET}\n')
        self.control_private = root / 'control-private'
        shared_text = (f'LIWAN_TENANT_REGISTRY_DIR={root}/registry\nLIWAN_SHARED_COMPOSE_FILE={root}/shared.compose.json\n'
                       f'LIWAN_SHARED_ODOO_CONFIG={self.odoo_config}\nLIWAN_VENDOR_ADMIN_ENV_FILE={self.vendor_env}\n'
                       f'LIWAN_CONTROL_MIGRATE_ENV_FILE={self.migrate_env}\nLIWAN_CONTROL_PRIVATE_DIR={self.control_private}\n'
                       f'LIWAN_CONTROL_ENV_FILE={self.control_env}\n'
                       f'DB_PASSWORD={SECRET}\nLIWAN_ODOO_ADMIN_PASSWD=$pbkdf2-sha512$1$c2FsdA$aGFzaA\n'
                       f'LIWAN_CONTROL_STATE_DIR={root}/control-state\n'
                       'LIWAN_STACK_COMMERCIAL_EDGE=true\nLIWAN_STACK_DB_HOST_LINK=true\n'
                       'LIWAN_PROSPECT_HOST=app.example.test\nDOMAIN=http://app.example.test\n'
                       'LIWAN_EDGE_BIND=127.0.0.1\nLIWAN_EDGE_HTTP_PORT=18080\nLIWAN_EDGE_HTTPS_PORT=18443\n')
        shared_env.write_text(shared_text + 'LIWAN_RELEASE_TAG_POLICY=highest\n')
        (root / 'shared-production.env').write_text(shared_text + 'LIWAN_RELEASE_TAG_POLICY=explicit\n')
        self.write_config(shared_env, 'staging')
        self.write_config(root / 'shared-production.env', 'production')
        self.paths.releases.mkdir()
        (self.paths.releases / OLD).mkdir()
        seed_stack(self.paths.releases / OLD)
        self.paths.current.symlink_to(self.paths.releases / OLD)
        self.tags, self.ancestor, self.published, self.fetched = {'release/19.0.1.0.7': NEW}, True, True, True
        self.carrier_platforms = ('linux/amd64',)  # the carrier of every release written since the move to x86_64
        self.annotated = set()
        self.on_main = True
        self.fail_health, self.fail_upgrade_of = False, None
        self.candidate_stack = None  # a hook that dresses the extracted candidate checkout (a stub renderer, say)
        self.fail_render, self.fail_restore_render = False, False
        self.missing_required, self.candidate_renders, self.odoo_config_invalid = None, [], False
        self.previous_renders, self.fail_previous_render = [], False
        self.control_configs, self.fail_control_config = [], False
        self.sign_in, self.canary_probe, self.sign_in_calls = 'passes', 'passes', []  # or 'fails', or 'silent': exit 0 without the marker
        self.restore_config_invalid = False
        self.document = document(NEW)
        self.document_raw = None  # the exact bytes of the release document, when a test needs them
        self.alerts, self.sql = [], []
        self.builds = BUILDS
        self.external = ''
        self.fail_npm = False
        self.fail_ai_initialization = False
        self.fail_catalog_sync = False
        self.fail_control_roles = False
        self.role_calls = []
        self.pull_failures = {}
        # image -> the platform the daemon reports for it after a pull ('' prints nothing, None fails the inspect);
        # any other image is the host's own
        self.image_platforms = {}
        self.alert_result = (0, '')
        self.worker_ready = True
        self.worker_running = True  # the unit as systemd sees it: the release stops it and starts it again
        self.worker_stops_with_permit = []
        self.permit = self.paths.state_root / 'worker-permit'
        self.worker_mount = self.permit.parent
        self.loaded_worker_fence = True
        self.stop_times_out = False
        self.worker_state, self.worker_result = 'inactive', 'success'  # what systemd says of the worker after its last stop
        self.effect_units, self.effect_containers = [], ['liwan-odoo-1']  # what still runs of the worker's effects, among the stack
        self.docker_ps_fails = False
        self.proxy_refuses_stop = self.fail_previous_ingress = False
        self.mount_binding = 'correct'
        self.maintenance_headers = True
        self.template_calls = []
        self.fail_template_build = False
        self.fail_template_prune = False
        self.demo_template_calls = []
        self.fail_demo_template = False
        self.fail_demo_drain = False
        self.undroppable = set()
        self.database_down = False  # the tenant `db` service, as a failed start or a reboot leaves it
        self.worker_started_after_served = []
        self.expected_worker_commit = NEW
        self.tenant_entry = None
        self.suspended_tenants = set()  # registry ids the fake registry lists as not enabled
        self.registry_file = root / 'registry/registry.json'
        self.registry_file.parent.mkdir()
        self.registry_file.write_text('{}')
        self.stop_at_create = False
        self.fail_create = False
        self.runtime_role_violation = False
        self.retired_names = []  # databases of retired tenants: the registry still binds them
        self.stray_databases = set()  # databases the runtime role can connect to that the registry may not bind
        self.admin_role_missing = False
        self.admin_password_wrong = False
        self.db_unreachable = False
        self.db_restarting = False
        self.proof_verify_fails = False
        self.proof_sign_fails = False
        # Every customer pool verifies the Liwan host's proof (the config below names the pair), so a run reaches the network
        # unless a test says otherwise: by default the Liwan host answers with a valid proof of the candidate.
        upstream = mock.patch.object(proof, 'https_get', side_effect=self.served_proof)
        self.https_get = upstream.start()
        self.addCleanup(upstream.stop)
        self.postgres = FakePostgres()
        self.demo_registry().parent.mkdir()
        self.demo_registry().write_text(demo_state.EMPTY_SNAPSHOT)
        self.runner = FakeRunner(self)
        self.log_stream = io.StringIO()
        self.serve(OLD)
        release.write_json(self.permit, {'commit': OLD, 'state': 'committed', 'at': release.now()})

    def phase_record(self):
        return release.read_json(self.state / 'run.json') or {}

    def reboot_worker(self):
        self.worker_running = self.permit.exists()

    def record_sleep(self, seconds):
        """Where in the command sequence a pause happened: the number of commands run before it."""
        self.sleep_marks.append((len(self.runner.calls), seconds))
        self.now += seconds
        if self.on_sleep:
            self.on_sleep()

    def fake_clock(self):
        patcher = mock.patch.object(release.time, 'monotonic', lambda: self.now)
        patcher.start()
        self.addCleanup(patcher.stop)

    def write_config(self, shared_env, environment):
        self.paths.config_root.mkdir(exist_ok=True)
        config = self.paths.config_root / f'{environment}.env'
        config.write_text(
            'LIWAN_RELEASE_PROJECT=liwan\n'
            f'LIWAN_SHARED_ENV_FILE={shared_env}\n'
            'LIWAN_RELEASE_PG_DUMP=/usr/bin/pg_dump\nLIWAN_RELEASE_PG_HOST=127.0.0.1\n'
            'LIWAN_RELEASE_CONTROL_PG_HOST=127.0.0.1\n'
            f'LIWAN_RELEASE_ODOO_DATA_DIR={self.root}/data\nLIWAN_RELEASE_DISK_PATH={self.root}\n'
            f'LIWAN_BACKUP_S3_SECRET={BACKUP_SECRET}\n'
            f'{release.UPSTREAM_PROOF_URL_KEY}={UPSTREAM_PROOF_URL}\n'
            f'{release.UPSTREAM_PROOF_PUBLIC_KEY_KEY}={self.upstream_public_key()}\n')
        if environment == 'staging':
            # These fixtures deliberately exercise maintenance; normal hosts have no approval.
            config.write_text(config.read_text() + f'LIWAN_RELEASE_STAGING_MAINTENANCE_COMMIT={NEW}\n')
        config.chmod(0o600)

    def filestore(self, database):
        return self.root / 'data/filestore' / database

    def serve(self, commit, version=(1, 0, 6)):
        self.state.mkdir(parents=True, exist_ok=True)
        release.write_json(self.state / 'served.json', {'commit': commit, 'ref': 'refs/tags/release/19.0.1.0.6', 'version': list(version),
                                                        'odooCommit': 'e' * 40})
        release.write_atomic(self.state / 'release.env', release.release_env_text(commit, 'e' * 40))
        if not self.pool.current.is_symlink():  # the pool's own link, which the release reads as its previous checkout
            self.pool.current.parent.mkdir(parents=True, exist_ok=True)
            self.pool.current.symlink_to(self.paths.releases / commit)

    def main(self, *argv, environ=None):
        log = make_log([USER, TOKEN], self.log_stream)
        return release.main(list(argv) or ['run', '--environment', self.environment], paths=self.paths, runner=self.runner,
                            log=log, environ=self.environ if environ is None else environ, machine=self.machine)

    def served(self):
        return json.loads((self.state / 'served.json').read_text())['commit']

    served_commit = served

    def result(self):
        return re.findall(r'RESULT: (.*)', self.log_stream.getvalue())[-1]

    def commands(self, word):
        return [call for call in self.runner.calls if word in call]

    def control_migrations(self):
        """Only the production migration: the rehearsal runs the same service with a shell entrypoint override."""
        return [call for call in self.runner.calls if call[-1] == 'control-migrate']

    def worker_mutations(self):
        return [call for call in self.runner.calls if call[0] == 'systemctl' and call[1] in ('start', 'stop')]

    def compose_stops(self):
        return [call for call in self.runner.calls if 'compose' in call and 'stop' in call]

    def alert_events(self):
        return [call[3] for call in self.alerts]

    @staticmethod
    def served_database_statements(sql):
        rehearsal = re.escape(release.CONTROL_REHEARSAL_DB)
        parked = rf'"{rehearsal}_drop_[a-f0-9]{{32}}"'
        scratch_only = rf'ALTER DATABASE ("{rehearsal}_[a-f0-9]{{32}}" RENAME TO {parked}|{parked} ALLOW_CONNECTIONS false);'
        return (statement for statement in (sql or '').splitlines() if not re.fullmatch(scratch_only, statement))

    @classmethod
    def renames_served_database(cls, sql):
        return any('RENAME TO' in statement for statement in cls.served_database_statements(sql))

    def renames(self):
        return [sql for sql in self.sql if self.renames_served_database(sql)]

    def product_pulls(self):
        return [call[-1] for call in self.runner.calls if call[:2] == ['docker', 'pull'] and 'liwan-release' not in call[-1]]

    def two_tenants(self, canary='t1'):
        """Two tenants (the registry ids are t1 and t2); the config names ``canary`` as the one upgraded first, or none."""
        self.tenant_names = ['tenant_one', 'tenant_two']
        if canary:
            config = self.paths.config_root / 'staging.env'
            config.write_text(config.read_text() + f'{release.CANARY_KEY}={canary}\n')

    @staticmethod
    def assert_upgrades_every_installed_module(call):
        """``-u base`` raises every installed module (stock and OCA included); ``-i`` carries the release's module list."""
        assert call[call.index('-u') + 1] == tenant_upgrade.UPGRADE_ALL_MODULES == 'base', call
        assert call[call.index('-i') + 1] == 'liwan_core,liwan_api', call

    # --- a clean run -----------------------------------------------------------------------------------
    def test_new_release_is_applied(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.result(), f'committed {NEW}')
        self.assertEqual(self.served(), NEW)
        self.assertEqual(os.readlink(self.paths.current), str(self.paths.releases / NEW))
        self.assertIn(f'LIWAN_IMAGE_TAG={NEW}', (self.state / 'release.env').read_text())
        self.assertFalse((self.state / 'run.json').exists())
        self.assertIn(['docker', 'tag', f'{REGISTRY}/liwan-odoo@{AMD64}', f'liwan-odoo:{NEW}'], self.runner.calls)
        upgrade = next(call for call in self.runner.calls if '-u' in call)
        self.assertIn('/usr/local/bin/liwan-odoo', upgrade)
        self.assert_upgrades_every_installed_module(upgrade)
        self.assertEqual(len(self.control_migrations()), 1)
        self.assertNotIn('-e', self.control_migrations()[0])  # a served host never declares its database fresh
        self.assertEqual(len(self.commands('capture')), 2)

    def test_the_upgrade_of_a_tenant_runs_exactly_these_commands(self):
        """Written out in full, never built from the code under test: the upgrade, the guard on its log, then the smoke."""
        self.assertEqual(self.main(), release.EXIT_OK)
        checkout, state = f'{self.root}/releases/{NEW}', f'{self.root}/state/staging/pools/default/state'
        compose_run = [
            'docker', 'compose', '--project-directory', f'{checkout}/deploy', '-p', 'liwan',
            '-f', f'{state}/stack/{NEW}/compose.yml', '--env-file', f'{state}/stack/{NEW}/sizing.env',
            '--env-file', f'{self.root}/shared.env', '--env-file', f'{state}/release.env',
            'run', '--rm', '--no-deps', '--pull', 'never', '-T',
            '-e', 'LIWAN_COMMERCIAL_CONFIG=/run/liwan-runtime/classifications/tenant_one.json',
            '--entrypoint', '/usr/local/bin/liwan-odoo', 'odoo']
        first = next(index for index, call in enumerate(self.runner.calls) if '-u' in call)
        self.assertEqual(self.runner.calls[first:first + 3], [
            [*compose_run, '-c', '/etc/odoo/odoo.conf', '-d', 'tenant_one', '-u', 'base', '-i', 'liwan_core,liwan_api',
             '--stop-after-init', '--no-http'],
            ['python3', '-B', f'{checkout}/tools/upgrade_log_guard.py', f'{state}/runs/{NEW}/upgrade-tenant_one.log'],
            [*compose_run, 'shell', '-c', '/etc/odoo/odoo.conf', '-d', 'tenant_one', '--no-http']])
        self.assertEqual(self.runner.stdins[first:first + 3], [None, None, "print('UPGRADE_SMOKE_OK')\n"])

    def test_candidate_comes_from_github_and_the_document_from_ghcr(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        listing = next(call for call in self.runner.calls if 'ls-remote' in call)
        self.assertEqual(listing[-2:], ['https://github.com/tariiq222/liwan.git', 'refs/tags/release/*'])
        docker = [call for call in self.runner.calls if call[0] == 'docker'][:6]
        self.assertEqual(docker[0], ['docker', 'login', 'ghcr.io', '--username', USER, '--password-stdin'])
        self.assertEqual(docker[1], ['docker', 'pull', '--quiet', '--platform', 'linux/amd64', f'{REGISTRY}/liwan-release:{NEW}'])
        self.assertEqual(docker[2], ['docker', 'create', '--platform', 'linux/amd64', f'{REGISTRY}/liwan-release:{NEW}',
                                     '/release.json'])
        self.assertEqual(docker[3][:2], ['docker', 'cp'])
        self.assertEqual(docker[4], ['docker', 'rm', 'container-1'])

    def test_no_change_stops_nothing(self):
        self.tags = {'release/19.0.1.0.7': OLD}
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.result(), f'nothing to do: serving {OLD}')
        self.assertFalse(self.compose_stops())
        self.assertFalse(self.commands('fetch'))

    def test_unpublished_document_is_refused_before_anything_stops(self):
        self.published = False
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused document_not_published')
        self.assertFalse(self.compose_stops())

    def test_missing_carrier_on_an_amd64_host_is_not_published(self):
        self.machine = 'x86_64'
        self.published = False
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused document_not_published')
        self.assertIn('cannot be pulled', self.log_stream.getvalue())
        self.assertFalse(self.product_pulls() or self.compose_stops() or self.worker_mutations())

    def test_a_carrier_without_amd64_is_not_published_on_any_host(self):
        # A carrier published before the build moved to amd64 holds linux/arm64 alone: it cannot be read, so it is refused
        # before anything stops, whatever the host.
        self.vendor_pool()  # the pool that may run on either architecture
        self.carrier_platforms = ('linux/arm64',)
        for machine in ('x86_64', 'aarch64'):
            with self.subTest(machine=machine):
                self.machine = machine
                self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused document_not_published')
                self.assertFalse(self.product_pulls() or self.compose_stops() or self.worker_mutations())

    def test_the_carrier_is_read_as_amd64_on_every_host(self):
        self.vendor_pool()  # the pool that may run on either architecture
        self.document = document(NEW, platforms=('linux/amd64', 'linux/arm64'))  # generic reader coverage: a document listing both
        for machine in ('x86_64', 'aarch64'):
            with self.subTest(machine=machine):
                self.machine = machine
                self.runner.calls.clear()
                self.assertEqual(self.main(), release.EXIT_OK)
                carrier = [call for call in self.runner.calls if call[:2] in (['docker', 'pull'], ['docker', 'create'])
                           and any('liwan-release' in word for word in call)]
                self.assertEqual(len(carrier), 2)
                for call in carrier:
                    self.assertEqual(call[call.index('--platform') + 1], 'linux/amd64')
                self.serve(OLD)

    def test_document_for_another_commit_is_refused(self):
        self.document = document(OLD)
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused document_invalid')
        self.assertFalse(self.compose_stops() or self.product_pulls())

    def test_document_with_a_foreign_registry_is_refused(self):
        for foreign in ('registry.example.test/liwanos', 'docker.io/tariiq222', 'ghcr.io/someone', 'ghcr.io.evil.test/tariiq222'):
            with self.subTest(registry=foreign):
                self.document['images']['liwan-odoo'] = f'{foreign}/liwan-odoo@{AMD64}'
                self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused document_invalid')
                self.assertFalse(self.product_pulls())

    # --- refusals before anything runs -------------------------------------------------------------------
    def test_missing_credential_is_refused_before_any_command(self):
        for names in (('LIWAN_GHCR_READ_TOKEN',), ('LIWAN_GHCR_READ_USER',),
                      ('LIWAN_GHCR_READ_USER', 'LIWAN_GHCR_READ_TOKEN')):
            with self.subTest(missing=names):
                self.log_stream.truncate(0)
                environ = {key: value for key, value in self.environ.items() if key not in names}
                self.assertEqual(self.main(environ=environ), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused missing_credential')
                self.assertIn('LIWAN_GHCR_READ_TOKEN in the job secrets', self.log_stream.getvalue())
        self.assertEqual(self.runner.calls, [])

    def test_unknown_environment_and_loose_config_are_refused(self):
        for name in ('Bad_Name', '../staging', 'x' * 40):
            self.assertEqual(self.main('run', '--environment', name), release.EXIT_REFUSED)
            self.assertEqual(self.result(), 'refused invalid_environment')
        for name in ('unknown', 'development'):  # an environment exists when its config file does
            self.assertEqual(self.main('run', '--environment', name), release.EXIT_REFUSED)
            self.assertEqual(self.result(), 'refused missing_config')
        (self.paths.config_root / 'staging.env').chmod(0o644)
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused config_not_private')
        self.assertEqual(self.runner.calls, [])
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.main('run')

    def test_unknown_architecture_is_refused_before_any_command(self):
        self.machine = 'riscv64'
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused unsupported_architecture')
        self.assertEqual(self.runner.calls, [])

    def test_older_candidate_is_refused(self):
        self.ancestor = False
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused older_candidate')
        self.assertFalse(self.commands('pull') or self.compose_stops())
        self.assertEqual(self.served(), OLD)

    def test_candidate_missing_after_fetch_is_not_applied(self):
        self.fetched = False
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.result(), 'nothing to do candidate_not_fetched')
        self.assertFalse(self.compose_stops())

    # --- architectures -------------------------------------------------------------------------------------
    def test_host_pulls_the_digest_of_its_own_architecture(self):
        self.vendor_pool()  # the only pool that runs on either architecture
        self.document = document(NEW, platforms=('linux/amd64', 'linux/arm64'))  # generic reader coverage: a document listing both
        for machine, platform in (('x86_64', 'linux/amd64'), ('aarch64', 'linux/arm64'), ('arm64', 'linux/arm64')):
            with self.subTest(machine=machine):
                self.machine = machine
                self.runner.calls.clear()
                self.assertEqual(self.main(), release.EXIT_OK)
                self.assertEqual(self.product_pulls(), [f'{REGISTRY}/liwan-guard@{digests("liwan-guard")[platform]}',
                                                        f'{REGISTRY}/liwan-odoo-vendor@{digests("liwan-odoo-vendor")[platform]}',
                                                        f'{REGISTRY}/liwan-web-vendor@{digests("liwan-web-vendor")[platform]}'])
                self.serve(OLD)

    def test_missing_architecture_is_refused_before_anything_stops(self):
        self.vendor_pool()
        self.document = document(NEW, platforms=('linux/amd64', 'linux/arm64'))  # generic reader coverage: a document listing both
        self.machine = 'aarch64'
        del self.document['platforms']['liwan-guard']['linux/arm64']
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused document_invalid')
        self.assertIn('linux/arm64', self.log_stream.getvalue())
        self.assertFalse(self.product_pulls() or self.compose_stops() or self.worker_mutations())
        self.assertFalse((self.state / 'run.json').exists())

    def test_document_without_platforms_is_refused(self):
        del self.document['platforms']
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertFalse(self.product_pulls() or self.compose_stops())

    def test_an_arm64_server_accepts_an_arm64_only_document_and_one_listing_both(self):
        self.vendor_pool()
        self.machine = 'aarch64'
        for platforms in (('linux/arm64',), ('linux/amd64', 'linux/arm64')):
            with self.subTest(platforms=platforms):
                self.document = document(NEW, platforms=platforms)
                self.assertEqual(self.main(), release.EXIT_OK)
                self.serve(OLD)

    def test_an_amd64_server_accepts_an_amd64_only_document_and_an_arm64_one_refuses_it(self):
        self.document = document(NEW, platforms=('linux/amd64',))
        self.machine = 'x86_64'
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.product_pulls(), [f'{REGISTRY}/{name}@{AMD64}' for name in CUSTOMER_REFERENCES])
        self.serve(OLD)
        self.vendor_pool()  # the customer pool is amd64 only: the arm64 host is a vendor pool
        self.machine = 'aarch64'
        self.runner.calls.clear()
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused document_invalid')
        self.assertIn('has no linux/arm64 image', self.log_stream.getvalue())
        self.assertFalse(self.product_pulls() or self.compose_stops() or self.worker_mutations())

    def test_an_amd64_server_pulls_the_amd64_digests_of_a_dual_document(self):
        self.machine = 'x86_64'
        self.document = document(NEW, platforms=('linux/arm64', 'linux/amd64'))
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.product_pulls(), [f'{REGISTRY}/{name}@{AMD64}' for name in CUSTOMER_REFERENCES])

    def test_an_amd64_server_refuses_an_arm64_only_document_before_any_change(self):
        self.machine = 'x86_64'  # the carrier is readable here; the document is what is refused
        self.document = document(NEW, platforms=('linux/arm64',))
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused document_invalid')
        self.assertIn('has no linux/amd64 image', self.log_stream.getvalue())
        self.assertFalse(self.product_pulls() or self.compose_stops() or self.worker_mutations())
        self.assertFalse((self.state / 'run.json').exists())

    def test_production_refuses_an_arm64_only_document_on_an_amd64_host(self):
        self.machine = 'x86_64'
        self.use_production(OLD, [1, 0, 6])
        self.tags = {'release/19.0.1.0.7': NEW}
        self.document = document(NEW, platforms=('linux/arm64',))
        self.assertEqual(self.main('run', '--environment', 'production', '--tag', self.tag), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused document_invalid')
        self.assertIn('has no linux/amd64 image', self.log_stream.getvalue())
        self.assertFalse(self.product_pulls() or self.compose_stops())

    def use_environment(self, environment, commit, version):
        self.environment = environment
        self.pool = release.pools.plan({}, environment, self.paths.state_root).paths('default')
        self.state = self.pool.state
        self.serve(commit, version=version)

    tag = 'release/19.0.1.0.7'

    def use_production(self, commit, version):
        """Production is `explicit`, so it always verifies a proof: its config holds the staging pair and staging answers
        with a proof of the candidate. The body is built at fetch time, because a test may replace the document first."""
        self.use_environment('production', commit, version)
        self.require_proof('production')
        fetch = mock.patch.object(proof, 'https_get', side_effect=lambda url: self.proof_body())
        fetch.start()
        self.addCleanup(fetch.stop)

    # --- production candidate -------------------------------------------------------------------------------
    def test_production_applies_exactly_the_given_tag_even_when_a_higher_one_exists(self):
        self.use_production(OLD, [1, 0, 6])
        self.tags = {'release/19.0.1.0.10': 'c' * 40, 'release/19.0.1.0.7': NEW, 'not-a-release': 'd' * 40}
        self.assertEqual(self.main('run', '--environment', 'production', '--tag', 'release/19.0.1.0.7'), release.EXIT_OK)
        listing = next(call for call in self.runner.calls if 'ls-remote' in call)
        self.assertEqual(listing[-2], 'refs/tags/release/19.0.1.0.7')
        self.assertEqual(self.served(), NEW)
        self.assertEqual(json.loads((self.state / 'served.json').read_text())['version'], [1, 0, 7])

    def test_production_refuses_a_lower_or_equal_version(self):
        self.use_production(OLD, [1, 0, 6])
        for tag in ('release/19.0.1.0.5', 'release/19.0.1.0.6'):
            with self.subTest(tag=tag):
                self.tags = {tag: NEW}
                self.assertEqual(self.main('run', '--environment', 'production', '--tag', tag), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused older_candidate')
        self.assertFalse(self.compose_stops())

    def test_production_without_a_tag_is_refused_before_any_command(self):
        self.use_production(OLD, [1, 0, 6])
        self.tags = {'release/19.0.1.0.7': NEW}
        self.assertEqual(self.main('run', '--environment', 'production'), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused tag_required')
        self.assertEqual(self.runner.calls, [])

    def test_production_resolves_annotated_and_lightweight_tags_to_their_commit(self):
        for annotated in (True, False):
            with self.subTest(annotated=annotated):
                self.runner.calls.clear()
                self.use_production(OLD, [1, 0, 6])
                self.tags = {'release/19.0.1.0.7': NEW}
                self.annotated = {'release/19.0.1.0.7'} if annotated else set()
                self.assertEqual(self.main('run', '--environment', 'production', '--tag', 'release/19.0.1.0.7'),
                                 release.EXIT_OK)
                self.assertEqual(self.served(), NEW)
                listing = next(call for call in self.runner.calls if 'ls-remote' in call)
                self.assertEqual(listing[-2:], ['refs/tags/release/19.0.1.0.7', 'refs/tags/release/19.0.1.0.7^{}'])
                self.assertIn(['docker', 'pull', '--quiet', '--platform', 'linux/amd64', f'{REGISTRY}/liwan-release:{NEW}'], self.runner.calls)

    def test_staging_resolves_an_annotated_tag_to_its_commit(self):
        self.use_environment('staging', OLD, [1, 0, 6])
        self.tags = {'release/19.0.1.0.7': NEW}
        self.annotated = {'release/19.0.1.0.7'}
        self.assertEqual(self.main('run', '--environment', 'staging'), release.EXIT_OK)
        self.assertEqual(self.served(), NEW)

    def test_production_refuses_a_malformed_tag_before_any_command(self):
        self.use_production(OLD, [1, 0, 6])
        for tag in ('main', 'release/19.0.1.0', 'release/19.0.1.0.7.1', 'v1.0.7', 'refs/tags/release/19.0.1.0.7', '',
                    'release/19.0.1.0.7\n', 'release/19.0.\u0661.0.7', 'release/19.0.01.0.7', 'release/19.0.1.0.07'):
            with self.subTest(tag=tag):
                self.assertEqual(self.main('run', '--environment', 'production', '--tag', tag), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused invalid_tag')
        self.assertEqual(self.runner.calls, [])

    def test_production_refuses_a_tag_that_does_not_exist_before_any_image_is_pulled(self):
        self.use_production(OLD, [1, 0, 6])
        self.tags = {'release/19.0.1.0.8': NEW}
        self.assertEqual(self.main('run', '--environment', 'production', '--tag', 'release/19.0.1.0.7'), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused tag_not_found')
        self.assertFalse(self.commands('fetch') or self.product_pulls() or self.compose_stops())
        self.assertFalse([call for call in self.runner.calls if call[:2] == ['docker', 'pull']])

    def test_a_repeated_tag_is_refused_not_last_wins(self):
        self.use_production(OLD, [1, 0, 6])
        self.tags = {'release/19.0.1.0.7': NEW, 'release/19.0.1.0.8': 'c' * 40}
        self.assertEqual(self.main('run', '--environment', 'production', '--tag', 'release/19.0.1.0.7',
                                   '--tag', 'release/19.0.1.0.8'), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused tag_repeated')
        self.assertEqual(self.runner.calls, [])

    def test_a_tag_is_refused_for_staging_and_the_other_commands(self):
        self.tags = {'release/19.0.1.0.7': NEW}
        for argv, reason in ((('run', '--environment', 'staging', '--tag', 'release/19.0.1.0.7'), 'tag_not_allowed'),
                             (('rollback', '--environment', 'production', '--tag', 'release/19.0.1.0.7'), 'tag_not_allowed'),
                             (('status', '--environment', 'production', '--tag', 'release/19.0.1.0.7'), 'tag_not_allowed')):
            with self.subTest(argv=argv):
                self.assertEqual(self.main(*argv), release.EXIT_REFUSED)
                self.assertEqual(self.result(), f'refused {reason}')
        self.assertEqual(self.runner.calls, [])

    # --- staging candidate (the same release tags as production) -----------------------------------------
    def test_staging_applies_the_highest_release_tag(self):
        self.use_environment('staging', OLD, [1, 0, 6])
        self.tags = {'release/19.0.1.0.10': NEW, 'release/19.0.1.0.7': 'c' * 40}
        self.assertEqual(self.main('run', '--environment', 'staging'), release.EXIT_OK)
        listing = next(call for call in self.runner.calls if 'ls-remote' in call)
        self.assertEqual(listing[-1], 'refs/tags/release/*')
        self.assertEqual(self.served(), NEW)
        self.assertEqual(json.loads((self.state / 'served.json').read_text())['version'], [1, 0, 10])

    def test_staging_amd64_host_accepts_a_dual_document(self):
        self.machine = 'x86_64'
        self.use_environment('staging', OLD, [1, 0, 6])
        self.tags = {'release/19.0.1.0.7': NEW}
        self.assertEqual(self.main('run', '--environment', 'staging'), release.EXIT_OK)
        self.assertEqual(self.product_pulls(), [f'{REGISTRY}/{name}@{AMD64}' for name in CUSTOMER_REFERENCES])

    def test_an_arm64_server_refuses_an_amd64_only_document(self):
        self.machine = 'aarch64'
        self.use_environment('staging', OLD, [1, 0, 6])
        self.vendor_pool()
        self.tags = {'release/19.0.1.0.7': NEW}
        self.document = document(NEW, platforms=('linux/amd64',))
        self.assertEqual(self.main('run', '--environment', 'company'), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused document_invalid')
        self.assertIn('has no linux/arm64 image', self.log_stream.getvalue())
        self.assertFalse(self.product_pulls() or self.compose_stops())

    def test_the_document_is_pulled_fresh_and_removed_after_every_read(self):
        for _ in range(2):
            self.runner.calls.clear()
            self.assertEqual(self.main(), release.EXIT_OK)
            image = f'{REGISTRY}/liwan-release:{NEW}'
            self.assertIn(['docker', 'pull', '--quiet', '--platform', 'linux/amd64', image], self.runner.calls)
            self.assertIn(['docker', 'rmi', image], self.runner.calls)
            self.serve(OLD)

    def test_staging_refuses_a_tag_that_is_not_on_main(self):
        self.use_environment('staging', OLD, [1, 0, 6])
        self.tags = {'release/19.0.1.0.7': NEW}
        self.on_main = False
        self.assertEqual(self.main('run', '--environment', 'staging'), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused not_on_main')
        self.assertFalse(self.compose_stops() or self.product_pulls())

    def test_staging_refuses_a_lower_or_equal_version(self):
        self.use_environment('staging', OLD, [1, 0, 6])
        for tags in ({'release/19.0.1.0.5': NEW}, {'release/19.0.1.0.6': NEW}):
            with self.subTest(tags=tags):
                self.tags = tags
                self.assertEqual(self.main('run', '--environment', 'staging'), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused older_candidate')
        self.assertFalse(self.compose_stops())

    # --- the staging proof ---------------------------------------------------------------------------------
    def public_key(self):
        path = self.root / 'release-proof.pub'
        path.write_text('the fake verifier never reads this\n', encoding='ascii')
        path.chmod(0o644)
        return path

    def upstream_public_key(self):
        path = self.root / 'upstream-proof.pub'
        path.write_text('the fake verifier never reads the Liwan host key either\n', encoding='ascii')
        path.chmod(0o644)
        return path

    def drop_config(self, *keys, environment=None):
        config = self.paths.config_root / f'{environment or self.environment}.env'
        config.write_text(''.join(line for line in config.read_text().splitlines(keepends=True)
                                  if line.partition('=')[0] not in keys))

    def add_config(self, lines, environment=None):
        config = self.paths.config_root / f'{environment or self.environment}.env'
        config.write_text(config.read_text() + lines)

    def require_proof(self, environment=None):
        """The verifying environment: a proof URL and the pinned public key, as production will hold them."""
        self.add_config(f'{release.PROOF_URL_KEY}=https://staging.example/_liwan/release-proof/\n'
                        f'{release.PROOF_PUBLIC_KEY_KEY}={self.public_key()}\n', environment)

    def sign_proof(self, directory=None):
        """The signing environment: its private key and the directory the edge serves."""
        key = self.root / 'release-proof.key'
        key.write_text('the fake signer never reads this\n', encoding='ascii')
        key.chmod(0o600)
        if directory is None:
            directory = self.root / 'served-proof'
            directory.mkdir()
        self.proof_dir = Path(directory)
        self.add_config(f'{release.PROOF_KEY_FILE_KEY}={key}\n{release.PROOF_DIR_KEY}={self.proof_dir}\n')

    def served_proof(self, url):
        """What the proof URL of a commit answers when a test says nothing: a valid proof of that commit's tag and the
        current document."""
        commit = url.rsplit('/', 1)[-1].removesuffix('.json')
        tag = next((name for name, value in self.tags.items() if value == commit), 'release/19.0.1.0.7')
        return self.proof_body(tag=tag, commit=commit)

    def proof_body(self, **changes):
        """A proof file for the candidate, signing the document FakeRunner writes out of the document image."""
        payload = {'tag': 'release/19.0.1.0.7', 'commit': NEW, 'environment': 'staging',
                   'releaseDocumentDigest': proof.document_digest(self.document_raw if self.document_raw is not None
                                                                  else json.dumps(self.document).encode()),
                   'at': '2026-11-24T10:00:00+00:00'}
        payload.update(changes)
        return proof.canonical({'contract': proof.CONTRACT, 'payload': payload,
                                'signature': base64.b64encode(b'fake-signature').decode('ascii')})

    def pulls(self):
        return [call for call in self.runner.calls if call[:2] == ['docker', 'pull']]

    def test_a_missing_staging_proof_refuses_before_anything_stops_or_is_recorded(self):
        self.require_proof()
        with mock.patch.object(proof, 'https_get',
                               side_effect=proof.ProofError(proof.PROOF_MISSING, 'the proof URL answers HTTP 404')):
            self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused staging_proof_missing')
        self.assertIn(NEW, self.log_stream.getvalue())
        self.assertNotIn('staging.example', self.log_stream.getvalue())  # the URL is masked in the log
        self.assertEqual(self.pulls(), [])  # before the document image and every product image
        self.assertEqual(self.compose_stops(), [])
        self.assertEqual(self.worker_mutations(), [])
        self.assertFalse((self.state / 'run.json').exists() or (self.state / 'failed.json').exists())
        self.assertEqual(self.served(), OLD)

    def test_an_invalid_staging_proof_refuses_before_anything_stops_or_is_recorded(self):
        self.require_proof()
        cases = {'wrong tag': (self.proof_body(tag='release/19.0.1.0.8'), False),
                 'wrong commit': (self.proof_body(commit=OLD), False),
                 'wrong document digest': (self.proof_body(releaseDocumentDigest='0' * 64), False),
                 'signature no pinned key made': (self.proof_body(), True)}
        for name, (body, verify_fails) in cases.items():
            with self.subTest(name):
                self.runner.calls.clear()
                self.proof_verify_fails = verify_fails
                with mock.patch.object(proof, 'https_get', return_value=body):
                    self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused staging_proof_invalid')
                self.assertEqual(self.compose_stops(), [])
                self.assertEqual(self.worker_mutations(), [])
                self.assertFalse((self.state / 'run.json').exists() or (self.state / 'failed.json').exists())
                self.assertEqual(self.served(), OLD)

    def test_a_valid_staging_proof_lets_the_release_through(self):
        self.require_proof()
        with mock.patch.object(proof, 'https_get', return_value=self.proof_body()) as fetch:
            self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual([call[0] for call in fetch.call_args_list],  # the staging proof first, then the upstream one
                         [(f'https://staging.example/_liwan/release-proof/{NEW}.json',), (f'{UPSTREAM_PROOF_URL}{NEW}.json',)])
        self.assertIn('-verify', next(call for call in self.runner.calls if call[0] == 'openssl'))
        self.assertEqual(self.served(), NEW)

    def test_without_a_staging_pair_nothing_but_the_upstream_proof_is_fetched_signed_or_checked(self):
        with mock.patch.object(proof, 'https_get', return_value=self.proof_body()) as fetch:
            self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual([call[0] for call in fetch.call_args_list], [(f'{UPSTREAM_PROOF_URL}{NEW}.json',)])
        self.assertEqual([call for call in self.runner.calls if call[0] == 'openssl' and '-verify' not in call], [])
        self.assertEqual(self.served(), NEW)
        self.assertFalse((self.state / 'proof').exists())
        # A `highest` environment may release ungated, but never silently: the run says so once.
        log = self.log_stream.getvalue()
        self.assertIn(f'{release.PROOF_URL_KEY} and {release.PROOF_PUBLIC_KEY_KEY} are unset', log)
        self.assertIn('LIWAN_RELEASE_TAG_POLICY=highest', log)
        # Without a signing key it also states explicitly that it signs nothing so no environment can pin it.
        self.assertIn(f'{release.PROOF_KEY_FILE_KEY} is unset', log)
        self.assertIn('signs nothing', log)

    def test_an_explicit_environment_is_refused_without_the_proof_pair(self):
        """Production's policy names one tag, so a missing pair would release with the gate silently off."""
        config = self.paths.config_root / 'production.env'
        base = config.read_text()
        cases = {'no pair': '',
                 'url only': f'{release.PROOF_URL_KEY}=https://staging.example/_liwan/release-proof/\n',
                 'key only': f'{release.PROOF_PUBLIC_KEY_KEY}={self.public_key()}\n'}
        for name, lines in cases.items():
            with self.subTest(name):
                self.log_stream.truncate(0)
                self.log_stream.seek(0)
                self.use_environment('production', OLD, [1, 0, 6])
                self.tags = {'release/19.0.1.0.7': NEW}
                config.write_text(base + lines)
                with mock.patch.object(proof, 'https_get', side_effect=AssertionError('the gate ran')):
                    self.assertEqual(self.main('run', '--environment', 'production', '--tag', self.tag),
                                     release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused invalid_config')
                self.assertEqual(self.pulls(), [])
                self.assertFalse(self.compose_stops() or (self.state / 'run.json').exists())
                self.assertIn(release.PROOF_URL_KEY, self.log_stream.getvalue())
                self.assertIn(release.PROOF_PUBLIC_KEY_KEY, self.log_stream.getvalue())

    def test_an_explicit_environment_with_the_pair_verifies_and_releases(self):
        """The same production config with both keys is gated: the proof decides, not the environment's name."""
        self.use_environment('production', OLD, [1, 0, 6])
        self.require_proof('production')
        self.tags = {'release/19.0.1.0.7': NEW}
        with mock.patch.object(proof, 'https_get', return_value=self.proof_body()) as fetch:
            self.assertEqual(self.main('run', '--environment', 'production', '--tag', self.tag), release.EXIT_OK)
        self.assertEqual(fetch.call_args_list[0][0], (f'https://staging.example/_liwan/release-proof/{NEW}.json',))
        self.assertEqual(self.served(), NEW)

    def test_the_proof_configuration_is_a_pair_of_https_values(self):
        config = self.paths.config_root / 'staging.env'
        base = config.read_text()
        key = self.public_key()
        for lines in (f'{release.PROOF_URL_KEY}=https://staging.example/_liwan/release-proof/\n',
                      f'{release.PROOF_PUBLIC_KEY_KEY}={key}\n',
                      f'{release.PROOF_URL_KEY}=http://staging.example/_liwan/release-proof/\n'
                      f'{release.PROOF_PUBLIC_KEY_KEY}={key}\n',
                      f'{release.PROOF_URL_KEY}=/_liwan/release-proof/\n{release.PROOF_PUBLIC_KEY_KEY}={key}\n'):
            with self.subTest(lines=lines):
                config.write_text(base + lines)
                self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused invalid_config')
                self.assertEqual(self.pulls(), [])
                self.assertFalse((self.state / 'run.json').exists())

    def test_nothing_to_do_and_a_resumed_run_never_reach_the_proof_gate(self):
        self.require_proof()
        with mock.patch.object(proof, 'https_get', side_effect=AssertionError('the gate ran')) as fetch:
            self.tags = {'release/19.0.1.0.7': OLD}
            self.assertEqual(self.main(), release.EXIT_OK)
            self.assertEqual(self.result(), f'nothing to do: serving {OLD}')
            self.assertEqual(fetch.call_count, 0)
            self.tags = {'release/19.0.1.0.7': NEW}
            self.interrupted('captured')
            self.assertEqual(self.main(), release.EXIT_OK)
            self.assertEqual(fetch.call_count, 0)
        self.assertEqual(self.served(), NEW)

    def test_no_configuration_skips_a_required_proof(self):
        self.require_proof()
        self.add_config('LIWAN_RELEASE_PROOF_OPTIONAL=1\nLIWAN_RELEASE_SKIP_PROOF=true\n')
        with mock.patch.object(proof, 'https_get', side_effect=proof.ProofError(proof.PROOF_MISSING)):
            self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused staging_proof_missing')
        self.assertFalse(self.compose_stops() or self.worker_mutations())
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.main('run', '--environment', 'staging', '--skip-proof')

    # --- the upstream proof and the image sets -------------------------------------------------------------
    def vendor_pool(self):
        """A separate simulated company host: never the managed staging or customer production environment."""
        if self.environment != 'company':
            config = read_env_file(self.paths.config_root / f'{self.environment}.env')
            shared = self.root / 'shared-company.env'
            shutil.copyfile(config['LIWAN_SHARED_ENV_FILE'], shared)
            shutil.copy(self.paths.config_root / f'{self.environment}.env', self.paths.config_root / 'company.env')
            self.environment = 'company'
            self.drop_config('LIWAN_SHARED_ENV_FILE')
            self.add_config(f'LIWAN_SHARED_ENV_FILE={shared}\n')
            self.plan = release.pools.plan({}, self.environment, self.paths.state_root)
            pool = self.plan.paths('default')
            pool.root.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(self.pool.root, pool.root)
            self.pool, self.state = pool, pool.state
        self.drop_config(release.UPSTREAM_PROOF_URL_KEY, release.UPSTREAM_PROOF_PUBLIC_KEY_KEY)
        self.add_config(f'{pools.IMAGE_SETS_KEY}=default:vendor\n')
        self.sign_proof()

    def assert_nothing_changed(self):
        """A refusal before any product image is pulled: no stop, no worker change, no record, the old release served."""
        self.assertEqual(self.product_pulls(), [])
        self.assertEqual(self.compose_stops(), [])
        self.assertEqual(self.worker_mutations(), [])
        self.assertFalse((self.state / 'run.json').exists() or (self.state / 'failed.json').exists())
        self.assertEqual(self.served(), OLD)

    def test_a_customer_pool_without_the_upstream_pair_is_refused_before_anything_changes(self):
        self.drop_config(release.UPSTREAM_PROOF_URL_KEY, release.UPSTREAM_PROOF_PUBLIC_KEY_KEY)
        with mock.patch.object(proof, 'https_get', side_effect=AssertionError('the gate ran')):
            self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused upstream_proof_not_configured')
        self.assertEqual(self.pulls(), [])
        self.assertIn(release.UPSTREAM_PROOF_URL_KEY, self.log_stream.getvalue())
        self.assert_nothing_changed()

    def test_the_upstream_pair_is_validated_like_the_staging_pair(self):
        key = self.upstream_public_key()
        for name, lines in {'url only': f'{release.UPSTREAM_PROOF_URL_KEY}={UPSTREAM_PROOF_URL}\n',
                            'key only': f'{release.UPSTREAM_PROOF_PUBLIC_KEY_KEY}={key}\n',
                            'http url': f'{release.UPSTREAM_PROOF_URL_KEY}=http://liwan-host.example/_liwan/release-proof/\n'
                                        f'{release.UPSTREAM_PROOF_PUBLIC_KEY_KEY}={key}\n'}.items():
            with self.subTest(name):
                self.drop_config(release.UPSTREAM_PROOF_URL_KEY, release.UPSTREAM_PROOF_PUBLIC_KEY_KEY)
                self.add_config(lines)
                self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused invalid_config')
                self.assert_nothing_changed()

    def test_an_upstream_pair_naming_this_environments_own_signing_key_is_refused(self):
        self.sign_proof()
        own_pub = self.root / 'release-proof.key.pub'
        own_pub.write_text('the fake signer never reads this\n', encoding='ascii')
        own_pub.chmod(0o644)
        self.drop_config(release.UPSTREAM_PROOF_PUBLIC_KEY_KEY)
        self.add_config(f'{release.UPSTREAM_PROOF_PUBLIC_KEY_KEY}={own_pub}\n')
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused invalid_config')
        self.assertIn(release.UPSTREAM_PROOF_PUBLIC_KEY_KEY, self.log_stream.getvalue())
        self.assert_nothing_changed()

    def test_an_unreachable_upstream_proof_refuses_before_anything_changes(self):
        with mock.patch.object(proof, 'https_get',
                               side_effect=proof.ProofError(proof.PROOF_MISSING, 'the proof URL is unreachable: timed out')):
            self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused upstream_proof_missing')
        self.assertEqual(self.pulls(), [])
        self.assertIn(NEW, self.log_stream.getvalue())
        self.assertNotIn('liwan-host.example', self.log_stream.getvalue())  # the URL is masked in the log
        self.assert_nothing_changed()

    def test_an_upstream_proof_that_does_not_establish_the_candidate_is_refused(self):
        cases = {'wrong tag': (self.proof_body(tag='release/19.0.1.0.8'), False),
                 'wrong commit': (self.proof_body(commit=OLD), False),
                 'wrong document digest': (self.proof_body(releaseDocumentDigest='0' * 64), False),
                 'signature the pinned key did not make': (self.proof_body(), True)}
        for name, (body, verify_fails) in cases.items():
            with self.subTest(name):
                self.runner.calls.clear()
                self.proof_verify_fails = verify_fails
                with mock.patch.object(proof, 'https_get', return_value=body):
                    self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused upstream_proof_invalid')
                self.assert_nothing_changed()

    def test_a_valid_upstream_proof_lets_the_release_through(self):
        with mock.patch.object(proof, 'https_get', side_effect=self.served_proof) as fetch:
            self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual([call[0] for call in fetch.call_args_list], [(f'{UPSTREAM_PROOF_URL}{NEW}.json',)])
        self.assertIn('-verify', next(call for call in self.runner.calls if call[0] == 'openssl'))
        self.assertEqual(self.served(), NEW)

    def test_the_upstream_proof_applies_beside_the_staging_proof_and_both_must_pass(self):
        self.require_proof()
        good, bad = self.proof_body(), self.proof_body(commit=OLD)
        for name, (staging, upstream, reason) in {'staging bad': (bad, good, 'refused staging_proof_invalid'),
                                                  'upstream bad': (good, bad, 'refused upstream_proof_invalid')}.items():
            with self.subTest(name):
                answers = {'https://staging.example/_liwan/release-proof/': staging, UPSTREAM_PROOF_URL: upstream}
                with mock.patch.object(proof, 'https_get', side_effect=lambda url: answers[url.removesuffix(f'{NEW}.json')]):
                    self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), reason)
                self.assert_nothing_changed()

    def test_a_tampered_vendor_digest_changes_the_document_digest_and_voids_the_signed_proof(self):
        signed = self.proof_body()
        old_digest = proof.document_digest(json.dumps(self.document).encode())
        tampered = 'sha256:' + 'e' * 64
        self.document['platforms']['liwan-odoo-vendor']['linux/amd64'] = tampered
        self.document['images']['liwan-odoo-vendor'] = f'{REGISTRY}/liwan-odoo-vendor@{tampered}'
        self.assertNotEqual(proof.document_digest(json.dumps(self.document).encode()), old_digest)
        with mock.patch.object(proof, 'https_get', return_value=signed):
            self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused upstream_proof_invalid')
        self.assertIn('releaseDocumentDigest', self.log_stream.getvalue())
        self.assertEqual(self.product_pulls(), [])  # the vendor image the proof did not cover is never pulled
        self.assertEqual(self.served(), OLD)

    def test_the_proof_of_the_release_the_liwan_host_signs_covers_the_vendor_artifacts(self):
        self.vendor_pool()
        self.assertEqual(self.main(), release.EXIT_OK)
        payload = json.loads((self.proof_dir / f'{NEW}.json').read_text())['payload']
        self.assertEqual(payload['releaseDocumentDigest'], proof.document_digest(json.dumps(self.document).encode()))
        self.assertIn(b'liwan-odoo-vendor', json.dumps(self.document).encode())

    def test_a_vendor_pool_skips_the_gate_and_signs_the_release(self):
        self.vendor_pool()
        with mock.patch.object(proof, 'https_get', side_effect=AssertionError('the gate ran')) as fetch:
            self.assertEqual(self.main(), release.EXIT_OK)
        fetch.assert_not_called()
        self.assertEqual(self.served(), NEW)
        self.assertTrue((self.proof_dir / f'{NEW}.json').is_file())

    def test_a_vendor_pool_that_cannot_sign_is_refused_before_anything_changes(self):
        self.vendor_pool()
        config_keys = (release.PROOF_KEY_FILE_KEY, release.PROOF_DIR_KEY)
        config = self.paths.config_root / 'company.env'
        full = config.read_text()
        for name, dropped in {'no key and no directory': config_keys, 'no key': config_keys[:1], 'no directory': config_keys[1:]}.items():
            with self.subTest(name):
                config.write_text(full)
                self.drop_config(*dropped)
                self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused liwan_host_not_signing')
                self.assertEqual(self.pulls(), [])
                self.assert_nothing_changed()

    def test_a_vendor_pool_that_also_names_the_upstream_pair_is_refused(self):
        self.vendor_pool()
        self.add_config(f'{release.UPSTREAM_PROOF_URL_KEY}={UPSTREAM_PROOF_URL}\n'
                        f'{release.UPSTREAM_PROOF_PUBLIC_KEY_KEY}={self.upstream_public_key()}\n')
        with mock.patch.object(proof, 'https_get', side_effect=AssertionError('the gate ran')):
            self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused invalid_config')
        self.assert_nothing_changed()

    def test_an_unknown_image_set_is_refused_before_any_command_runs(self):
        for value in ('default:partner', 'other:vendor', 'default:vendor,default:customer', 'default'):
            with self.subTest(value=value):
                self.add_config(f'{pools.IMAGE_SETS_KEY}={value}\n')
                self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused invalid_pools')
                self.assertEqual(self.runner.calls, [])
                self.drop_config(pools.IMAGE_SETS_KEY)

    def pulled_and_tagged(self):
        return ([call[-1] for call in self.runner.calls if call[:2] == ['docker', 'pull'] and 'liwan-release' not in call[-1]],
                [call[2:] for call in self.runner.calls if call[:2] == ['docker', 'tag']])

    def test_a_customer_pool_never_pulls_tags_or_records_a_vendor_image(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        pulled, tagged = self.pulled_and_tagged()
        self.assertEqual(pulled, [f'{REGISTRY}/{name}@{AMD64}' for name in CUSTOMER_REFERENCES])
        self.assertEqual(tagged, [[f'{REGISTRY}/{name}@{AMD64}', f'{name}:{NEW}'] for name in CUSTOMER_REFERENCES])
        recorded = json.loads((self.state / f'releases/{NEW}.json').read_text())['images']
        self.assertEqual(recorded, [item for name in CUSTOMER_REFERENCES for item in (f'{REGISTRY}/{name}@{AMD64}', f'{name}:{NEW}')])
        self.assertFalse([call for call in self.runner.calls if any(name in word for word in call for name in VENDOR_REFERENCES)])

    def test_a_vendor_pool_pulls_the_vendor_images_and_tags_them_as_the_customer_names(self):
        self.vendor_pool()
        self.assertEqual(self.main(), release.EXIT_OK)
        pulled, tagged = self.pulled_and_tagged()
        images = {'liwan-guard': f'{REGISTRY}/liwan-guard@{AMD64}',
                  'liwan-odoo': f'{REGISTRY}/liwan-odoo-vendor@{VENDOR_AMD64}',
                  'liwan-web': f'{REGISTRY}/liwan-web-vendor@{VENDOR_AMD64}'}
        self.assertEqual(pulled, list(images.values()))
        self.assertEqual(tagged, [[image, f'{name}:{NEW}'] for name, image in images.items()])
        self.assertEqual(json.loads((self.state / f'releases/{NEW}.json').read_text())['images'],
                         [item for name, image in images.items() for item in (image, f'{name}:{NEW}')])

    # --- one uniform document, two architectures --------------------------------------------------------------
    def dual_document(self):
        self.document = document(NEW, platforms=('linux/amd64', 'linux/arm64'))

    def expected_images(self, platform, vendor):
        names = {'liwan-guard': 'liwan-guard', 'liwan-odoo': 'liwan-odoo-vendor' if vendor else 'liwan-odoo',
                 'liwan-web': 'liwan-web-vendor' if vendor else 'liwan-web'}
        return [f'{REGISTRY}/{reference}@{digests(reference)[platform]}' for reference in names.values()]

    def test_an_arm64_vendor_pool_takes_the_arm64_digests_of_the_one_document_and_never_an_amd64_one(self):
        self.vendor_pool()
        self.dual_document()
        self.machine = 'aarch64'
        self.assertEqual(self.main(), release.EXIT_OK)
        pulled, tagged = self.pulled_and_tagged()
        self.assertEqual(pulled, self.expected_images('linux/arm64', vendor=True))
        self.assertEqual([image for image, _ in tagged], pulled)
        self.assertFalse({AMD64, VENDOR_AMD64} & {image.partition('@')[2] for image in pulled})

    def test_an_amd64_vendor_pool_and_a_customer_pool_take_only_amd64_digests_of_a_document_that_also_has_arm64(self):
        for vendor in (False, True):
            with self.subTest(vendor=vendor):
                if vendor:
                    self.vendor_pool()
                    self.serve(OLD)
                    self.runner.calls.clear()
                self.dual_document()
                self.assertEqual(self.main(), release.EXIT_OK)
                pulled, _ = self.pulled_and_tagged()
                self.assertEqual(pulled, self.expected_images('linux/amd64', vendor=vendor))
                self.assertFalse({ARM64, VENDOR_ARM64} & {image.partition('@')[2] for image in pulled})
                if not vendor:
                    self.assertFalse([call for call in self.runner.calls if any(name in word for word in call for name in VENDOR_REFERENCES)])

    def test_a_customer_pool_on_an_arm64_host_is_refused_before_any_command(self):
        self.dual_document()
        for machine in ('aarch64', 'arm64'):
            with self.subTest(machine=machine):
                self.machine = machine
                self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused pool_platform_refused')
                self.assertEqual(self.runner.calls, [])
                self.assertFalse((self.state / 'run.json').exists())
                self.assertEqual(self.served(), OLD)

    def test_an_arm64_vendor_pool_refuses_a_document_without_arm64_and_never_falls_back_to_amd64(self):
        self.vendor_pool()
        self.machine = 'aarch64'
        self.document = document(NEW, platforms=('linux/amd64',))
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused document_invalid')
        self.assertFalse(self.product_pulls() or self.compose_stops() or self.worker_mutations())
        self.assertFalse((self.state / 'run.json').exists())
        self.assertEqual(self.served(), OLD)

    def test_a_reference_the_document_lacks_for_the_host_platform_is_a_clean_refusal_not_a_key_error(self):
        releaser = object.__new__(release.Releaser)
        releaser.environment = 'company'
        releaser.platform = 'linux/arm64'
        releaser.run_command = lambda argv, **options: (0, self.builds)
        for broken in ('platform', 'reference'):
            with self.subTest(broken=broken):
                self.dual_document()
                if broken == 'platform':
                    del self.document['platforms']['liwan-odoo-vendor']['linux/arm64']
                else:
                    del self.document['platforms']['liwan-odoo-vendor']
                with self.assertRaises(release.ReleaseError) as caught:
                    releaser.images(REPOSITORY, self.document, pools.VENDOR_SET)
                self.assertEqual((caught.exception.reason, caught.exception.exit_code), ('document_invalid', release.EXIT_REFUSED))

    def test_an_image_of_another_architecture_after_the_pull_is_refused_before_anything_stops(self):
        self.vendor_pool()
        self.dual_document()
        self.machine = 'aarch64'
        wrong = f'{REGISTRY}/liwan-odoo-vendor@{VENDOR_ARM64}'
        self.image_platforms = {wrong: 'linux/amd64'}  # a pull of a digest from another architecture succeeds silently
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused image_platform_mismatch')
        self.assertIn(wrong, self.log_stream.getvalue())
        self.assertEqual(self.compose_stops(), [])
        self.assertEqual(self.worker_mutations(), [])
        self.assertFalse([call for call in self.commands('tag') if wrong in call])  # the image of the wrong platform is never tagged
        self.assertEqual(self.served(), OLD)

    def test_an_image_whose_platform_cannot_be_read_is_refused_before_anything_stops(self):
        image = f'{REGISTRY}/liwan-odoo@{AMD64}'
        for name, answer, said in (('the inspect fails', None, 'cannot be inspected'), ('it prints nothing', '', 'is of no platform')):
            with self.subTest(name):
                self.image_platforms = {image: answer}
                self.log_stream.truncate(0)
                self.runner.calls.clear()
                self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused image_platform_mismatch')
                self.assertIn(said, self.log_stream.getvalue())
                self.assertEqual(self.compose_stops(), [])
                self.assertFalse([call for call in self.commands('tag') if image in call])
                self.assertEqual(self.served(), OLD)

    def test_an_external_image_of_another_architecture_is_refused_too(self):
        pgvector = 'pgvector/pgvector:pg16@sha256:' + 'c' * 64
        self.external = f'{pgvector}\n'
        self.image_platforms = {pgvector: 'linux/arm64'}
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused image_platform_mismatch')
        self.assertEqual(self.compose_stops(), [])
        self.assertEqual(self.served(), OLD)

    def test_a_tampered_platform_field_voids_the_proof_of_a_customer_pool(self):
        self.dual_document()
        signed = self.proof_body()
        for name, tamper in {
                'digests swapped between the platforms': lambda platforms: platforms['liwan-odoo'].update(
                    {'linux/amd64': platforms['liwan-odoo']['linux/arm64'], 'linux/arm64': platforms['liwan-odoo']['linux/amd64']}),
                'an amd64 digest replaced': lambda platforms: platforms['liwan-odoo'].update({'linux/amd64': 'sha256:' + 'e' * 64}),
                'the platform entries reordered': lambda platforms: platforms.update(
                    {'liwan-odoo': dict(reversed(list(platforms['liwan-odoo'].items())))})}.items():
            with self.subTest(name):
                self.dual_document()
                digest = proof.document_digest(json.dumps(self.document).encode())
                tamper(self.document['platforms'])
                self.assertNotEqual(proof.document_digest(json.dumps(self.document).encode()), digest)
                self.runner.calls.clear()
                with mock.patch.object(proof, 'https_get', return_value=signed):
                    self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused upstream_proof_invalid')
                self.assertEqual(self.product_pulls(), [])

    def test_a_document_lacking_the_vendor_images_is_refused_by_every_pool(self):
        for vendor in (False, True):
            with self.subTest(vendor=vendor):
                if vendor:
                    self.vendor_pool()
                self.document = document(NEW)
                for reference in VENDOR_REFERENCES:
                    del self.document['images'][reference]
                    del self.document['platforms'][reference]
                self.runner.calls.clear()
                self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused document_images_mismatch')
                self.assertEqual(self.product_pulls(), [])
                self.assertEqual(self.compose_stops(), [])

    def drop_vendor_builds(self, keep=()):
        """The release of a commit before its first vendor build: the builds list and the document name no vendor image (except ``keep``)."""
        gone = [reference for reference in VENDOR_REFERENCES if reference not in keep]
        self.builds = ''.join(line + '\n' for line in self.builds.splitlines() if not any(f'/{reference}\t' in line for reference in gone))
        self.document = document(NEW)
        for reference in gone:
            del self.document['images'][reference]
            del self.document['platforms'][reference]

    def test_a_vendor_pool_with_a_document_of_no_vendor_builds_runs_the_customer_images_and_still_signs(self):
        self.vendor_pool()
        self.drop_vendor_builds()
        with mock.patch.object(proof, 'https_get', side_effect=AssertionError('the gate ran')) as fetch:
            self.assertEqual(self.main(), release.EXIT_OK)
        fetch.assert_not_called()
        pulled, tagged = self.pulled_and_tagged()
        self.assertEqual(pulled, [f'{REGISTRY}/{name}@{AMD64}' for name in CUSTOMER_REFERENCES])
        self.assertEqual(tagged, [[f'{REGISTRY}/{name}@{AMD64}', f'{name}:{NEW}'] for name in CUSTOMER_REFERENCES])
        self.assertEqual(self.served(), NEW)
        signed = json.loads((self.proof_dir / f'{NEW}.json').read_text())['payload']
        self.assertEqual(signed['releaseDocumentDigest'], proof.document_digest(json.dumps(self.document).encode()))

    def test_a_vendor_pool_refuses_a_partial_set_of_vendor_builds(self):
        self.vendor_pool()
        for kept in VENDOR_REFERENCES:
            with self.subTest(kept=kept):
                self.drop_vendor_builds(keep=(kept,))
                self.runner.calls.clear()
                self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused document_images_mismatch')
                self.assertEqual(self.product_pulls(), [])
                self.assertEqual(self.compose_stops(), [])

    def add_third_vendor_build(self):
        """A vendor build (``liwan-guard-vendor``) whose customer twin ``liwan-guard`` has no entry in the vendor image mapping."""
        reference = 'liwan-guard-vendor'
        self.builds += f'{REGISTRY}/{reference}\t{reference}\tguard-vendor\tDockerfile\t.\t\n'
        self.document['images'][reference] = f'{REGISTRY}/{reference}@{VENDOR_AMD64}'
        self.document['platforms'][reference] = {'linux/amd64': VENDOR_AMD64}
        return reference

    def test_a_customer_pool_filters_vendor_builds_by_their_suffix_not_by_the_known_pair(self):
        reference = self.add_third_vendor_build()
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.pulled_and_tagged()[0], [f'{REGISTRY}/{name}@{AMD64}' for name in CUSTOMER_REFERENCES])
        self.assertFalse([call for call in self.runner.calls if any(reference in word for word in call)])

    def test_a_vendor_pool_refuses_a_vendor_build_that_has_no_twin_in_its_mapping(self):
        self.vendor_pool()
        self.add_third_vendor_build()
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused document_images_mismatch')
        self.assertEqual(self.product_pulls(), [])
        self.assertEqual(self.compose_stops(), [])

    def test_a_resumed_run_keeps_the_image_set_it_was_verified_for_and_asks_for_no_proof(self):
        with mock.patch.object(proof, 'https_get', side_effect=AssertionError('the gate ran')) as fetch:
            self.interrupted('verified')
            self.assertEqual(self.main(), release.EXIT_OK)
        fetch.assert_not_called()
        self.assertEqual(self.served(), NEW)

    def test_a_run_is_refused_when_its_pool_changed_image_set_after_the_candidate_was_verified(self):
        for recorded, configured in (('vendor', 'customer'), ('customer', 'vendor')):
            with self.subTest(recorded=recorded, configured=configured):
                self.serve(OLD)
                self.interrupted('verified')
                run = release.read_json(self.state / 'run.json')
                release.write_json(self.state / 'run.json', {**run, 'imageSet': recorded})
                self.drop_config(pools.IMAGE_SETS_KEY)
                self.add_config(f'{pools.IMAGE_SETS_KEY}=default:{configured}\n')
                self.runner.calls.clear()
                with mock.patch.object(proof, 'https_get', side_effect=AssertionError('the gate ran')):
                    self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused image_set_changed')
                self.assertEqual(self.product_pulls(), [])
                self.assertEqual(self.compose_stops(), [])
                self.assertFalse((self.state / 'run.json').exists())  # a refusal before the stop ends the run, so the next one verifies it again

    def assert_image_set_refusal(self, phase, code):
        """Nothing was stopped before `stopping`, so the run is refused; at `stopping` the maintenance page is up and the previous
        release is brought back, the same reason reported as a rollback. Outside `verified` the refusal leaves a failed record: the
        next run of the same candidate answers `nothing to do` until `rollback` clears it."""
        if phase == 'stopping':
            self.assertEqual((code, self.result()), (release.EXIT_FAILED, 'rolled back image_set_changed'))
        else:
            self.assertEqual((code, self.result()), (release.EXIT_REFUSED, 'refused image_set_changed'))
        failed = release.read_json(self.state / 'failed.json')
        if phase == 'verified':
            self.assertIsNone(failed)
            return
        self.assertEqual((failed['commit'], failed['reason']), (NEW, 'image_set_changed'))
        self.assertEqual(self.main(), release.EXIT_HALTED)
        self.assertEqual(self.result(), f'nothing to do: {NEW} failed before (image_set_changed); run "rollback" to try it again')
        self.assertEqual(self.main('rollback', '--environment', 'staging'), release.EXIT_OK)
        self.assertFalse((self.state / 'failed.json').exists())

    def test_a_resumed_run_before_the_upgrade_is_refused_when_its_pool_changed_image_set(self):
        self.add_config(f'{pools.IMAGE_SETS_KEY}=default:vendor\n')  # the record below says customer
        for phase in ('verified', 'quiescing', 'captured', 'stopping', 'snapshotted'):
            with self.subTest(phase=phase):
                self.serve(OLD)
                self.interrupted(phase)
                self.runner.calls.clear()
                with mock.patch.object(proof, 'https_get', side_effect=AssertionError('the gate ran')):
                    code = self.main()
                if phase == 'snapshotted':  # the snapshots exist: swapped back like any rollback
                    self.assertEqual((code, self.result()), (release.EXIT_FAILED, 'rolled back image_set_changed'))
                else:
                    self.assert_image_set_refusal(phase, code)
                self.assertEqual(self.product_pulls(), [])
                self.assertFalse((self.state / 'run.json').exists())
                self.assertEqual(self.served(), OLD)
                (self.state / 'failed.json').unlink(missing_ok=True)

    def test_a_run_record_without_an_image_set_is_refused_cleanly_in_every_phase_before_the_snapshot(self):
        for phase in ('verified', 'quiescing', 'captured', 'stopping'):
            with self.subTest(phase=phase):
                self.serve(OLD)
                self.interrupted(phase)
                run = release.read_json(self.state / 'run.json')
                del run['imageSet']
                release.write_json(self.state / 'run.json', run)
                self.runner.calls.clear()
                self.assert_image_set_refusal(phase, self.main())
                self.assertEqual(self.product_pulls(), [])
                self.assertFalse((self.state / 'run.json').exists())
                (self.state / 'failed.json').unlink(missing_ok=True)

    def interrupted_vendor_run_now_configured_customer(self, phase):
        """An arm64 vendor run left at ``phase``, resumed after the pool was set to the customer set, which arm64 may not run."""
        self.serve(OLD)
        self.interrupted(phase)
        run = release.read_json(self.state / 'run.json')
        release.write_json(self.state / 'run.json', {**run, 'imageSet': pools.VENDOR_SET})
        self.machine = 'aarch64'
        self.runner.calls.clear()

    def test_an_unfinished_arm64_vendor_run_is_still_ended_after_its_pool_was_set_to_customer(self):
        for phase, code, result in (('stopping', release.EXIT_FAILED, 'rolled back image_set_changed'),
                                    ('snapshotted', release.EXIT_FAILED, 'rolled back image_set_changed'),
                                    ('verified', release.EXIT_REFUSED, 'refused image_set_changed')):
            with self.subTest(phase=phase):
                self.interrupted_vendor_run_now_configured_customer(phase)
                self.assertEqual((self.main(), self.result()), (code, result))
                self.assertEqual(self.product_pulls(), [])
                self.assertFalse((self.state / 'run.json').exists())
                self.assertEqual(self.served(), OLD)
                (self.state / 'failed.json').unlink(missing_ok=True)

    def test_a_resume_at_verified_pulls_nothing_for_a_platform_its_image_set_does_not_allow(self):
        self.interrupted('verified')  # a customer record, on a host of a platform the customer set does not run
        run = release.read_json(self.state / 'run.json')
        release.write_json(self.state / 'run.json', {**run, 'document': document(NEW, platforms=('linux/amd64', 'linux/arm64'))})
        self.machine = 'aarch64'
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused pool_platform_refused')
        self.assertEqual(self.product_pulls(), [])
        self.assertEqual(self.compose_stops(), [])
        self.assertFalse((self.state / 'run.json').exists())
        self.assertEqual(self.served(), OLD)

    def test_a_first_deploy_that_finds_its_image_set_changed_at_the_stop_is_halted(self):
        self.add_config(f'{pools.IMAGE_SETS_KEY}=default:vendor\n')  # the record below says customer
        self.interrupted('stopping')
        run = {**release.read_json(self.state / 'run.json'), 'previous': None, 'previousReleaseEnv': None}
        release.write_json(self.state / 'run.json', run)
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'halted image_set_changed')
        halted = release.read_json(self.state / 'halted.json')
        self.assertEqual((halted['commit'], halted['phase'], halted['reason']), (NEW, 'stopping', 'image_set_changed'))
        self.assertEqual(self.product_pulls(), [])
        self.assertFalse((self.state / 'run.json').exists())

    def test_a_signing_environment_writes_the_proof_at_the_commit_step(self):
        self.sign_proof()
        signed_after = []
        original = self.runner.answer

        def watch(argv, stdin):
            if argv[0] == 'openssl' and '-sign' in argv:  # the verifier and key checks of the gates run earlier
                signed_after.append(json.loads((self.state / 'served.json').read_text())['commit'])
            return original(argv, stdin)

        self.runner.answer = watch
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(signed_after, [NEW])  # served.json is written before the signature
        self.assertLess(self.runner.calls.index(['systemctl', 'start', release.SHARED_WORKER_UNIT]),
                        next(i for i, call in enumerate(self.runner.calls) if call[0] == 'openssl' and '-sign' in call))
        record = json.loads((self.proof_dir / f'{NEW}.json').read_text())
        payload = record['payload']
        self.assertEqual((payload['tag'], payload['commit'], payload['environment']),
                         ('release/19.0.1.0.7', NEW, 'staging'))
        self.assertEqual(payload['releaseDocumentDigest'], proof.document_digest(json.dumps(self.document).encode()))
        self.assertRegex(payload['at'], r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00$')
        self.assertEqual(record, json.loads((self.state / f'proof/{NEW}.json').read_text()))
        self.assertEqual(stat.S_IMODE((self.proof_dir / f'{NEW}.json').stat().st_mode), 0o644)
        self.assertFalse((self.proof_dir / f'{NEW}.json.tmp').exists())

    def test_a_failed_proof_signature_is_incomplete_and_the_next_run_signs_it(self):
        self.sign_proof()
        self.proof_sign_fails = True
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), f'incomplete {NEW} release_proof_failed')
        self.assertEqual(json.loads((self.state / 'run.json').read_text())['phase'], 'committed')
        self.assertEqual([call[3] for call in self.template_calls], ['build'])
        self.template_calls.clear()
        self.assertFalse((self.proof_dir / f'{NEW}.json').exists())
        self.proof_sign_fails = False
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.result(), f'committed {NEW}')
        self.assertTrue((self.proof_dir / f'{NEW}.json').is_file())
        self.assertFalse((self.state / 'run.json').exists())
        # Template preparation is durable before committed; finalization does not repeat it.
        self.assertEqual([call[3] for call in self.template_calls], ['prune'])

    def test_a_signing_environment_without_its_proof_directory_is_refused_in_prepare(self):
        self.sign_proof(directory=self.root / 'absent/served-proof')
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused proof_dir_missing')
        self.assertIn(str(self.root / 'absent/served-proof'), self.log_stream.getvalue())
        self.assertEqual(self.compose_stops(), [])
        self.assertEqual(self.worker_mutations(), [])
        self.assertFalse((self.state / 'run.json').exists() or (self.state / 'failed.json').exists())
        self.assertEqual(self.served(), OLD)

    def test_a_missing_or_invalid_signing_key_is_refused_in_prepare_before_anything_stops(self):
        proof_dir = self.root / 'served-proof'
        proof_dir.mkdir()
        config = self.paths.config_root / 'staging.env'
        base = config.read_text()
        real_key = self.root / 'real-signing.key'
        real_key.write_text('PRIVATE-KEY-SECRET-NEVER-LOGGED\n', encoding='ascii')
        real_key.chmod(0o600)
        symlink_key = self.root / 'link-signing.key'
        symlink_key.symlink_to(real_key)
        loose_key = self.root / 'loose-signing.key'
        loose_key.write_text('PRIVATE-KEY-SECRET-NEVER-LOGGED\n', encoding='ascii')
        loose_key.chmod(0o644)
        writable_dir = self.root / 'writable-key-dir'
        writable_dir.mkdir()
        writable_key = writable_dir / 'signing.key'
        writable_key.write_text('PRIVATE-KEY-SECRET-NEVER-LOGGED\n', encoding='ascii')
        writable_key.chmod(0o600)
        writable_dir.chmod(0o775)
        self.addCleanup(writable_dir.chmod, 0o700)
        cases = (
            ('absent', self.root / 'absent-signing.key', 'cannot be read'),
            ('symlink', symlink_key, 'symlink'),
            ('wrong mode', loose_key, 'expected 0600'),
            ('writable parent', writable_key, 'parent directory'),
        )
        for name, key_path, expected_detail in cases:
            with self.subTest(name):
                self.log_stream.truncate(0)
                self.log_stream.seek(0)
                self.runner.calls.clear()
                config.write_text(base + f'{release.PROOF_KEY_FILE_KEY}={key_path}\n'
                                         f'{release.PROOF_DIR_KEY}={proof_dir}\n')
                self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused proof_key_invalid')
                log = self.log_stream.getvalue()
                self.assertIn(expected_detail, log)
                self.assertNotIn('PRIVATE-KEY-SECRET', log)
                self.assertEqual(self.compose_stops(), [])
                self.assertEqual(self.worker_mutations(), [])
                self.assertFalse((self.state / 'run.json').exists() or (self.state / 'failed.json').exists())
                self.assertEqual(self.served(), OLD)
        # A key owned by another user is refused in prepare too.
        self.log_stream.truncate(0)
        self.log_stream.seek(0)
        config.write_text(base + f'{release.PROOF_KEY_FILE_KEY}={real_key}\n{release.PROOF_DIR_KEY}={proof_dir}\n')
        foreign_uid = os.geteuid() + 1
        with mock.patch.object(proof.os, 'lstat', side_effect=fake_owner_lstat({os.fspath(real_key)}, foreign_uid)):
            self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused proof_key_invalid')
        self.assertIn(f'owned by uid {foreign_uid}', self.log_stream.getvalue())
        self.assertEqual(self.compose_stops(), [])
        self.assertEqual(self.served(), OLD)

    def test_an_environment_refuses_pinning_its_own_signing_public_key(self):
        self.sign_proof()
        own_pub = self.root / 'release-proof.key.pub'
        own_pub.write_text('pub:the fake signer never reads this\n', encoding='ascii')
        own_pub.chmod(0o644)
        self.add_config(f'{release.PROOF_URL_KEY}=https://staging.example/_liwan/release-proof/\n'
                        f'{release.PROOF_PUBLIC_KEY_KEY}={own_pub}\n')
        with mock.patch.object(proof, 'https_get', side_effect=AssertionError('the gate ran')):
            self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused invalid_config')
        self.assertIn('own signing public key', self.log_stream.getvalue())
        self.assertEqual(self.pulls(), [])
        self.assertFalse((self.state / 'run.json').exists())

    def test_a_pinned_copy_of_the_own_key_is_refused_whatever_its_encoding(self):
        """The refusal is about the key, not the file: a copy in another encoding is still this environment's own key,
        and it fires with no `.pub` beside the private key (which is what a deleted or renamed one leaves behind)."""
        self.sign_proof()
        config = self.paths.config_root / 'staging.env'
        base = config.read_text()
        cases = (
            ('crlf line endings', 'pub:the fake signer never reads this\r\n'),
            ('an extra trailing newline', 'pub:the fake signer never reads this\n\n'),
            ('the public half alone', 'the fake signer never reads this'),
        )
        for name, body in cases:
            with self.subTest(name):
                self.log_stream.truncate(0)
                self.log_stream.seek(0)
                pinned = self.root / 'copied-own.pub'
                pinned.write_text(body, encoding='ascii')
                pinned.chmod(0o644)
                config.write_text(base + f'{release.PROOF_URL_KEY}=https://staging.example/_liwan/release-proof/\n'
                                         f'{release.PROOF_PUBLIC_KEY_KEY}={pinned}\n')
                with mock.patch.object(proof, 'https_get', side_effect=AssertionError('the gate ran')):
                    self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused invalid_config')
                log = self.log_stream.getvalue()
                self.assertIn('own signing public key', log)
                self.assertNotIn('the fake signer never reads this', log)
                self.assertEqual(self.pulls(), [])

    def test_a_signing_environment_may_pin_another_key(self):
        """The comparison must not over-refuse: another environment's key is exactly what the gate wants pinned."""
        self.sign_proof()
        self.require_proof()
        with mock.patch.object(proof, 'https_get', return_value=self.proof_body()):
            self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.served(), NEW)

    def test_a_signing_key_openssl_cannot_read_is_refused_rather_than_trusted(self):
        """Without the derived key no pin can be shown not to be this environment's own, so the run refuses."""
        self.sign_proof()
        pinned = self.public_key()
        self.add_config(f'{release.PROOF_URL_KEY}=https://staging.example/_liwan/release-proof/\n'
                        f'{release.PROOF_PUBLIC_KEY_KEY}={pinned}\n')
        with mock.patch.object(proof, 'public_key_der', return_value=None):
            self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused invalid_config')
        log = self.log_stream.getvalue()
        self.assertIn(release.PROOF_KEY_FILE_KEY, log)
        self.assertNotIn('the fake signer never reads this', log)
        self.assertEqual(self.pulls(), [])
        self.assertFalse((self.state / 'run.json').exists())

    def test_the_proof_digest_is_the_sha256_of_the_document_file(self):
        """The contract is sha256 of the raw bytes of `/release.json`, the same value `sha256sum` prints for that file."""
        self.sign_proof()
        raw = json.dumps(self.document).encode()
        self.document_raw = raw
        self.assertEqual(self.main(), release.EXIT_OK)
        payload = json.loads((self.proof_dir / f'{NEW}.json').read_text())['payload']
        self.assertEqual(payload['releaseDocumentDigest'], hashlib.sha256(raw).hexdigest())

    def test_a_document_with_crlf_endings_is_digested_as_stored_not_normalised(self):
        """Decoding with universal newlines would turn CRLF into LF and sign a document the registry never published."""
        self.sign_proof()
        raw = json.dumps(self.document, indent=2).replace('\n', '\r\n').encode()
        self.assertIn(b'\r\n', raw)
        self.document_raw = raw
        self.assertEqual(self.main(), release.EXIT_OK)
        digest = json.loads((self.proof_dir / f'{NEW}.json').read_text())['payload']['releaseDocumentDigest']
        self.assertEqual(digest, hashlib.sha256(raw).hexdigest())
        self.assertNotEqual(digest, hashlib.sha256(raw.replace(b'\r\n', b'\n')).hexdigest())

    # --- failures and rollback -------------------------------------------------------------------------------
    def test_tenant_writes_never_reach_candidate_before_opened(self):
        original = self.runner.answer
        writes = []

        def try_write(argv, stdin):
            result = original(argv, stdin)
            phase = self.phase_record().get('phase')
            if phase in ('starting', 'opening') and 'up' in argv:
                writes.append((phase, self.runner.tenant_request(write=True)))
            return result

        self.runner.answer = try_write
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertIn(('starting', 0), writes)
        self.assertIn(('opening', 503), writes)
        self.assertFalse(self.runner.odoo_calls or self.runner.overlap)
        opening = [event for event in self.runner.up_events if event[0] == 'opening']
        self.assertEqual([(requested, expanded) for _, requested, expanded, _ in opening], [(['proxy'], {'proxy'})])
        self.assertEqual(self.runner.tenant_request(write=True), 200)
        self.assertEqual(self.runner.odoo_calls, [NEW])

    def test_a_proxy_that_did_not_stop_prevents_candidate_start(self):
        self.proxy_refuses_stop = True
        self.assertNotEqual(self.main(), release.EXIT_OK)
        self.assertFalse(self.runner.up_events or self.renames())
        self.assertEqual(self.runner.reachable.get('proxy'), OLD)
        self.assertTrue(self.pool.marker.exists())
        self.assertFalse(self.permit.exists())

    def test_open_refuses_wrong_rendered_maintenance_binding(self):
        self.mount_binding = 'wrong'
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back maintenance_binding_invalid')
        self.assertFalse([event for event in self.runner.up_events if event[0] == 'opening'])

    def test_open_refuses_to_start_a_proxy_whose_tenant_gate_is_missing_or_late(self):
        def delay_gate(checkout):
            path = checkout / 'deploy/stack/Caddyfile'
            text = path.read_text()
            path.write_text(text.replace('\t\timport maintenance_gate\n', '', 1).replace(
                '\t\timport guarded_site\n', '\t\timport guarded_site\n\t\timport maintenance_gate\n', 1))

        self.candidate_stack = delay_gate
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back maintenance_gate_missing')
        self.assertFalse([event for event in self.runner.up_events if event[0] == 'opening'])
        self.assertEqual(self.served(), OLD)

    def test_open_rejects_an_unmarked_503_from_the_candidate_listener(self):
        self.maintenance_headers = False
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back maintenance_probe_failed')
        (probe, _) = self.commands('curl')
        self.assertIn('--head', probe)
        self.assertIn('app.example.test:80:127.0.0.1:18080', probe)
        self.assertLessEqual(self.runner.timeouts[self.runner.calls.index(probe)], 10)
        self.assertEqual(self.served(), OLD)

    def test_reboot_while_opening_keeps_live_candidate_fenced_until_verified(self):
        def interrupt_probe():
            raise KeyboardInterrupt

        self.runner.edge_probe = interrupt_probe
        with self.assertRaises(KeyboardInterrupt):
            self.main()
        self.assertEqual(self.phase_record()['phase'], 'opening')
        self.assertTrue(self.pool.marker.exists())
        self.assertEqual(self.runner.reachable.get('proxy'), NEW)
        self.assertEqual(self.runner.tenant_request(write=True), 503)
        self.reboot_worker()
        self.assertFalse(self.worker_running)
        self.runner.edge_probe = None
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertFalse(self.runner.odoo_calls or self.renames())
        self.assertEqual(self.runner.tenant_request(write=True), 200)

    def test_verified_resume_drains_worker_after_permit_revocation(self):
        set_phase = release.Releaser.set_phase

        def interrupt(releaser, run, phase):
            if phase == 'quiescing':
                raise KeyboardInterrupt
            set_phase(releaser, run, phase)

        with mock.patch.object(release.Releaser, 'set_phase', interrupt), self.assertRaises(KeyboardInterrupt):
            self.main()
        self.assertEqual(self.phase_record()['phase'], 'verified')
        self.assertFalse(self.permit.exists() or self.compose_stops())
        self.reboot_worker()
        self.assertFalse(self.worker_running)
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.worker_stops_with_permit, [False])
        self.assertFalse(self.renames())

    def test_reboot_after_rolled_back_retries_only_finalization(self):
        self.fail_health = True
        original = self.runner.answer

        def reboot_before_ingress(argv, stdin):
            if self.phase_record().get('phase') == 'rolled_back' and 'up' in argv and argv[-1] == 'proxy':
                raise KeyboardInterrupt
            return original(argv, stdin)

        self.runner.answer = reboot_before_ingress
        with self.assertRaises(KeyboardInterrupt):
            self.main()
        self.assertEqual(self.phase_record()['phase'], 'rolled_back')
        self.reboot_worker()
        self.assertFalse(self.worker_running)
        self.assertTrue(self.pool.marker.exists())
        swaps = self.renames()
        self.assertTrue(swaps)
        self.runner.answer = original
        self.runner.edge_probe = lambda: self.assertFalse(self.permit.exists() or self.worker_running)
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.renames(), swaps)
        self.assertEqual(release.read_json(self.permit)['state'], 'rolled_back')
        self.assertEqual(release.read_json(self.permit)['commit'], OLD)
        self.assertTrue(self.worker_running)

    def test_failed_rollback_ingress_halts_with_both_fences_closed(self):
        self.fail_health = self.fail_previous_ingress = True
        self.assertEqual(self.main(), release.EXIT_ROLLBACK_FAILED)
        self.assertEqual(self.result(), 'halted previous_ingress_not_ready')
        self.assertEqual(self.phase_record()['phase'], 'rolled_back')
        self.assertTrue(self.pool.marker.exists())
        self.reboot_worker()
        self.assertFalse(self.worker_running)
        self.assertNotIn('proxy', self.runner.reachable)

    def reboot_after_rollback_permit(self):
        self.fail_health = True
        with mock.patch.object(release.Releaser, 'record_end', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.main()
        self.assertEqual(self.phase_record()['phase'], 'rolled_back')
        self.assertEqual(release.read_json(self.permit)['commit'], OLD)
        self.assertEqual(release.read_json(self.permit)['state'], 'rolled_back')
        self.assertFalse(self.pool.marker.exists())
        self.runner.calls.clear()
        self.runner.up_events.clear()
        self.runner.reachable.clear()
        self.worker_running = False

    def test_rollback_reboot_with_permit_revalidates_ingress_before_starting_worker(self):
        self.reboot_after_rollback_permit()
        swaps = self.renames()
        events = []
        original = self.runner.answer

        def check_order(argv, stdin):
            if argv[:2] == ['systemctl', 'start']:
                self.assertEqual(events, ['ingress 200'])
                self.assertFalse(self.worker_running)
                self.assertTrue(self.permit.exists())
                events.append('worker start')
            code, output = original(argv, stdin)
            if argv[0] == 'curl':
                self.assertFalse(self.permit.exists() or self.worker_running)
                self.assertIn(' 200 ', output)
                events.append('ingress 200')
            return code, output

        self.runner.answer = check_order
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back health_check_failed')
        self.assertEqual(events, ['ingress 200', 'worker start'])
        self.assertEqual([requested for _, requested, _, _ in self.runner.up_events],
                         [['db'], ['control-api', 'vendor-console'], ['odoo', 'web', 'ai'], ['guard'], ['proxy']])
        self.assertIn('--no-deps', next(call for call in self.commands('up') if call[-1] == 'proxy'))
        self.assertEqual(self.renames(), swaps)
        self.assertTrue(self.worker_running)

    def test_rollback_reboot_with_permit_and_failed_ingress_keeps_both_fences(self):
        self.reboot_after_rollback_permit()
        swaps = self.renames()
        self.fail_previous_ingress = True
        self.runner.edge_probe = lambda: self.assertFalse(self.permit.exists() or self.worker_running)
        self.assertEqual(self.main(), release.EXIT_ROLLBACK_FAILED)
        self.assertEqual(self.result(), 'halted previous_ingress_not_ready')
        self.assertEqual(self.phase_record()['phase'], 'rolled_back')
        self.assertTrue(self.pool.marker.exists())
        self.assertNotIn('proxy', self.runner.reachable)
        self.assertFalse(self.permit.exists() or self.worker_running)
        self.assertNotIn(['systemctl', 'start', release.SHARED_WORKER_UNIT], self.runner.calls)
        self.assertEqual(self.renames(), swaps)

    def test_failed_opened_journal_sync_never_reopens_or_rolls_back_in_memory(self):
        write = release.write_json

        def fail_after_replace(path, value, **options):
            write(path, value, **options)
            if path == self.state / 'run.json' and value['phase'] == 'opened':
                raise OSError('directory fsync failed')

        with mock.patch.object(release, 'write_json', fail_after_replace):
            self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.phase_record()['phase'], 'opened')
        self.assertTrue(self.pool.marker.exists())
        self.assertFalse(self.renames() or self.permit.exists())
        self.assertEqual(self.runner.tenant_request(write=True), 503)
        self.reboot_worker()
        self.assertFalse(self.worker_running)
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertFalse(self.pool.marker.exists())

    def test_failed_commit_journal_sync_refences_without_discarding_live_writes(self):
        write = release.write_json

        def fail_after_replace(path, value, **options):
            write(path, value, **options)
            if path == self.state / 'run.json' and value['phase'] == 'committed':
                self.assertEqual(self.runner.tenant_request(write=True), 200)
                raise OSError('directory fsync failed')

        with mock.patch.object(release, 'write_json', fail_after_replace):
            self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.phase_record()['phase'], 'committed')
        self.assertTrue(self.pool.marker.exists())
        self.assertFalse(self.permit.exists() or self.renames())
        self.assertEqual(self.runner.odoo_calls, [NEW])
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertFalse(self.pool.marker.exists() or self.renames())

    def test_loaded_unit_must_have_the_host_permit_and_mount_requirement(self):
        for condition, mount, detail in ((False, self.permit.parent, 'ConditionPathExists'),
                                         (True, Path('/run'), 'RequiresMountsFor')):
            with self.subTest(detail=detail):
                self.loaded_worker_fence, self.worker_mount = condition, mount
                self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused worker_unit_unfenced')
                self.assertIn(detail, self.log_stream.getvalue())
                self.assertTrue(self.permit.exists() and self.worker_running)
                self.assertFalse(self.commands('docker') or self.commands('git') or self.worker_mutations())

    def test_worker_stop_timeout_refuses_release_and_restarts_old_worker(self):
        self.stop_times_out = True
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused worker_drain_timed_out')
        self.assertEqual(self.worker_stops_with_permit, [False])
        self.assertFalse(self.commands('capture') or self.compose_stops() or self.renames())
        self.assertFalse(self.phase_record() or self.pool.marker.exists())
        self.assertEqual(self.served(), OLD)
        self.assertEqual(release.read_json(self.permit)['commit'], OLD)
        self.assertTrue(self.worker_running)

    def test_the_worker_drain_waits_for_every_effect_gate_instance(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        listings = [call for call in self.runner.calls if call[:2] == ['systemctl', 'list-units']]
        self.assertTrue(listings)
        for call in listings:
            self.assertEqual(['liwan-effect@*.service', 'liwan-effect-network@*.service', 'liwan-tenant-backup-now@*.service'], call[-3:])

    def test_an_on_demand_backup_that_does_not_end_refuses_the_release_before_anything_stops(self):
        self.fake_clock()
        self.effect_units = ['liwan-tenant-backup-now@3-812.service']
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused worker_drain_timed_out')
        self.assertFalse(self.commands('capture') or self.compose_stops() or self.renames())
        self.assertTrue(self.worker_running)

    def test_uncertain_worker_drain_fails_before_backup_and_preserves_the_gate(self):
        gate = self.root / 'control-state/runtime-gate'
        gate.mkdir()
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused worker_drain_uncertain')
        self.assertFalse(self.commands('capture') or self.compose_stops() or self.renames())
        self.assertTrue(gate.is_dir() and self.worker_running)
        self.assertEqual(self.worker_stops_with_permit, [False])
        self.assertEqual(release.read_json(self.permit)['commit'], OLD)

    def test_failed_health_check_rolls_back(self):
        self.fail_health = True
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back health_check_failed')
        self.assertEqual(self.served(), OLD)
        self.assertEqual(os.readlink(self.paths.current), str(self.paths.releases / OLD))
        self.assertIn(f'LIWAN_IMAGE_TAG={OLD}', (self.state / 'release.env').read_text())
        self.assertEqual(self.alert_events(), ['deploy_failed'])
        self.assertTrue(self.renames())
        self.assertFalse((self.state / 'run.json').exists() or (self.state / 'halted.json').exists())
        self.assertFalse(self.pool.marker.exists())

    def test_failed_upgrade_of_the_second_tenant_rolls_back_code_and_data_of_both(self):
        self.two_tenants()
        self.fail_upgrade_of = 'tenant_two'
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back upgrade_failed')
        self.assertEqual(os.readlink(self.paths.current), str(self.paths.releases / OLD))
        self.assertEqual(self.served(), OLD)
        upgraded = [call[call.index('-d') + 1] for call in self.commands('-u')]
        self.assertEqual(upgraded, ['tenant_one', 'tenant_two'])  # the first tenant was upgraded before the failure
        swapped = {name for name in ('tenant_one', 'tenant_two', 'liwan_control')
                   if any(f'RENAME TO "{name}"' in sql for sql in self.sql)}
        self.assertEqual(swapped, {'tenant_one', 'tenant_two', 'liwan_control'})
        for name in ('tenant_one', 'tenant_two'):  # the first tenant's filestore was changed, then restored
            self.assertEqual((self.filestore(name) / 'f').read_text(), 'old')
            self.assertFalse(self.filestore(name).with_name(name + '.pre').exists())
        self.assertEqual(self.postgres.acls['tenant_one'],
                         {'': {('TEMPORARY', False)}, 'liwan_ai': {('CONNECT', False)},
                          'odoo': {('CREATE', False), ('TEMPORARY', False), ('CONNECT', False)}})
        migrated = [index for index, call in enumerate(self.runner.calls) if call[-1] == 'control-migrate']
        first_swap = next(index for index, sql in enumerate(self.runner.stdins) if self.renames_served_database(sql))
        # The canary step migrated the control plane once, ahead of the second tenant; the rollback never migrated the restored one.
        self.assertEqual(len(migrated), 1)
        self.assertLess(migrated[0], first_swap)
        self.assertEqual(self.alert_events(), ['deploy_failed'])
        self.assertFalse(self.pool.marker.exists())

    # --- the canary tenant ---------------------------------------------------------------------------------
    def canary_events(self):
        """What the run did from closing the held-back tenant to upgrading it, as short labels in call order."""
        labels = []
        for argv, stdin in zip(self.runner.calls, self.runner.stdins):
            stdin = stdin or ''
            label = None
            if '-u' in argv:
                label = f'upgrade {argv[argv.index("-d") + 1]}'
            elif argv[-1] == 'control-migrate':
                label = 'control'
            elif 'exec' in argv and 'node' in argv:
                label = 'sign-in'
            elif 'shell' in argv and release.CANARY_MARKER in stdin:
                label = 'probe'
            elif 'compose' in argv and 'up' in argv and argv[-1] == 'guard':
                label = 'candidate started'
            elif 'compose' in argv and 'stop' in argv and 'guard' in argv:
                label = 'services stopped'
            elif 'psql' in argv:
                for name in ('tenant_one', 'tenant_two'):
                    if stdin == databases.close_sql(name):
                        label = f'close {name}'
                    elif stdin == databases.reopen_sql(name):
                        label = f'reopen {name}'
            if label and (not labels or labels[-1] != label):
                labels.append(label)
        return labels[next((index for index, label in enumerate(labels) if label.startswith('close ')), 0):]

    def assert_rolled_back_with_the_other_tenant_untouched(self, reason='canary_probe_failed'):
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), f'rolled back {reason}')
        upgraded = [call[call.index('-d') + 1] for call in self.commands('-u')]
        self.assertEqual(upgraded, ['tenant_one'])  # the other tenant was never upgraded
        self.assertEqual((self.filestore('tenant_two') / 'f').read_text(), 'old')
        self.assertEqual(self.served(), OLD)
        self.assertEqual(os.readlink(self.paths.current), str(self.paths.releases / OLD))
        self.assertEqual(self.alert_events(), ['deploy_failed'])
        self.assertEqual(json.loads((self.state / 'failed.json').read_text())['reason'], reason)
        self.assertFalse((self.state / 'run.json').exists() or (self.state / 'halted.json').exists() or self.pool.marker.exists())
        for name in ('tenant_one', 'tenant_two', 'liwan_control'):  # every database is swapped back and open for connections
            swap = max(index for index, sql in enumerate(self.sql) if f'RENAME TO "{name}"' in sql)
            self.assertTrue(any(f'ALTER DATABASE "{name}" ALLOW_CONNECTIONS true' in sql for sql in self.sql[swap:]), name)
        self.assertFalse([name for name in self.postgres.databases if name.startswith('liwan_pre_')])

    def test_a_failed_canary_probe_rolls_back_before_any_other_tenant_is_upgraded(self):
        self.two_tenants()
        self.canary_probe = 'fails'
        self.assert_rolled_back_with_the_other_tenant_untouched()
        self.assertIn(databases.close_sql('tenant_two'), self.sql)
        self.assertEqual(self.canary_events()[:6], ['close tenant_two', 'upgrade tenant_one', 'control', 'candidate started',
                                                     'sign-in', 'probe'])
        self.assertIn('CANARY_PROBE_FAIL CRON no cron run within 90 seconds', self.log_stream.getvalue())

    def test_every_failed_part_of_the_canary_probe_rolls_back(self):
        for sign_in, canary_probe in (('fails', 'passes'), ('silent', 'passes'), ('passes', 'silent')):
            with self.subTest(sign_in=sign_in, canary_probe=canary_probe):
                self.setUp()
                self.two_tenants()
                self.sign_in, self.canary_probe = sign_in, canary_probe
                self.assert_rolled_back_with_the_other_tenant_untouched()
                self.assertEqual(len(self.sign_in_calls), 1)

    def test_a_canary_the_candidate_cannot_start_rolls_back_before_the_probe(self):
        self.two_tenants()
        self.fail_health = True  # the guard of the candidate, the first one started after the canary's upgrade
        self.assert_rolled_back_with_the_other_tenant_untouched('health_check_failed')
        self.assertEqual(self.sign_in_calls, [])

    def test_a_failure_while_upgrading_the_canary_never_reaches_another_tenant(self):
        self.two_tenants()
        self.fail_upgrade_of = 'tenant_one'
        self.assert_rolled_back_with_the_other_tenant_untouched('upgrade_failed')
        self.assertEqual(self.sign_in_calls, [])

    def test_a_passing_canary_is_probed_with_the_proxy_down_before_the_rest_are_upgraded(self):
        self.two_tenants()
        seen = {}

        def watch(argv, stdin):
            if 'exec' in argv and 'node' in argv:
                seen['sign_in'] = (self.pool.marker.exists(), 'proxy' in self.runner.reachable, self.phase_record().get('phase'))
            if '-u' in argv and argv[argv.index('-d') + 1] == 'tenant_two':
                seen['rest'] = (self.pool.marker.exists(), self.phase_record().get('phase'))

        self.on_command = watch
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.result(), f'committed {NEW}')
        self.assertEqual(self.canary_events()[:9], ['close tenant_two', 'upgrade tenant_one', 'control', 'candidate started',
                                                     'sign-in', 'probe', 'services stopped', 'reopen tenant_two',
                                                     'upgrade tenant_two'])
        self.assertEqual(seen['sign_in'], (True, False, 'upgrading'))  # fenced while the canary is probed
        self.assertEqual(seen['rest'], (True, 'upgrading'))  # the rest is upgraded inside the same phase
        self.assertEqual(self.served(), NEW)
        upgraded = [call[call.index('-d') + 1] for call in self.commands('-u')]
        self.assertEqual(upgraded, ['tenant_one', 'tenant_two'])
        for call in self.commands('-u'):  # the canary and the tenants behind it are upgraded the same way
            self.assert_upgrades_every_installed_module(call)
        self.assertEqual(len(self.control_migrations()), 1)  # the control plane is migrated once, with the canary

    def test_the_probe_goes_to_the_canary_tenant_only(self):
        self.two_tenants(canary='t2')
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual([call[call.index('-d') + 1] for call in self.commands('-u')], ['tenant_two', 'tenant_one'])
        self.assertEqual(self.sign_in_calls[0][-1], 't2')
        probe = next(call for call, stdin in zip(self.runner.calls, self.runner.stdins)
                     if 'shell' in call and release.CANARY_MARKER in (stdin or ''))
        self.assertEqual(probe[probe.index('-d') + 1], 'tenant_two')
        self.assertIn('CANARY_PROBE_OK', self.log_stream.getvalue())
        probe_index = next(index for index, (call, stdin) in enumerate(zip(self.runner.calls, self.runner.stdins))
                           if 'shell' in call and release.CANARY_MARKER in (stdin or ''))
        self.assertEqual(self.runner.timeouts[probe_index], release.CANARY_PROBE_TIMEOUT_SECONDS)

    def test_no_canary_with_two_tenants_is_refused_before_anything_stops(self):
        self.two_tenants(canary=None)
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused canary_required')
        self.assertIn(release.CANARY_KEY, self.log_stream.getvalue())
        self.assertEqual(self.compose_stops(), [])
        self.assertEqual(self.commands('-u') + self.commands('capture'), [])
        self.assertFalse([sql for sql in self.sql if 'DATABASE' in sql and 'pg_database' not in sql])  # nothing closed or copied
        self.assertEqual(self.served(), OLD)
        self.assertEqual(release.read_json(self.permit)['commit'], OLD)  # the worker is permitted and started again
        self.assertTrue(self.worker_running)
        self.assertFalse(self.pool.marker.exists())

    def test_an_unknown_canary_is_refused_before_anything_stops(self):
        for canary in ('t3', 'tenant_one'):  # the registry id, not the database name, names a tenant
            with self.subTest(canary=canary):
                self.setUp()
                self.two_tenants(canary=canary)
                self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused canary_unknown')
                self.assertEqual(self.compose_stops() + self.commands('-u') + self.commands('capture'), [])
                self.assertFalse([sql for sql in self.sql if 'DATABASE' in sql and 'pg_database' not in sql])
                self.assertEqual(self.served(), OLD)

    def test_a_suspended_canary_is_refused_before_anything_stops(self):
        self.two_tenants()
        self.suspended_tenants = {'t1'}
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused canary_disabled')
        self.assertEqual(self.compose_stops(), [])
        self.assertEqual(self.commands('-u') + self.commands('capture'), [])
        self.assertFalse([sql for sql in self.sql if 'DATABASE' in sql and 'pg_database' not in sql])  # nothing closed or copied
        self.assertEqual(self.served(), OLD)
        self.assertEqual(release.read_json(self.permit)['commit'], OLD)
        self.assertTrue(self.worker_running)
        self.assertFalse(self.pool.marker.exists())

    def test_a_suspended_tenant_that_is_not_the_canary_does_not_stop_the_release(self):
        self.two_tenants()
        self.suspended_tenants = {'t2'}
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.served(), NEW)

    def test_one_tenant_or_none_runs_as_before_with_no_canary_step(self):
        for names, canary in ((['tenant_one'], None), (['tenant_one'], 'stale-id'), ([], None)):
            with self.subTest(tenants=names, canary=canary):
                self.setUp()
                self.tenant_names = names
                if canary:
                    config = self.paths.config_root / 'staging.env'
                    config.write_text(config.read_text() + f'{release.CANARY_KEY}={canary}\n')
                self.assertEqual(self.main(), release.EXIT_OK)
                self.assertEqual(self.served(), NEW)
                self.assertEqual(self.sign_in_calls, [])
                self.assertEqual([call for call, stdin in zip(self.runner.calls, self.runner.stdins)
                                  if 'shell' in call and release.CANARY_MARKER in (stdin or '')], [])
                self.assertEqual([call[call.index('-d') + 1] for call in self.commands('-u')], names)
                self.assertFalse([statement for sql in self.sql if 'CREATE DATABASE' not in sql
                                  for statement in self.served_database_statements(sql) if 'ALLOW_CONNECTIONS false' in statement])

    def test_a_crash_during_the_canary_step_resumes_into_a_rollback(self):
        for crash in ('probe', 'rest'):
            with self.subTest(crash=crash):
                self.setUp()
                self.two_tenants()

                def die(argv, stdin):
                    probing = 'shell' in argv and release.CANARY_MARKER in (stdin or '')
                    upgrading_rest = '-u' in argv and argv[argv.index('-d') + 1] == 'tenant_two'
                    if probing if crash == 'probe' else upgrading_rest:
                        self.on_command = None
                        raise KeyboardInterrupt  # the process is killed here

                self.on_command = die
                with self.assertRaises(KeyboardInterrupt):
                    self.main()
                journal = self.phase_record()
                self.assertEqual(journal['phase'], 'upgrading')
                self.assertEqual(journal['canary'], 't1')
                self.runner.calls.clear()
                self.assertEqual(self.main(), release.EXIT_FAILED)
                self.assertEqual(self.result(), 'rolled back interrupted')
                self.assertEqual(self.commands('-u'), [])  # a resume never upgrades again, it swaps back
                self.assertEqual(self.served(), OLD)
                for name in ('tenant_one', 'tenant_two'):
                    self.assertEqual((self.filestore(name) / 'f').read_text(), 'old')
                self.assertFalse([name for name in self.postgres.databases if name.startswith('liwan_pre_')])

    # --- the gates of prepare ---------------------------------------------------------------------------------
    def assert_refused_in_prepare(self, reason):
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), f'refused {reason}')
        self.assertEqual(self.compose_stops(), [])
        self.assertEqual(self.commands('psql') + self.commands('capture') + self.commands('-u'), [])
        self.assertEqual(self.worker_mutations(), [])
        self.assertEqual(self.product_pulls(), [])
        self.assertFalse((self.state / 'halted.json').exists() or (self.state / 'run.json').exists() or self.pool.marker.exists())
        self.assertEqual(self.served(), OLD)

    def append_shared_env(self, text):
        shared = self.root / 'shared.env'
        shared.write_text(shared.read_text() + text)

    def test_a_malformed_secret_ring_is_refused_before_anything_stops(self):
        good = base64.urlsafe_b64encode(b'k' * 32).decode()
        for ring, key_id, expected in (('k1:ring-secret-never-logged', 'k1', 'URL-safe base64'),
                                       (f'k1:{good}', 'k2', 'must name an id in'),
                                       (f'k1:{good},k1:{good}', 'k1', 'unique ids')):
            with self.subTest(ring=ring):
                self.setUp()
                self.append_shared_env(f'LIWAN_SECRET_KEYS={ring}\nLIWAN_SECRET_KEY_ID={key_id}\n')
                self.assert_refused_in_prepare('secret_ring_invalid')
                self.assertIn(expected, self.log_stream.getvalue())
                self.assertNotIn('ring-secret-never-logged', self.log_stream.getvalue())
                self.assertNotIn(good, self.log_stream.getvalue())

    def test_a_well_formed_secret_ring_passes_the_gate(self):
        good = base64.urlsafe_b64encode(b'k' * 32).decode()
        self.append_shared_env(f'LIWAN_SECRET_KEYS=k1:{good},k2:{good}\nLIWAN_SECRET_KEY_ID=k2\n')
        self.assertEqual(self.main(), release.EXIT_OK)

    PLATFORM_KEY = 'platform-key-never-logged-0123456789'
    PLATFORM_PAIR = f'PLATFORM_SERVICE_ISSUER=issuer-never-logged\nPLATFORM_SERVICE_KEY={PLATFORM_KEY}\n'

    def test_a_platform_allowlist_the_control_api_refuses_is_refused_before_anything_stops(self):
        name = 'PLATFORM_API_ALLOWED_ADDRESSES'
        missing, malformed, open_range = 'lists no address', 'holds an entry that is not', 'holds a /0 range or an IPv6 range'
        for allowlist, problem in (('', missing), (f'{name}=\n', missing), (f'{name}= , ,\n', missing),
                                   (f'{name}=198.51.100.0/24,0.0.0.0/0\n', open_range), (f'{name}=::/00\n', open_range),
                                   (f'{name}=::ffff:0:0/96\n', open_range), (f'{name}=::/80\n', open_range),
                                   (f'{name}=host.example.test\n', malformed), (f'{name}=198.51.100.0/255.255.255.0\n', malformed),
                                   (f'{name}=198.51.100.7/33\n', malformed), (f'{name}=010.0.0.1\n', malformed),
                                   (f'{name}=198.51.100.7%a:b\n', malformed), (f'{name}=fe80::1%\n', malformed),
                                   (f'{name}=2001:db8::1/64/8\n', malformed), (f'{name}=198.51.100.7 203.0.113.9\n', malformed)):
            with self.subTest(allowlist=allowlist):
                self.setUp()
                self.control_env.write_text(self.PLATFORM_PAIR + allowlist)
                self.assert_refused_in_prepare('platform_allowlist_invalid')
                logged = self.log_stream.getvalue()
                self.assertIn(f'{self.control_env}: {name} {problem}', logged)
                entries = [entry.strip() for entry in allowlist.partition('=')[2].split(',') if entry.strip()]
                for value in ['issuer-never-logged', self.PLATFORM_KEY] + entries:
                    self.assertNotIn(value, logged)

    def test_a_platform_allowlist_the_control_api_starts_with_passes_the_gate(self):
        name = 'PLATFORM_API_ALLOWED_ADDRESSES'
        for text in (f'{name}=0.0.0.0/0\n',  # no issuer and key: the API is off
                     'PLATFORM_SERVICE_ISSUER=\nPLATFORM_SERVICE_KEY=\n',
                     self.PLATFORM_PAIR + f'{name}=198.51.100.0/24, fd00::/8, ::ffff:10.0.0.0/104, fe80::1%eth0\n',
                     self.PLATFORM_PAIR + 'NODE_ENV=staging\n',
                     self.PLATFORM_PAIR + 'NODE_ENV=\n'):  # present and empty replaces the image's `production`
            with self.subTest(text=text):
                self.setUp()
                self.control_env.write_text(text)
                self.assertEqual(self.main(), release.EXIT_OK)
                self.assertEqual(len(self.control_configs), 1)

    def test_an_environment_value_compose_leaves_unset_is_the_images_own(self):
        pair = {'PLATFORM_SERVICE_ISSUER': 'issuer', 'PLATFORM_SERVICE_KEY': self.PLATFORM_KEY}
        self.assertIsNotNone(release.platform_allowlist_problem({**pair, 'NODE_ENV': None, 'PLATFORM_API_ALLOWED_ADDRESSES': None}))
        self.assertIsNone(release.platform_allowlist_problem({**pair, 'PLATFORM_SERVICE_ISSUER': '  '}))

    def assert_control_config_left_nothing_behind(self):
        (argv, mode, env_text), = self.control_configs
        self.assertEqual(mode, 0o600)  # created before compose writes the secrets into it
        self.assertIn(f'LIWAN_IMAGE_TAG={NEW}', env_text)
        for option in ('--output', '--env-file'):
            path = Path(argv[len(argv) - 1 - argv[::-1].index(option) + 1])
            self.assertFalse(path.exists(), path)
        pulled = [call[-1] for call in self.runner.calls[:self.runner.calls.index(argv)] if call[:2] == ['docker', 'pull']]
        self.assertEqual([image for image in pulled if '/liwan-release:' not in image], [])  # only the release document came first
        self.assertNotIn(self.PLATFORM_KEY, self.log_stream.getvalue())
        self.assertNotIn('issuer-never-logged', self.log_stream.getvalue())

    def test_the_resolved_control_config_is_read_before_any_pull_and_removed(self):
        self.control_env.write_text(self.PLATFORM_PAIR)
        self.assert_refused_in_prepare('platform_allowlist_invalid')
        self.assert_control_config_left_nothing_behind()
        self.setUp()
        self.control_env.write_text(self.PLATFORM_PAIR + 'PLATFORM_API_ALLOWED_ADDRESSES=198.51.100.7\n')
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assert_control_config_left_nothing_behind()
        self.assertTrue(self.product_pulls())  # and they came after it

    def test_a_control_config_compose_cannot_resolve_is_refused_and_removed(self):
        self.control_env.write_text(self.PLATFORM_PAIR)
        self.fail_control_config = True
        self.assert_refused_in_prepare('invalid_shared_env')
        self.assertIn('could not be resolved', self.log_stream.getvalue())
        self.assert_control_config_left_nothing_behind()

    def test_a_previous_release_that_cannot_render_its_compose_files_is_refused_before_anything_stops(self):
        self.fail_previous_render = True
        self.assert_refused_in_prepare('previous_env_unrenderable')
        self.assertIn(OLD, self.log_stream.getvalue())
        self.assertEqual(self.candidate_renders, [])  # refused before the candidate's own render and the pulls
        self.assertFalse((self.state / 'previous.env').exists())

    def test_the_previous_release_renders_with_the_env_a_rollback_restores(self):
        recorded = release.release_env_text(OLD, 'e' * 40) + 'LIWAN_EXTRA_RELEASE_SETTING=1\n'
        release.write_atomic(self.state / 'release.env', recorded)
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual({argv[argv.index('-p') + 1] for argv, _ in self.previous_renders}, {'liwan', release.CONTROL_PROJECT})
        for argv, env_text in self.previous_renders:
            self.assertEqual(env_text, recorded)  # the recorded env, not one rebuilt from the commit
            self.assertIn(OLD, ' '.join(argv))
            self.assertEqual(argv[-1], '--quiet')
        self.assertFalse((self.state / 'previous.env').exists())

    def test_rollback_that_fails_halts_and_keeps_maintenance(self):
        self.interrupted('starting')
        original = self.runner.answer
        self.runner.answer = lambda argv, stdin: (1, 'unhealthy') if 'up' in argv else original(argv, stdin)
        self.assertEqual(self.main(), release.EXIT_ROLLBACK_FAILED)
        self.assertEqual(self.result(), 'halted rollback_command_failed')
        self.assertTrue(self.pool.marker.exists())
        self.assertEqual(self.alert_events(), ['deploy_rollback_failed'])
        self.assertEqual(self.main(), release.EXIT_HALTED)
        self.assertEqual(self.result(), 'halted rollback_command_failed')

    def test_rollback_command_clears_the_halt_and_finishes_the_rollback(self):
        self.test_rollback_that_fails_halts_and_keeps_maintenance()
        self.runner.answer = FakeRunner.answer.__get__(self.runner)
        self.assertEqual(self.main('rollback', '--environment', 'staging'), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back interrupted')
        self.assertFalse((self.state / 'halted.json').exists() or self.pool.marker.exists())
        self.assertEqual(self.served(), OLD)

    def test_rollback_command_without_an_unfinished_run_only_clears_the_halt(self):
        release.write_json(self.state / 'halted.json', {'reason': 'x'})
        self.assertEqual(self.main('rollback', '--environment', 'staging'), release.EXIT_OK)
        self.assertFalse((self.state / 'halted.json').exists())
        self.assertEqual(self.runner.calls, [])

    def test_rollback_command_refuses_a_committed_run(self):
        self.interrupted('cleanup')
        self.assertEqual(self.main('rollback', '--environment', 'staging'), release.EXIT_REFUSED)
        self.assertEqual(self.runner.calls, [])

    def test_rollback_command_cancels_a_run_that_never_recorded_its_inventory(self):
        for phase in ('verified', 'quiescing', 'captured'):
            for with_inventory in (False, True):
                with self.subTest(phase=phase, inventory=with_inventory):
                    self.serve(OLD)
                    self.interrupted(phase)
                    run = json.loads((self.state / 'run.json').read_text())
                    if not with_inventory:
                        del run['tenants']
                        release.write_json(self.state / 'run.json', run)
                    release.write_json(self.state / 'failed.json', {'commit': NEW, 'reason': 'x', 'at': 'now'})
                    self.runner.calls.clear()
                    self.assertEqual(self.main('rollback', '--environment', 'staging'), release.EXIT_OK)
                    self.assertTrue(self.result().startswith(f'cancelled {NEW}'))
                    self.assertFalse(self.compose_stops() or self.commands('-u') or self.renames())
                    self.assertFalse([call for call in self.runner.calls if call[:2] == ['systemctl', 'stop']])
                    self.assertFalse(self.pool.marker.exists())
                    self.assertFalse((self.state / 'run.json').exists() or (self.state / 'failed.json').exists())
                    self.assertEqual(self.served(), OLD)
                    self.assertEqual(self.main(), release.EXIT_OK)
                    self.assertEqual(self.served(), NEW)

    def test_rollback_command_cancels_a_run_interrupted_inside_prepare_or_before_the_inventory(self):
        for fail_at in ('prepare', 'inventory'):
            with self.subTest(fail_at=fail_at):
                self.serve(OLD)
                real = release.Releaser.tenants
                calls = []

                def tenants(releaser, checkout):  # prepare reads it for the disk check; the second read is quiesce's
                    calls.append(checkout)
                    if fail_at == 'inventory' and len(calls) > 1:
                        raise KeyboardInterrupt
                    return real(releaser, checkout)

                patches = [mock.patch.object(release.Releaser, 'tenants', tenants)]
                if fail_at == 'prepare':
                    patches = [mock.patch.object(release.Releaser, 'prepare', side_effect=KeyboardInterrupt)]
                with patches[0], self.assertRaises(KeyboardInterrupt):
                    self.main()
                run = json.loads((self.state / 'run.json').read_text())
                self.assertNotIn('tenants', run)
                self.runner.calls.clear()
                self.assertEqual(self.main('rollback', '--environment', 'staging'), release.EXIT_OK)
                self.assertFalse(self.compose_stops() or self.renames() or self.pool.marker.exists())
                self.assertFalse((self.state / 'run.json').exists())
                self.assertEqual(self.main(), release.EXIT_OK)
                self.assertEqual(self.served(), NEW)

    def test_status_reports_and_exits_3_when_halted(self):
        release.write_json(self.state / 'halted.json', {'reason': 'x'})
        with mock.patch('sys.stdout', new=io.StringIO()) as out:
            self.assertEqual(self.main('status', '--environment', 'staging'), release.EXIT_HALTED)
        self.assertEqual(json.loads(out.getvalue())['pools']['default']['served']['commit'], OLD)

    def test_worker_not_ready_after_commit_is_incomplete_and_the_next_run_resumes(self):
        self.worker_ready = False
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), f'incomplete {NEW} worker_not_ready')
        self.assertEqual(self.served(), NEW)
        self.assertEqual(self.renames(), [])
        self.assertEqual(self.phase_record()['phase'], 'committed')
        self.assertEqual(release.read_json(self.permit)['state'], 'committed')
        permit_inode = self.permit.stat().st_ino
        self.reboot_worker()
        self.assertTrue(self.worker_running)
        self.worker_ready = True
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.permit.stat().st_ino, permit_inode)
        self.assertFalse((self.state / 'run.json').exists())

    def test_failed_backup_restarts_the_worker_and_changes_nothing_else(self):
        original = self.runner.answer

        def fail_the_tenant_capture(argv, stdin):
            # Only the exact package command fails: a typo in the module or the subcommand would run instead.
            if argv[:5] == ['python3', '-B', '-m', 'deploy.backup', 'capture'] and '--tenant' in argv:
                return 1, 'store down'
            return original(argv, stdin)

        self.runner.answer = fail_the_tenant_capture
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back backup_failed')
        capture = self.commands('capture')[0]
        self.assertEqual(capture[:5], ['python3', '-B', '-m', 'deploy.backup', 'capture'])
        self.assertEqual(self.runner.envs[self.runner.calls.index(capture)]['PYTHONPATH'], str(release.ROOT))
        self.assertTrue([call for call in self.runner.calls if call[:2] == ['systemctl', 'start']])
        self.assertFalse(self.compose_stops())

    def test_a_skipped_tenant_capture_cannot_open_the_maintenance_window(self):
        original = self.runner.answer

        def retired_after_registry_read(argv, stdin):
            if 'capture' in argv and '--tenant' in argv:
                return 0, json.dumps({'status': 'skipped', 'reason': 'retired', 'source': 't1'})
            return original(argv, stdin)

        self.runner.answer = retired_after_registry_read
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back backup_failed')
        self.assertEqual(self.served(), OLD)
        self.assertFalse(self.compose_stops())

    def test_a_tenant_on_object_storage_rolls_back_under_its_own_reason(self):
        original = self.runner.answer
        self.runner.answer = lambda argv, stdin: (
            (release.cli.EXIT_OBJECT_STORAGE, '') if 'capture' in argv and '--tenant' in argv else original(argv, stdin))
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back object_storage_unsupported')

    def test_the_control_migration_is_rehearsed_on_the_captured_backup_before_maintenance(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        (restore,) = [call for call in self.runner.calls if any('restore_control_plane.py' in word for word in call)]
        self.assertEqual(restore[2], str(release.ROOT / 'deploy/control-plane/restore_control_plane.py'))
        self.assertEqual(json.loads(restore[restore.index('--artifact-ref') + 1]), {
            'source': 'control-plane', 'scope': 'liwan_control', 'kind': 'hourly',
            'captured_at': '2026-11-29T123456Z', 'manifest_sha256': 'a' * 64,
        })
        target = restore[restore.index('--target-db') + 1]
        self.assertRegex(target, r'^liwan_control_rehearsal_[a-f0-9]{32}$')
        self.assertLessEqual(len(target), 63)
        self.assertEqual(restore[restore.index('--pg-host') + 1], '127.0.0.1')
        self.assertEqual(restore[restore.index('--pg-port') + 1], '15432')
        self.assertEqual(restore[restore.index('--owner-role') + 1], 'liwan_control_owner')  # the copy is the owner's, as a served database is
        self.assertEqual(self.runner.envs[self.runner.calls.index(restore)]['PYTHONPATH'], str(release.ROOT))
        rehearsal = next(call for call in self.runner.calls if release.REHEARSAL_MIGRATE_SCRIPT in call)
        self.assertEqual(rehearsal[-5:], ['control-migrate', '-c', release.REHEARSAL_MIGRATE_SCRIPT, 'sh', target])
        self.assertNotIn('CONTROL_MIGRATION_DATABASE_URL', self.runner.envs[self.runner.calls.index(rehearsal)])
        candidate = str(self.state / f'runs/{NEW}/rehearsal.env')
        self.assertIn(candidate, rehearsal)  # the candidate's image tag, not the served release.env
        self.assertNotIn(str(self.state / 'release.env'), rehearsal)
        first_stop = next(index for index, call in enumerate(self.runner.calls) if 'compose' in call and 'stop' in call)
        self.assertLess(self.runner.calls.index(restore), first_stop)
        self.assertLess(self.runner.calls.index(rehearsal), first_stop)
        drops = [sql for sql in self.sql if 'DROP DATABASE "liwan_control_rehearsal_drop_' in sql]
        self.assertEqual(len(drops), 1)  # only a database known to have been created by this successful restore
        parked = re.search(r'DROP DATABASE "([a-z0-9_]+)"', drops[0]).group(1)
        self.assertLessEqual(len(parked), 63)
        self.assertIn(f'ALTER DATABASE "{target}" RENAME TO "{parked}"', drops[0])
        self.assertNotIn(target, self.postgres.databases)
        self.assertEqual(self.served(), NEW)
        self.assertFalse(self.pool.marker.exists())  # the rehearsal ran before maintenance, not inside it

    def test_the_control_roles_are_converged_before_the_rehearsal_and_again_before_the_production_migration(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(len(self.role_calls), 2)
        capture_call, upgrade_call = self.role_calls
        (restore,) = [call for call in self.runner.calls if any('restore_control_plane.py' in word for word in call)]
        (migration,) = self.control_migrations()
        calls = self.runner.calls
        self.assertLess(calls.index(capture_call[0]), calls.index(restore))
        self.assertLess(calls.index(upgrade_call[0]), calls.index(migration))
        self.assertIn(upgrade_call[2], ('upgrading', 'starting'))  # the second one runs inside the window, the first before it
        self.assertNotIn(capture_call[2], release.MAINTENANCE_PHASES)
        checkout = self.paths.releases / NEW
        for argv, environment, _ in self.role_calls:
            self.assertEqual(argv[:4], [str(checkout / release.ENSURE_ROLES_SCRIPT), '--database', 'liwan_control', '--'])
            self.assertEqual(argv[-6:], ['exec', '-T', 'control-db', 'psql', '-U', 'liwan_control'])  # the bootstrap superuser, inside the database container
            self.assertEqual(environment['LIWAN_CONTROL_OWNER_PASSWORD_FILE'], f'{self.control_private}/control-db-owner-password')
            self.assertEqual(environment['LIWAN_CONTROL_APP_PASSWORD_FILE'], f'{self.control_private}/control-db-app-password')
            self.assertNotIn(SECRET, ' '.join(argv))
            up = [call for call in calls[:calls.index(argv)] if 'up' in call and call[-1] == 'control-db']
            self.assertTrue(up)  # the database is up before psql is reached: a first deploy has none yet

    def test_a_failed_role_convergence_stops_the_release_before_maintenance(self):
        self.fail_control_roles = True
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back control_roles_failed')
        self.assertEqual(self.served(), OLD)
        self.assertFalse(self.compose_stops() or self.pool.marker.exists())
        self.assertEqual(self.control_migrations(), [])
        self.assertFalse([call for call in self.runner.calls if any('restore_control_plane.py' in word for word in call)])

    def test_the_control_schema_version_is_logged_before_and_after_both_migrations(self):
        original = self.runner.answer

        def report_the_versions(argv, stdin):
            if release.REHEARSAL_MIGRATE_SCRIPT in argv:
                return 0, '[control-plane] schema_migrations 82 -> 83\n'
            if argv[-1] == 'control-migrate':
                return 0, '[control-plane] schema_migrations 83 -> 84\n'
            return original(argv, stdin)

        self.runner.answer = report_the_versions
        self.assertEqual(self.main(), release.EXIT_OK)
        log = self.log_stream.getvalue()
        self.assertIn('schema_migrations 82 -> 83', log)  # the rehearsal on the restored copy
        self.assertIn('schema_migrations 83 -> 84', log)  # the served database, inside maintenance

    def test_a_failed_control_migration_rehearsal_stops_the_release_before_maintenance(self):
        original = self.runner.answer

        def fail_the_rehearsal(argv, stdin):
            # Only the rehearsal's own command fails: the production migration spells the service without the shell override.
            if release.REHEARSAL_MIGRATE_SCRIPT in argv:
                return 1, 'refusing to migrate schema version 85: it is newer than this build'
            return original(argv, stdin)

        self.runner.answer = fail_the_rehearsal
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back control_migration_rehearsal_failed')
        self.assertEqual(self.served(), OLD)
        self.assertFalse(self.compose_stops() or self.pool.marker.exists())
        self.assertEqual(self.control_migrations(), [])  # production was never migrated
        self.assertTrue(any('DROP DATABASE "liwan_control_rehearsal_drop_' in sql for sql in self.sql))

    def failed_restore_leaves_no_rehearsal_database(self, exit_code):
        """The restore tool exits non-zero after its CREATE DATABASE; the copy of the billing database must not stay."""
        original = self.runner.answer
        target = None

        def fail_after_create(argv, stdin):
            nonlocal target
            if any(word.endswith('restore_control_plane.py') for word in argv):
                _code, output = original(argv, stdin)  # the database now exists, as it does once the tool has created it
                target = argv[argv.index('--target-db') + 1]
                return exit_code, output if exit_code == 3 else 'pg_restore failed'
            return original(argv, stdin)

        self.runner.answer = fail_after_create
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back control_migration_rehearsal_failed')
        self.assertRegex(target, r'^liwan_control_rehearsal_[a-f0-9]{32}$')
        self.assertFalse([name for name in self.postgres.databases if name.startswith(release.CONTROL_REHEARSAL_DB)])
        self.assertTrue(any(f'ALTER DATABASE "{target}" RENAME TO' in sql for sql in self.sql))
        self.assertFalse(any(release.REHEARSAL_MIGRATE_SCRIPT in call for call in self.runner.calls))
        self.assertEqual(self.served(), OLD)

    def test_a_restore_that_fails_after_creating_the_database_drops_it(self):
        self.failed_restore_leaves_no_rehearsal_database(2)

    def test_a_restore_whose_checks_fail_drops_the_database_it_created(self):
        self.failed_restore_leaves_no_rehearsal_database(3)

    def test_an_existing_rehearsal_database_is_not_replaced_or_dropped(self):
        self.postgres.databases.add(release.CONTROL_REHEARSAL_DB)
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back control_rehearsal_target_occupied')
        self.assertIn(release.CONTROL_REHEARSAL_DB, self.postgres.databases)
        self.assertFalse(any('DROP DATABASE "liwan_control_rehearsal_drop_' in sql for sql in self.sql))

    def test_replaced_rehearsal_target_is_not_dropped_and_release_refuses_to_continue(self):
        original = self.runner.answer

        def replace_target(argv, stdin):
            if release.REHEARSAL_MIGRATE_SCRIPT in argv:
                self.postgres.oids.pop(argv[-1])
            return original(argv, stdin)

        self.runner.answer = replace_target
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back control_rehearsal_cleanup_failed')
        rehearsal = next(call for call in self.runner.calls if release.REHEARSAL_MIGRATE_SCRIPT in call)
        self.assertIn(rehearsal[-1], self.postgres.databases)
        self.assertEqual(self.control_migrations(), [])
        self.assertFalse(any('_rehearsal_drop_' in name for name in self.postgres.databases))

    def test_rehearsal_refuses_collision_with_its_generated_target(self):
        original = self.runner.answer
        collision = None

        def occupy_selected_name(argv, stdin):
            nonlocal collision
            found = re.fullmatch(r"SELECT oid FROM pg_database WHERE datname = '(liwan_control_rehearsal_[a-f0-9]{32})';",
                                 stdin.strip())
            if found:
                collision = found.group(1)
                self.postgres.databases.add(collision)
            return original(argv, stdin)

        self.runner.answer = occupy_selected_name
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back control_rehearsal_target_occupied')
        self.assertIn(collision, self.postgres.databases)
        self.assertFalse(any('restore_control_plane.py' in word for call in self.runner.calls for word in call))

    def test_database_replaced_as_restore_returns_is_never_migrated_or_dropped(self):
        original = self.runner.answer
        target, replacement = None, None

        def replace_on_exit(argv, stdin):
            nonlocal target, replacement
            result = original(argv, stdin)
            if any(word.endswith('restore_control_plane.py') for word in argv):
                target = argv[argv.index('--target-db') + 1]
                self.postgres.oids.pop(target)
                replacement = self.postgres.oid(target)
            return result

        self.runner.answer = replace_on_exit
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertIn(target, self.postgres.databases)
        self.assertEqual(self.postgres.oids[target], replacement)
        self.assertFalse(any(release.REHEARSAL_MIGRATE_SCRIPT in call for call in self.runner.calls))

    def test_database_replaced_as_cleanup_starts_is_never_dropped(self):
        original = self.runner.answer
        target, replacement = None, None

        def replace_before_mutation(argv, stdin):
            nonlocal target, replacement
            if any(word.endswith('restore_control_plane.py') for word in argv):
                target = argv[argv.index('--target-db') + 1]
            if 'RENAME TO' in stdin and f'DATABASE "{target}"' in stdin:
                self.postgres.oids.pop(target)
                replacement = self.postgres.oid(target)
            return original(argv, stdin)

        self.runner.answer = replace_before_mutation
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertIn(target, self.postgres.databases)
        self.assertEqual(self.postgres.oids[target], replacement)

    def test_an_interrupted_capture_never_reuses_a_pin_while_ingress_kept_serving(self):
        self.interrupted('captured')
        journal = self.phase_record()
        journal['controlBackup'] = {'source': 'control-plane', 'scope': 'liwan_control', 'kind': 'hourly',
                                    'captured_at': '2026-11-29T123456Z', 'manifest_sha256': 'a' * 64}
        release.write_json(self.state / 'run.json', journal)
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back control_capture_interrupted')
        self.assertFalse(self.commands('capture'))
        self.assertEqual(self.control_migrations(), [])

    def test_insufficient_disk_is_refused_before_anything_stops(self):
        self.two_tenants()
        need = 5000 + 7000 + 1000 + 6 + release.BACKUP_COPIES * (7000 + 3)  # snapshots, filestores, one capture
        self.free = int(need * release.DISK_MARGIN) - 1
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused insufficient_disk')
        self.assertFalse(self.compose_stops() or self.commands('capture') or self.worker_mutations())
        self.assertEqual(self.served(), OLD)
        self.free = int(need * release.DISK_MARGIN)
        self.assertEqual(self.main(), release.EXIT_OK)

    def test_filestore_size_counts_toward_the_disk_need(self):
        (self.filestore('tenant_one') / 'big').write_bytes(b'x' * 4000)
        need = 5000 + 1000 + 4003 + release.BACKUP_COPIES * (5000 + 4003)
        self.free = int(need * release.DISK_MARGIN) - 1
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.free = int(need * release.DISK_MARGIN) + 10
        self.assertEqual(self.main(), release.EXIT_OK)

    # --- crash and rerun -------------------------------------------------------------------------------------
    def recorded_grants(self, name):
        return [[grantee, privilege, grantable == 't']
                for grantee, privilege, grantable in (row.split('|') for row in self.postgres.acl_rows(name))]

    def interrupted(self, phase):
        names = [name for name in self.tenant_names]
        run = {'commit': NEW, 'ref': 'refs/tags/release/19.0.1.0.7', 'version': [1, 0, 7], 'document': document(NEW), 'imageSet': pools.CUSTOMER_SET,
               'previous': {'commit': OLD, 'odooCommit': 'e' * 40, 'version': [1, 0, 6]},
               'previousReleaseEnv': release.release_env_text(OLD, 'e' * 40), 'phase': phase,
               'tenants': [{'tenantId': 't1', 'database': name, 'filestore': str(self.filestore(name).resolve())} for name in names],
               'bound': names, 'snapshots': {}, 'access': {}, 'foundingAdmissionVersion': 1}
        write_smoke(self.paths.releases / NEW)
        if phase != 'verified':
            self.permit.unlink(missing_ok=True)
            self.reboot_worker()
        if phase in ('snapshotted', 'upgrading', 'starting', 'rolling_back', 'opening', 'opened', 'committed', 'cleanup'):
            for name in names + ['liwan_control']:
                snap = databases.snapshot_name(name)
                self.postgres.databases.add(snap)
                run['snapshots'][name] = {'oid': self.postgres.oid(snap)}
                run['access'][name] = {'owner': 'odoo', 'grants': self.recorded_grants(name)}
                if name in names:
                    live = self.filestore(name)
                    copy = live.with_name(name + '.pre')
                    shutil.copytree(live, copy, dirs_exist_ok=True)
                    run['snapshots'][name]['filestoreInode'] = copy.stat().st_ino
        if phase in ('snapshotted', 'upgrading', 'starting', 'rolling_back', 'opening'):
            self.runner.reachable.pop('proxy', None)
        if phase in ('upgrading', 'starting', 'rolling_back', 'opening', 'opened', 'committed', 'cleanup'):
            release.write_atomic(self.state / 'release.env', release.release_env_text(NEW, 'd' * 40))
        if phase == 'opened':
            self.pool.maintenance.mkdir(exist_ok=True)
            self.pool.marker.touch()
        if phase in ('committed', 'cleanup'):
            self.runner.reachable['proxy'] = NEW
            release.write_json(self.state / 'served.json',  # what `prepare_commit` recorded when the candidate opened
                               {'commit': NEW, 'ref': run['ref'], 'version': run['version'], 'odooCommit': 'd' * 40, 'at': release.now()})
        if phase == 'cleanup':
            release.write_json(self.permit, {'commit': NEW, 'state': 'committed', 'at': release.now()}, mode=0o644)
        release.write_json(self.state / 'run.json', run)

    def test_rerun_after_a_crash_before_the_upgrade_resumes_forward(self):
        for phase in ('verified', 'quiescing', 'captured', 'stopping', 'snapshotted'):
            with self.subTest(phase=phase):
                self.serve(OLD)
                self.interrupted(phase)
                self.assertEqual(self.main(), release.EXIT_OK)
                self.assertEqual(self.served(), NEW)
                self.assertFalse((self.state / 'halted.json').exists())

    def test_rerun_after_a_crash_at_opening_or_after_commit_resumes_forward(self):
        for phase in ('opening', 'opened', 'committed', 'cleanup'):
            with self.subTest(phase=phase):
                self.serve(NEW if phase in ('committed', 'cleanup') else OLD)
                self.interrupted(phase)
                self.assertEqual(self.main(), release.EXIT_OK)
                self.assertEqual(self.served(), NEW)
                self.assertFalse((self.state / 'run.json').exists())

    def opened_without_listener(self):
        self.interrupted('opened')
        self.pool.marker.unlink()
        self.runner.reachable.update(dict.fromkeys(self.runner.reachable, NEW))
        self.runner.reachable.pop('proxy', None)

    def test_resumed_opened_with_no_marker_restarts_only_proxy_and_verifies_ingress(self):
        self.opened_without_listener()
        statuses = []
        self.runner.edge_probe = lambda: statuses.append(self.runner.tenant_request())
        original = self.runner.answer

        def check_start(argv, stdin):
            if argv[:2] == ['systemctl', 'start']:
                self.assertEqual(statuses, [0, 200])
            return original(argv, stdin)

        self.runner.answer = check_start
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(statuses, [0, 200])
        self.assertEqual([event[:3] for event in self.runner.up_events], [('opened', ['proxy'], {'proxy'})])
        self.assertEqual(self.served(), NEW)
        self.assertTrue(self.worker_running)
        self.assertFalse(self.renames())

    def test_resumed_opened_with_unready_ingress_keeps_both_fences(self):
        self.opened_without_listener()
        self.runner.reachable.pop('guard')  # a started proxy still cannot reach the application
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), f'incomplete {NEW} candidate_ingress_not_ready')
        self.assertEqual(self.phase_record()['phase'], 'opened')
        self.assertEqual(self.served(), OLD)
        self.assertTrue(self.pool.marker.exists())
        self.assertFalse(self.permit.exists() or self.worker_running or self.renames())
        self.assertNotIn(['systemctl', 'start', release.SHARED_WORKER_UNIT], self.runner.calls)

    def test_resumed_cleanup_restores_revoked_permit_only_after_ingress_recovers(self):
        self.serve(NEW)
        self.interrupted('cleanup')
        self.reboot_worker()
        self.runner.reachable.pop('guard')
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), f'incomplete {NEW} candidate_ingress_not_ready')
        self.assertEqual(self.phase_record()['phase'], 'cleanup')
        self.assertTrue(self.pool.marker.exists())
        self.assertFalse(self.permit.exists() or self.worker_running)
        self.assertNotIn(['systemctl', 'start', release.SHARED_WORKER_UNIT], self.runner.calls)
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertFalse(self.pool.marker.exists() or self.renames())
        self.assertEqual(self.runner.tenant_request(), 200)
        self.assertTrue(self.worker_running)

    def assert_unsupported_journal_halts(self, phase, *argv):
        self.interrupted(phase)
        run = self.phase_record()
        run['snapshots']['tenant_one'] = True
        release.write_json(self.state / 'run.json', run)
        self.assertEqual(self.main(*argv), release.EXIT_HALTED)
        self.assertEqual(self.result(), 'halted run_journal_unsupported')
        self.assertEqual(release.read_json(self.state / 'halted.json')['reason'], 'run_journal_unsupported')
        self.assertEqual(self.alert_events(), ['deploy_failed'])
        self.assertEqual(self.phase_record(), run)
        self.assertFalse(self.commands('psql') or self.commands('up') or self.compose_stops())

    def test_a_refused_argument_is_answered_before_the_journal_is_read(self):
        self.interrupted('upgrading')
        run = self.phase_record()
        run['snapshots']['tenant_one'] = True
        release.write_json(self.state / 'run.json', run)
        self.assertEqual(self.main('run', '--environment', 'staging', '--tag', 'release/19.0.1.0.7'), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused tag_not_allowed')
        self.assertFalse((self.state / 'halted.json').exists() or self.alerts or self.runner.calls)
        self.assertEqual(self.phase_record(), run)

    def test_resume_halts_before_using_legacy_snapshot_records(self):
        self.assert_unsupported_journal_halts('upgrading')

    def test_rollback_halts_before_using_legacy_snapshot_records(self):
        self.assert_unsupported_journal_halts('snapshotted', 'rollback', '--environment', 'staging')

    def test_rerun_after_a_crash_during_upgrade_start_or_rollback_rolls_back(self):
        for phase in ('upgrading', 'starting', 'rolling_back'):
            with self.subTest(phase=phase):
                self.serve(OLD)
                self.alerts.clear()
                self.interrupted(phase)
                self.assertEqual(self.main(), release.EXIT_FAILED)
                self.assertEqual(self.result(), 'rolled back interrupted')
                self.assertEqual(self.served(), OLD)
                self.assertEqual(self.alert_events(), ['deploy_failed'])
                self.assertFalse(self.commands('-u'))

    def test_kill_before_create_never_swaps_a_stale_snapshot(self):
        self.stop_at_create = True
        with self.assertRaises(KeyboardInterrupt):
            self.main()
        run = json.loads((self.state / 'run.json').read_text())
        self.assertEqual(run['phase'], 'snapshotted')
        self.assertFalse(run.get('snapshots', {}).get('tenant_one'))
        run['phase'] = 'upgrading'  # force the rollback path with the database unsnapshotted
        release.write_json(self.state / 'run.json', run)
        self.stop_at_create = False
        self.sql.clear()
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertFalse(self.renames())

    def test_missing_rollback_snapshot_does_not_accept_the_candidate_database(self):
        self.fail_health = True
        original = self.runner.answer

        def lose_snapshot(argv, stdin):
            if 'up' in argv and argv[-1] == 'guard' and self.fail_health:
                self.postgres.databases.discard(databases.snapshot_name('tenant_one'))
            return original(argv, stdin)

        self.runner.answer = lose_snapshot
        self.assertEqual(self.main(), release.EXIT_ROLLBACK_FAILED)
        self.assertEqual(self.result(), 'halted rollback_snapshot_missing')
        self.assertTrue(self.pool.marker.exists())
        self.assertFalse(self.permit.exists())

    def test_kill_between_drop_and_rename_resumes_rollback(self):
        self.interrupted('rolling_back')
        self.postgres.databases.discard('tenant_one')  # killed after DROP DATABASE, before the RENAME
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertTrue([sql for sql in self.sql if 'RENAME TO "tenant_one"' in sql])
        self.assertEqual(self.served(), OLD)

    def test_failed_snapshot_reopens_connections_on_rollback(self):
        self.fail_create = True
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertIn('ALTER DATABASE "tenant_one" ALLOW_CONNECTIONS true;\n', self.sql)
        self.assertFalse(self.renames())

    def test_resume_keeps_the_worker_stopped(self):
        self.interrupted('captured')
        self.assertEqual(self.main(), release.EXIT_OK)
        calls = self.runner.calls
        self.assertLess(calls.index(['systemctl', 'stop', release.SHARED_WORKER_UNIT]),
                        next(index for index, call in enumerate(calls) if 'capture' in call))

    def test_filestore_swap_resumes_from_each_step(self):
        live = self.filestore('tenant_one')
        pre, failed = live.with_name(live.name + '.pre'), live.with_name(live.name + '.failed')
        states = {'before': (True, True, False), 'live_moved': (False, True, True), 'pre_moved': (True, False, True)}
        for name, (has_live, has_pre, has_failed) in states.items():
            with self.subTest(state=name):
                for path in (live, pre, failed):
                    shutil.rmtree(path, ignore_errors=True)
                for path, present, marker in ((live, has_live, 'new'), (pre, has_pre, 'old'), (failed, has_failed, 'new')):
                    if present:
                        path.mkdir()
                        (path / 'f').write_text('old' if name == 'pre_moved' and path == live else marker)
                inode = (pre if has_pre else live).stat().st_ino
                databases.restore_filestore(live, inode)
                self.assertEqual((live / 'f').read_text(), 'old')
                self.assertFalse(pre.exists() or failed.exists())

    # --- lock, secrets, state ----------------------------------------------------------------------------------
    def test_second_concurrent_start_exits_cleanly(self):
        with open(self.state / 'lock', 'a+') as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.result(), 'nothing to do: another run holds the lock')
        self.assertEqual(self.runner.calls, [])

    def test_the_token_is_in_no_argument_log_state_file_or_foreign_environment(self):
        for failing in (False, True):
            self.fail_health = failing
            self.serve(OLD)
            self.main()
            self.main()
        logged = '\n'.join(' '.join(call) for call in self.runner.calls) + self.log_stream.getvalue()
        for secret in (SECRET, BACKUP_SECRET, TOKEN, GITHUB_TOKEN):
            self.assertNotIn(secret, logged)
        for path in self.state.rglob('*.json'):
            self.assertNotIn(TOKEN, path.read_text())
        for call, env, stdin in zip(self.runner.calls, self.runner.envs, self.runner.stdins):
            if GITHUB_TOKEN in (env or {}).values():
                self.assertEqual(call[0], 'git')  # only git (through its credential helper) gets the token in its environment
            self.assertNotIn(TOKEN, (env or {}).values())  # the registry token goes to docker login on stdin only
            if stdin and TOKEN in stdin:
                self.assertEqual(call[:2], ['docker', 'login'])
                self.assertEqual(stdin, TOKEN + '\n')

    def test_a_failed_command_logs_its_output_tail_with_secrets_masked(self):
        log = make_log([USER, TOKEN], self.log_stream)
        with self.assertRaises(CommandFailed):
            Runner(log)(['sh', '-c', 'echo "fatal: bad token $LEAK"; exit 1'], env={'LEAK': TOKEN})
        self.assertIn('fatal: bad token ***', self.log_stream.getvalue())
        self.assertNotIn(TOKEN, self.log_stream.getvalue())

    def test_registry_calls_use_the_private_docker_config_inside_the_state_dir(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        config = self.state / 'docker-config'
        self.assertEqual(config.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o700)
        registry_calls = [env for call, env in zip(self.runner.calls, self.runner.envs)
                          if call[:2] in (['docker', 'login'], ['docker', 'pull'], ['docker', 'create'])]
        self.assertTrue(registry_calls)
        for env in registry_calls:
            self.assertEqual(env['DOCKER_CONFIG'], str(config))

    def remote_git_calls(self):
        return [(call, env) for call, env in zip(self.runner.calls, self.runner.envs) if 'credential.helper=' in call]

    def test_no_subprocess_receives_a_token_it_does_not_need(self):
        self.environ['LIWAN_GITHUB_READ_TOKEN'] = GITHUB_TOKEN
        self.serve(OLD)
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertTrue(self.runner.calls)
        for call, env, stdin in zip(self.runner.calls, self.runner.envs, self.runner.stdins):
            with self.subTest(call=' '.join(call[:4])):
                self.assertIsNotNone(env, 'a call without an environment would inherit every token')
                self.assertNotIn('LIWAN_GHCR_READ_TOKEN', env)
                self.assertNotIn(TOKEN, env.values())
                if 'credential.helper=' in call:  # git talking to GitHub is the only call that holds the source token
                    self.assertEqual(env.get('LIWAN_GITHUB_READ_TOKEN'), GITHUB_TOKEN)
                else:
                    self.assertNotIn('LIWAN_GITHUB_READ_TOKEN', env)
                    self.assertNotIn(GITHUB_TOKEN, env.values())
                self.assertNotIn(GITHUB_TOKEN, ' '.join(call))
                if stdin and TOKEN in stdin:
                    self.assertEqual(call[:2], ['docker', 'login'])

    def test_git_without_a_github_token_runs_with_no_credential(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        remote = self.remote_git_calls()
        self.assertTrue(remote)
        for call, env in remote:
            self.assertEqual(env['GIT_TERMINAL_PROMPT'], '0')
            self.assertNotIn('LIWAN_GITHUB_READ_TOKEN', env)
            self.assertEqual([part for part in call if part.startswith('credential.helper=')], ['credential.helper='])

    def test_git_with_a_github_token_gets_it_only_through_the_environment_helper(self):
        self.environ['LIWAN_GITHUB_READ_TOKEN'] = GITHUB_TOKEN
        self.assertEqual(self.main(), release.EXIT_OK)
        remote = self.remote_git_calls()
        self.assertTrue(remote)
        for call, env in remote:
            self.assertEqual(env['GIT_TERMINAL_PROMPT'], '0')
            self.assertEqual(env['LIWAN_GITHUB_READ_TOKEN'], GITHUB_TOKEN)
            self.assertIn('$LIWAN_GITHUB_READ_TOKEN', ' '.join(call))  # a reference, never the value
            self.assertNotIn(GITHUB_TOKEN, ' '.join(call))
        for call, env in zip(self.runner.calls, self.runner.envs):
            if call[0] != 'git':
                self.assertNotIn('LIWAN_GITHUB_READ_TOKEN', env or {})

    # --- snapshot, maintenance, worker --------------------------------------------------------------------------
    def test_snapshot_closes_connections_before_copy(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        snapshot = next(sql for sql in self.sql if 'CREATE DATABASE' in sql and 'tenant_one' in sql)
        order = ['ALLOW_CONNECTIONS false', 'pg_terminate_backend', 'WITH (FORCE)', 'CREATE DATABASE',
                 'ALLOW_CONNECTIONS true']
        positions = [snapshot.index(step) for step in order]
        self.assertEqual(positions, sorted(positions))

    # --- the backup fence: a release and the backup timer never touch one database together ----------------------
    FENCED = ('tenant_one', 'liwan_control')

    def capture_attempt(self, database):
        """What the backup timer does at this moment: try the capture's lock on ``database``."""
        try:
            with backup_lock.database_lock(database):
                return 'ran'
        except BackupHeldError:
            return 'yielded'

    def assert_all_lockable(self):
        for database in self.FENCED:
            self.assertEqual(self.capture_attempt(database), 'ran', database)

    def held_by_the_release(self, database):
        """Whether the release holds ``database`` right now: another party cannot take its hold."""
        probe = backup_lock.ReleaseHold(self.locks)
        try:
            return probe.acquire([database], wait_seconds=0) == [database]
        finally:
            probe.release()

    def watch_fence(self):
        """Probe every command: record the phase and what a capture meets; check every terminate against the hold."""
        self.probes, self.terminated_unheld = [], []

        def probe(argv, stdin):
            phase = self.phase_record().get('phase')
            outcomes = {database: self.capture_attempt(database) for database in self.FENCED}
            self.probes.append((phase, argv, outcomes))
            for database in re.findall(r"datname = '([^']+)'", stdin or ''):
                if 'pg_terminate_backend' in stdin and not self.held_by_the_release(database):
                    self.terminated_unheld.append(database)
        self.on_command = probe

    def outcomes_in(self, phases):
        return {outcome for phase, _argv, outcomes in self.probes if phase in phases for outcome in outcomes.values()}

    def test_a_capture_yields_from_the_start_of_the_release_captures_until_opened(self):
        self.watch_fence()
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.outcomes_in(('stopping', 'snapshotted', 'upgrading', 'starting', 'opening')), {'yielded'})
        self.assertEqual(self.outcomes_in(('verified', 'quiescing')), {'ran'})
        self.assertEqual(self.outcomes_in(('opened', 'committed', 'cleanup')), {'ran'})
        self.assertEqual(self.terminated_unheld, [])
        self.assertTrue(any('pg_terminate_backend' in sql for sql in self.sql))  # the probe saw the real statements
        self.assert_all_lockable()

    def test_a_timer_capture_during_the_release_own_captures_yields(self):
        self.watch_fence()
        self.assertEqual(self.main(), release.EXIT_OK)
        own = [outcomes for _phase, argv, outcomes in self.probes if 'capture' in argv]
        self.assertEqual(len(own), 2)
        self.assertEqual({outcome for outcomes in own for outcome in outcomes.values()}, {'yielded'})

    def test_the_release_own_captures_inherit_the_hold_it_holds(self):
        seen = []

        def child(argv, _stdin):
            if 'capture' in argv:
                env, fds = self.runner.last_env, self.runner.last_pass_fds
                descriptor = int(env[backup_lock.RELEASE_HOLD_FD_ENV])
                database = argv[argv.index('--db-name') + 1] if '--db-name' in argv else 'tenant_one'
                hold = self.locks / f'{database}.hold'
                seen.append((fds == (descriptor,), os.fstat(descriptor).st_ino == hold.stat().st_ino))
                # What the child does: it takes the capture lock through the inherited hold, and the timer's capture yields.
                with mock.patch.dict(os.environ, {backup_lock.RELEASE_HOLD_FD_ENV: str(descriptor)}):
                    with backup_lock.database_lock(database):
                        with mock.patch.dict(os.environ):
                            os.environ.pop(backup_lock.RELEASE_HOLD_FD_ENV)  # the timer's capture is another process
                            seen.append(('child ran', self.capture_attempt(database)))
        self.on_command = child
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(seen, [(True, True), ('child ran', 'yielded'), (True, True), ('child ran', 'yielded')])

    def test_a_capture_yields_during_the_rollback_swap_and_nothing_is_terminated_unheld(self):
        self.fail_upgrade_of = 'tenant_one'
        self.watch_fence()
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back upgrade_failed')
        self.assertEqual(self.outcomes_in(('rolling_back',)), {'yielded'})
        self.assertTrue(self.renames())
        self.assertEqual(self.terminated_unheld, [])
        self.assert_all_lockable()

    def test_every_database_is_lockable_again_on_every_exit_path(self):
        def raise_at_upgrade(argv, _stdin):
            if '-u' in argv:
                raise RuntimeError('the process hit an unexpected error')

        scenarios = {
            'committed': (lambda: None, release.EXIT_OK),
            'rolled back': (lambda: setattr(self, 'fail_upgrade_of', 'tenant_one'), release.EXIT_FAILED),
            'halted': (lambda: (setattr(self, 'fail_upgrade_of', 'tenant_one'), setattr(self, 'fail_restore_render', True)),
                       release.EXIT_ROLLBACK_FAILED),
            'unexpected error': (lambda: setattr(self, 'on_command', raise_at_upgrade), release.EXIT_FAILED),
        }
        for name, (arrange, code) in scenarios.items():
            with self.subTest(path=name):
                self.setUp()
                arrange()
                self.assertEqual(self.main(), code, self.log_stream.getvalue()[-400:])
                self.assert_all_lockable()
                self.assertFalse(any(self.held_by_the_release(database) for database in self.FENCED))

    def test_an_unfinished_rollback_command_leaves_every_database_lockable(self):
        self.interrupted('upgrading')
        self.assertEqual(self.main('rollback', '--environment', 'staging'), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back operator_rollback')
        self.assertTrue(self.renames())
        self.assert_all_lockable()

    def test_a_release_that_meets_a_running_capture_refuses_before_anything_stops(self):
        self.fake_clock()
        with backup_lock.database_lock('tenant_one'):
            self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused backup_in_progress')
        self.assertIn('a backup of tenant_one, or a deploy.restore prepare, upgrade or discard on this host, was still running', self.log_stream.getvalue())
        self.assertGreaterEqual(self.now, backup_lock.BACKUP_HOLD_WAIT_SECONDS)
        self.assertFalse(self.commands('capture'))  # refused before the release's own captures, so never `backup_failed`
        self.assertFalse(any('pg_terminate_backend' in sql for sql in self.sql))
        self.assertFalse(self.compose_stops())
        self.assertFalse(self.pool.marker.exists())
        self.assertTrue(self.permit.exists() and self.worker_running)  # the worker is started again
        self.assertEqual(self.served(), OLD)
        self.assertFalse((self.state / 'run.json').exists())
        self.assertFalse((self.state / 'halted.json').exists())
        self.assertEqual(release.read_json(self.state / 'failed.json')['reason'], 'backup_in_progress')
        self.assertEqual(self.alert_events(), ['deploy_failed'])
        self.assertFalse(any(self.held_by_the_release(database) for database in self.FENCED))  # nothing stayed held
        self.assertEqual(self.capture_attempt('liwan_control'), 'ran')

    def test_a_release_that_meets_a_restore_of_any_tenant_refuses_and_names_the_restore_commands(self):
        self.fake_clock()
        with backup_lock.copy_run('a_retired_tenant'):
            self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused backup_in_progress')
        self.assertIn('a backup of liwan_control, or a deploy.restore prepare, upgrade or discard on this host, was still running', self.log_stream.getvalue())
        self.assertFalse(self.compose_stops())
        self.assertEqual(self.served(), OLD)

    def test_a_capture_that_ends_inside_the_bound_lets_the_release_commit(self):
        self.fake_clock()
        capture = backup_lock.database_lock('tenant_one')
        capture.__enter__()
        self.on_sleep = lambda: capture.__exit__(None, None, None) if self.now >= 30 and self.on_sleep else None
        self.assertEqual(self.main(), release.EXIT_OK)
        self.on_sleep = None
        self.assertEqual(len(self.commands('capture')), 2)  # the release's own captures ran once the timer's had ended
        self.assertEqual(self.served(), NEW)
        self.assertLess(self.now, backup_lock.BACKUP_HOLD_WAIT_SECONDS)

    def test_a_resumed_run_that_meets_a_running_capture_halts_with_no_statement_run(self):
        for phase in ('snapshotted', 'upgrading'):
            with self.subTest(phase=phase):
                self.setUp()
                self.fake_clock()
                self.interrupted(phase)
                with backup_lock.database_lock('tenant_one'):
                    self.assertEqual(self.main(), release.EXIT_ROLLBACK_FAILED)
                self.assertEqual(self.result(), 'halted backup_in_progress')
                self.assertEqual(self.sql, [])
                self.assertEqual(release.read_json(self.state / 'halted.json')['reason'], 'backup_in_progress')
                self.assertTrue(self.pool.marker.exists())  # maintenance stays on
                self.assertFalse(self.permit.exists())
                self.assertEqual(self.capture_attempt('liwan_control'), 'ran')

    def test_a_resumed_run_takes_the_hold_again_before_it_closes_a_database(self):
        self.interrupted('snapshotted')
        self.watch_fence()
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.terminated_unheld, [])
        self.assertEqual(self.outcomes_in(('upgrading', 'starting', 'opening')), {'yielded'})

    def test_a_deleted_hold_file_is_a_lost_hold_and_no_session_is_terminated(self):
        def delete_hold(argv, stdin):
            if self.phase_record().get('phase') == 'snapshotted' and 'aclexplode' in (stdin or '') and "'tenant_one'" in stdin:
                (self.locks / 'tenant_one.hold').unlink()
        self.on_command = delete_hold
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back backup_hold_lost')
        self.assertFalse(any('pg_terminate_backend' in sql and 'tenant_one' in sql for sql in self.sql))

    def test_a_hold_lost_before_the_rollback_swap_halts_without_terminating(self):
        self.fail_upgrade_of = 'tenant_one'

        def delete_hold(argv, stdin):
            if self.phase_record().get('phase') == 'rolling_back' and "datname = 'tenant_one'" in (stdin or ''):
                (self.locks / 'tenant_one.hold').unlink(missing_ok=True)
        self.on_command = delete_hold
        self.assertEqual(self.main(), release.EXIT_ROLLBACK_FAILED)
        self.assertEqual(self.result(), 'halted backup_hold_lost')
        self.assertFalse(self.renames())
        self.assertEqual(self.sql_after_upgrade_terminating(), [])

    def sql_after_upgrade_terminating(self):
        """Terminating statements issued by the rollback: the swap's, never the snapshot's."""
        return [sql for sql in self.sql if 'pg_terminate_backend' in sql and 'DROP DATABASE "tenant_one" WITH' in sql]

    def test_an_unusable_lock_directory_refuses_before_anything_stops(self):
        for value in ('relative/locks', str(self.root / 'no-parent' / 'locks')):
            with self.subTest(directory=value):
                self.setUp()
                environ = {**self.environ, backup_lock.LOCK_DIR_ENV: value}
                self.assertEqual(self.main(environ=environ), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused backup_lock_dir_unusable')
                self.assertIn(backup_lock.LOCK_DIR_ENV, self.log_stream.getvalue())
                self.assertFalse(self.compose_stops())
                self.assertFalse(any('pg_terminate_backend' in sql for sql in self.sql))
                self.assertTrue(self.permit.exists() and self.worker_running)

    def test_a_first_deploy_takes_no_hold(self):
        self.first_deploy()
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertFalse(self.locks.exists() and any(self.locks.iterdir()))

    def test_maintenance_marker_set_during_run_and_removed_after_open(self):
        seen = []
        original = self.runner.answer

        def watch(argv, stdin):
            if argv[-1] == 'control-migrate':  # the production migration, not the pre-maintenance rehearsal
                seen.append(self.pool.marker.exists())
            return original(argv, stdin)
        self.runner.answer = watch
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(seen, [True])
        self.assertFalse(self.pool.marker.exists())

    def test_worker_starts_only_after_served_is_written(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.worker_started_after_served, [True])

    def test_worker_is_stopped_before_the_tenant_inventory_and_only_once(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        calls = self.runner.calls
        stop = calls.index(['systemctl', 'stop', release.SHARED_WORKER_UNIT])
        inventory = [i for i, call in enumerate(calls) if call[0] == 'node'][-1]
        self.assertLess(stop, inventory)
        self.assertEqual(calls.count(['systemctl', 'stop', release.SHARED_WORKER_UNIT]), 1)

    def test_compose_never_builds_or_pulls(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        for call in self.runner.calls:
            if 'compose' in call and 'up' in call:
                self.assertIn('--no-build', call)
                self.assertEqual(call[call.index('--pull') + 1], 'never')

    def test_release_tree_is_readable_by_the_worker(self):
        previous = os.umask(0o077)
        try:
            self.assertEqual(self.main(), release.EXIT_OK)
        finally:
            os.umask(previous)
        tree = self.paths.releases / NEW
        self.assertEqual(tree.stat().st_mode & 0o777, 0o755)
        self.assertEqual((tree / 'deploy/odoo/upgrade_smoke.py').stat().st_mode & 0o777, 0o644)
        npm = self.commands('ci')[0]
        self.assertEqual(npm[npm.index('--workspace') + 1], 'apps/control-plane')
        self.assertIn('--include=dev', npm)  # tsx is a dev dependency and the worker runs it

    def test_pgpassfile_from_the_config_reaches_the_backup_environment(self):
        config = self.paths.config_root / 'staging.env'
        config.write_text(config.read_text() + 'PGPASSFILE=/etc/liwan-release/pgpass\n')
        self.assertEqual(self.main(), release.EXIT_OK)
        capture = self.commands('capture')[0]
        self.assertEqual(self.runner.envs[self.runner.calls.index(capture)]['PGPASSFILE'], '/etc/liwan-release/pgpass')

    def shared_compose(self):
        return json.loads((self.root / 'shared.compose.json').read_text())['imageTag']

    def test_the_worker_compose_file_is_rendered_from_the_deployed_stack_before_the_worker_starts(self):
        os.chmod(self.root / 'shared.env', 0o640)
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.shared_compose(), NEW)
        target = self.root / 'shared.compose.json'
        self.assertEqual(target.stat().st_mode & 0o777, 0o640)  # the shared env file's mode: it holds the same secrets
        self.assertFalse(target.with_name(target.name + '.tmp').exists())
        render = next(call for call in self.runner.calls if '--output' in call and release.CONTROL_PROJECT not in call)
        self.assertEqual(render[render.index('--profile') + 1], '*')
        files = [render[index + 1] for index, word in enumerate(render) if word == '-f']
        self.assertEqual(files, [str(self.state / 'stack' / NEW / 'compose.yml')])
        self.assertLess(self.runner.calls.index(render), self.runner.calls.index(['systemctl', 'start', release.SHARED_WORKER_UNIT]))

    def test_a_failed_render_of_the_candidate_rolls_back_to_the_served_file(self):
        (self.root / 'shared.compose.json').write_text(json.dumps({'imageTag': OLD}))
        self.fail_render = True
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back shared_compose_render_failed')
        self.assertEqual(self.shared_compose(), OLD)  # the rollback rendered the restored release
        self.assertFalse((self.root / 'shared.compose.json.tmp').exists())

    def assert_refused_before_anything_stops(self, detail):
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused invalid_shared_env')
        self.assertIn(detail, self.log_stream.getvalue())
        self.assertEqual(self.compose_stops(), [])
        self.assertEqual(self.commands('psql'), [])
        self.assertEqual(self.worker_mutations(), [])
        self.assertFalse((self.state / 'halted.json').exists())
        self.assertEqual(self.served(), OLD)

    def test_a_shared_env_file_without_the_compose_path_is_refused_before_anything_stops(self):
        (self.root / 'shared.env').write_text(f'LIWAN_TENANT_REGISTRY_DIR={self.root}/registry\nDB_PASSWORD={SECRET}\n{POLICY}')
        self.assert_refused_before_anything_stops('LIWAN_SHARED_COMPOSE_FILE')

    def test_a_relative_compose_path_is_refused_before_anything_stops(self):
        (self.root / 'shared.env').write_text(f'LIWAN_TENANT_REGISTRY_DIR={self.root}/registry\n'
                                              f'LIWAN_SHARED_COMPOSE_FILE=shared.compose.json\n{POLICY}')
        self.assert_refused_before_anything_stops('absolute path')

    def test_a_missing_compose_directory_is_refused_before_anything_stops(self):
        (self.root / 'shared.env').write_text(f'LIWAN_TENANT_REGISTRY_DIR={self.root}/registry\n'
                                              f'LIWAN_SHARED_COMPOSE_FILE={self.root}/absent/shared.compose.json\n{POLICY}')
        self.assert_refused_before_anything_stops('does not exist or is not writable')

    def test_a_shared_env_file_the_worker_cannot_read_is_refused_before_anything_stops(self):
        with mock.patch.object(release, 'unreadable_by_worker', return_value=True):
            self.assert_refused_before_anything_stops('unreadable by group and others')

    # --- first release on a fresh host -------------------------------------------------------------------
    def up_projects(self):
        # The control database comes up on its own before each role convergence (`ensure_control_roles`); that is not a start of the stack.
        return [call[call.index('-p') + 1] for call in self.runner.calls if 'up' in call and '--wait' in call and call[-1] != 'control-db']

    def test_the_control_api_starts_before_the_shared_stack_that_joins_its_network(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.up_projects(), ['liwan', 'liwan-control', 'liwan', 'liwan', 'liwan'])
        self.assertEqual([requested for _, requested, _, _ in self.runner.up_events if requested != ['control-db']],
                         [['db'], ['control-api', 'vendor-console'], ['odoo', 'web', 'ai'], ['guard'], ['proxy']])

    def control_calls(self, verb):
        return [call for call in self.runner.calls if 'compose' in call and 'liwan-control' in call and verb in call and call[-1] != 'control-db']

    def test_the_vendor_console_starts_with_the_control_api_and_stops_with_it(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        (up,) = self.control_calls('--wait')
        self.assertEqual(up[-2:], ['control-api', 'vendor-console'])
        stops = self.control_calls('stop')
        self.assertTrue(stops)
        for stop in stops:
            self.assertEqual(stop[-2:], ['control-api', 'vendor-console'])

    def test_a_rollback_restarts_the_control_api_before_the_shared_stack_too(self):
        self.fail_health = True
        self.main()
        self.assertEqual(self.up_projects(), ['liwan', 'liwan-control', 'liwan', 'liwan',
                                              'liwan',  # the database, which the swap reads
                                              'liwan', 'liwan-control', 'liwan', 'liwan', 'liwan'])
        self.assertEqual(self.runner.up_events[-1][:2], ('rolled_back', ['proxy']))

    def test_external_images_are_pulled_by_their_pinned_digest(self):
        pgvector = 'pgvector/pgvector:pg16@sha256:' + 'c' * 64
        postgres = 'postgres:16@sha256:' + 'd' * 64
        self.external = f'{pgvector}\n{postgres}\n'
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertIn(pgvector, self.product_pulls())
        self.assertIn(postgres, self.product_pulls())
        recorded = json.loads((self.state / f'releases/{NEW}.json').read_text())['images']
        self.assertFalse({pgvector, postgres} & set(recorded))  # an external image is never pruned with an old release

    def test_every_pull_has_a_timeout_and_a_failed_one_is_tried_again(self):
        flaky = f'{REGISTRY}/liwan-odoo@{AMD64}'
        self.pull_failures = {flaky: release.PULL_ATTEMPTS - 1}
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(len([call for call in self.runner.calls if call[:2] == ['docker', 'pull'] and call[-1] == flaky]),
                         release.PULL_ATTEMPTS)
        self.assertEqual(self.pauses(), [release.PULL_RETRY_PAUSE_SECONDS] * (release.PULL_ATTEMPTS - 1))
        pulls = [index for index, call in enumerate(self.runner.calls) if call[:2] == ['docker', 'pull']
                 and 'liwan-release' not in call[-1]]
        self.assertTrue(pulls)
        self.assertEqual({self.runner.timeouts[index] for index in pulls}, {release.PULL_TIMEOUT_SECONDS})

    def test_a_pull_that_never_succeeds_is_refused_before_anything_stops(self):
        stuck = f'{REGISTRY}/liwan-odoo@{AMD64}'
        self.pull_failures = {stuck: 99}
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back image_pull_failed')
        self.assertEqual(len([call for call in self.runner.calls if call[-1] == stuck]), release.PULL_ATTEMPTS)
        self.assertEqual(self.compose_stops(), [])
        psql = [(call, sql) for call, sql in zip(self.runner.calls, self.runner.stdins, strict=True) if 'psql' in call]
        self.assertEqual([call for call, _ in psql[:-2]], self.assertion_runs())
        checkout = (self.paths.releases / OLD).resolve()
        trial_probe = ['docker', 'compose', '-p', 'liwan-control',
                       '-f', str(checkout / 'deploy/control-plane/compose.production.yml'),
                       '-f', str(checkout / 'deploy/control-plane/compose.host-link.yml'),
                       '--env-file', str(self.root / 'shared.env'), '--env-file', str(self.state / 'release.env'),
                       'exec', '-T', 'control-db', 'psql', '-U', 'liwan_control', '-d', 'liwan_control',
                       '-v', 'ON_ERROR_STOP=1', '-At', '-f', '-', '-q']
        self.assertEqual(psql[-2:], [(trial_probe, demo_state.STAGING_TRIAL_INVENTORY_SQL),
                                    (self.assertion_runs()[0], demo_state.DEMO_DATABASES_SQL)])  # no size or other SQL
        self.assertEqual(self.served(), OLD)
        self.assertEqual(self.alert_events(), ['deploy_failed'])

    def test_a_command_that_runs_past_its_timeout_is_killed_and_fails(self):
        runner = Runner(lambda message: None)
        argv = [sys.executable, '-c', 'import time; time.sleep(30)']
        self.assertEqual(runner(argv, check=False, timeout=0.2)[0], release.TIMED_OUT)
        with self.assertRaises(CommandFailed):
            runner(argv, timeout=0.2)

    def test_the_output_a_command_wrote_before_its_timeout_reaches_the_log(self):
        lines = []
        runner = Runner(lines.append)
        argv = [sys.executable, '-u', '-c', 'import time; print("first"); print("last"); time.sleep(30)']
        with self.assertRaises(CommandFailed):
            runner(argv, timeout=1)
        self.assertEqual(['  first', '  last'], lines[-2:])


    def pauses(self):
        return [seconds for _, seconds in self.sleep_marks if seconds != release.WORKER_SETTLE_SECONDS]

    # --- worker dependencies and start ---------------------------------------------------------------------
    def npm_prefixes(self):
        return [call[call.index('--prefix') + 1] for call in self.runner.calls if call[0] == 'npm']

    def existing_release_folder(self, installed):
        target = self.paths.releases / NEW
        target.mkdir()
        write_smoke(target)
        if installed:
            (target / release.DEPENDENCY_MARKER).parent.mkdir(parents=True)
            (target / release.DEPENDENCY_MARKER).write_text('{}')
        return target

    def test_an_existing_release_folder_without_the_worker_dependencies_gets_them(self):
        target = self.existing_release_folder(installed=False)
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.npm_prefixes(), [str(target)])
        self.assertTrue((target / release.DEPENDENCY_MARKER).exists())

    def test_an_existing_release_folder_with_the_dependencies_is_left_alone(self):
        self.existing_release_folder(installed=True)
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.npm_prefixes(), [])

    def test_a_failed_install_into_an_existing_folder_leaves_no_tree_the_next_run_takes_as_complete(self):
        target = self.existing_release_folder(installed=False)
        self.fail_npm = True
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back worker_dependencies_failed')
        self.assertFalse((target / 'node_modules').exists())
        self.assertEqual(self.served(), OLD)
        self.fail_npm = False
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(len(self.npm_prefixes()), 2)

    def test_the_worker_is_checked_only_after_the_settle_period(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        calls = [' '.join(call) for call in self.runner.calls]
        start = calls.index('systemctl start ' + release.SHARED_WORKER_UNIT)
        self.assertIn((start + 1, release.WORKER_SETTLE_SECONDS), self.sleep_marks)  # between start and the check
        self.assertEqual(calls[start + 1], 'systemctl is-active --quiet ' + release.SHARED_WORKER_UNIT)
        unit = (Path(release.__file__).resolve().parents[1] / 'control-plane/liwan-shared-worker.service').read_text()
        restart = int(re.search(r'^RestartSec=(\d+)$', unit, re.MULTILINE).group(1))
        self.assertTrue(0 < release.WORKER_SETTLE_SECONDS < restart)  # a crashed worker is still auto-restarting at the check

    # --- the commercial catalog ----------------------------------------------------------------------------
    def catalog_syncs(self):
        return [call for call in self.runner.calls if 'catalog-sync' in call]

    def test_catalog_sync_runs_as_the_final_upgrade_step_with_the_release_tag(self):
        shared = self.root / 'shared.env'
        shared.write_text(shared.read_text() + 'AI_DATABASE_URL=postgresql://liwan_ai:pw@db:5432/liwan_ai\n')
        self.assertEqual(self.main(), release.EXIT_OK)
        calls = self.runner.calls
        migrate = calls.index(self.control_migrations()[0])
        initialize = next(i for i, call in enumerate(calls) if '--initialize-control' in call)
        sync_index = next(i for i, call in enumerate(calls) if 'catalog-sync' in call)
        up = next(i for i, call in enumerate(calls) if 'up' in call and '--wait' in call and call[-1] != 'control-db')
        self.assertEqual(sync_index, initialize + 1)
        self.assertLess(migrate, initialize)
        self.assertLess(sync_index, up)
        sync = calls[sync_index]
        self.assertEqual(sync[sync.index('--profile'):], [
            '--profile', 'admin', 'run', '--rm', '--pull', 'never', '-T', 'control-admin', 'catalog-sync',
            'release-19.0.1.0.7', 'Release release/19.0.1.0.7'])
        self.assertEqual(self.runner.envs[sync_index], self.runner.envs[migrate])
        self.assertIsNotNone(self.runner.envs[sync_index])

    def test_catalog_sync_prefers_an_explicit_tag_and_falls_back_to_the_commit(self):
        recorded = []

        class Stub:
            child_env = {'LIWAN_MAINTENANCE_DIR': '/tmp/marker'}

            def control_compose(self, checkout):
                return ['docker', 'compose', '-p', 'liwan-control']

            def run_command(self, argv, env=None):
                recorded.append((argv, env))

        checkout = self.root / 'checkout'
        release.Releaser.sync_catalog(Stub(), {'tag': 'release/19.0.1.0.11/rc', 'ref': 'refs/tags/ignored',
                                                'commit': 'c' * 40}, checkout)
        release.Releaser.sync_catalog(Stub(), {'commit': 'd' * 40}, checkout)
        tagged, bare = recorded
        self.assertEqual(tagged[0][-2:], ['release-19.0.1.0.11-rc', 'Release release/19.0.1.0.11/rc'])
        self.assertEqual(bare[0][-2:], ['commit-' + 'd' * 12, 'Release ' + 'd' * 12])
        self.assertEqual(tagged[1], Stub.child_env)

    def test_a_failed_catalog_sync_rolls_the_release_back_and_does_not_continue(self):
        shared = self.root / 'shared.env'
        shared.write_text(shared.read_text() + 'AI_DATABASE_URL=postgresql://liwan_ai:pw@db:5432/liwan_ai\n')
        self.fail_catalog_sync = True
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back catalog_sync_failed')
        self.assertEqual(self.served(), OLD)
        self.assertEqual(len(self.control_migrations()), 1)
        self.assertEqual(len(self.ai_initializations()), 1)
        self.assertEqual(len(self.catalog_syncs()), 1)
        self.assertFalse([event for event in self.runner.up_events if event[0] in ('starting', 'opening')])

    # --- the AI control state ----------------------------------------------------------------------------
    def ai_initializations(self):
        return [call for call in self.runner.calls if '--initialize-control' in call]

    def test_the_ai_control_tables_are_initialised_after_the_control_migration_and_before_the_start(self):
        shared = self.root / 'shared.env'
        shared.write_text(shared.read_text() + 'AI_DATABASE_URL=postgresql://liwan_ai:pw@db:5432/liwan_ai\n')
        self.assertEqual(self.main(), release.EXIT_OK)
        calls = self.runner.calls
        (initialize,) = self.ai_initializations()
        self.assertEqual(initialize[initialize.index('run'):], [
            'run', '--rm', '--pull', 'never', '-T', 'ai', 'python', '-m', 'liwan_ai_service.store', '--initialize-control'])
        migrate = calls.index(self.control_migrations()[0])
        sync = next(i for i, call in enumerate(calls) if 'catalog-sync' in call)
        up = next(i for i, call in enumerate(calls) if 'up' in call and '--wait' in call and call[-1] != 'control-db')
        self.assertLess(migrate, calls.index(initialize))
        self.assertLess(calls.index(initialize), sync)
        self.assertLess(sync, up)

    def test_a_failed_ai_initialisation_rolls_the_release_back_with_its_own_reason(self):
        shared = self.root / 'shared.env'
        shared.write_text(shared.read_text() + 'AI_DATABASE_URL=postgresql://liwan_ai:pw@db:5432/liwan_ai\n')
        self.fail_ai_initialization = True
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back ai_control_initialization_failed')
        self.assertEqual(self.served(), OLD)
        self.assertEqual(self.catalog_syncs(), [])

    def test_an_ai_database_given_through_the_release_environment_counts_as_configured(self):
        # compose also reads the process environment (the release config and the process), so the skip must see it too
        url = 'postgresql://liwan_ai:pw@db:5432/liwan_ai'
        self.assertEqual(self.main(environ={**self.environ, release.AI_DATABASE_URL_KEY: url}), release.EXIT_OK)
        self.assertEqual(len(self.ai_initializations()), 1)

    def test_an_empty_ai_database_in_the_process_environment_overrides_the_shared_file(self):
        shared = self.root / 'shared.env'
        shared.write_text(shared.read_text() + 'AI_DATABASE_URL=postgresql://liwan_ai:pw@db:5432/liwan_ai\n')
        self.assertEqual(self.main(environ={**self.environ, release.AI_DATABASE_URL_KEY: ''}), release.EXIT_OK)
        self.assertEqual(self.ai_initializations(), [])

    def test_the_ai_control_tables_are_left_alone_without_an_ai_database(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.ai_initializations(), [])

    # --- alerts --------------------------------------------------------------------------------------------
    def test_a_refused_alert_logs_the_reason_alerts_gave_with_secrets_masked(self):
        self.alert_result = (2, f'alerts: no alert channel is configured for {SECRET}\n')
        self.free = 0  # any failing run raises an alert
        self.main()
        log = self.log_stream.getvalue()
        self.assertIn('alert deploy_failed was not delivered (exit 2): no alert channel is configured for ***', log)
        self.assertNotIn(SECRET, log)

    def test_an_alert_that_fails_without_a_reason_keeps_the_plain_line(self):
        self.alert_result = (1, '')
        self.free = 0
        self.main()
        self.assertIn('alert deploy_failed was not delivered (exit 1)\n', self.log_stream.getvalue())

    # --- the shared Odoo config ------------------------------------------------------------------------------
    @property
    def pending_config(self):
        return self.odoo_config.with_name(self.odoo_config.name + '.next')

    def test_a_shared_odoo_config_path_that_cannot_be_written_is_refused_before_anything_stops(self):
        shared = self.root / 'shared.env'
        text = shared.read_text()
        self.odoo_config.unlink()
        self.odoo_config.mkdir()  # docker would create this directory itself on a missing bind source
        self.assert_refused_before_anything_stops('is not a file')
        shared.write_text(text.replace(f'LIWAN_SHARED_ODOO_CONFIG={self.odoo_config}\n', ''))
        self.assert_refused_before_anything_stops('LIWAN_SHARED_ODOO_CONFIG')
        shared.write_text(text.replace(str(self.odoo_config), 'odoo.conf'))
        self.assert_refused_before_anything_stops('absolute path')
        shared.write_text(text.replace(str(self.odoo_config), f'{self.root}/absent/odoo.conf'))
        self.assert_refused_before_anything_stops('does not exist or is not writable')

    def test_a_missing_migration_env_file_is_refused_before_anything_stops(self):
        shared = self.root / 'shared.env'
        text = shared.read_text()
        self.migrate_env.unlink()
        self.assert_refused_before_anything_stops(str(self.migrate_env))
        shared.write_text(text.replace(f'LIWAN_CONTROL_MIGRATE_ENV_FILE={self.migrate_env}\n', ''))
        self.assert_refused_before_anything_stops('LIWAN_CONTROL_MIGRATE_ENV_FILE')
        self.assertNotIn(SECRET, self.log_stream.getvalue())

    def test_a_missing_control_private_directory_setting_is_refused_in_prepare(self):
        shared = self.root / 'shared.env'
        shared.write_text(shared.read_text().replace(f'LIWAN_CONTROL_PRIVATE_DIR={self.control_private}\n', ''))
        self.assert_refused_before_anything_stops('LIWAN_CONTROL_PRIVATE_DIR')
        self.assertEqual(self.role_calls, [])

    def test_a_missing_vendor_console_env_file_is_refused_before_anything_stops(self):
        shared = self.root / 'shared.env'
        text = shared.read_text()
        self.vendor_env.unlink()
        self.assert_refused_before_anything_stops(str(self.vendor_env))
        self.vendor_env.mkdir()  # a directory at the path is not the file either
        self.log_stream.seek(0)
        self.log_stream.truncate(0)
        self.assert_refused_before_anything_stops(str(self.vendor_env))
        shared.write_text(text.replace(f'LIWAN_VENDOR_ADMIN_ENV_FILE={self.vendor_env}\n', ''))
        self.assert_refused_before_anything_stops('LIWAN_VENDOR_ADMIN_ENV_FILE')
        shared.write_text(text.replace(str(self.vendor_env), 'vendor-admin.env'))
        self.assert_refused_before_anything_stops('absolute path')
        self.assertNotIn(SECRET, self.log_stream.getvalue())

    def test_an_odoo_config_the_candidate_validator_rejects_is_refused_in_prepare_with_nothing_stopped(self):
        self.odoo_config_invalid = True
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused odoo_config_invalid')
        self.assertIn(str(self.pending_config), self.log_stream.getvalue())
        self.assertEqual(self.odoo_config.read_text(), RENDERED + '[options]\n')  # the live file is untouched
        self.assertEqual(self.compose_stops(), [])
        self.assertEqual(self.commands('psql'), [])
        self.assertEqual(self.worker_mutations(), [])
        self.assertEqual(self.candidate_renders, [])  # refused before the render, the pulls and the disk check
        self.assertFalse((self.state / 'halted.json').exists())

    def set_restore_config(self):
        restore = self.root / 'restore-odoo.conf'
        restore.write_text('[options]\n')
        shared = self.root / 'shared.env'
        shared.write_text(shared.read_text() + f'LIWAN_RESTORE_ODOO_CONFIG={restore}\n')
        return restore

    def validator_calls(self):
        return [(argv, env) for argv, env in zip(self.runner.calls, self.runner.envs)
                if 'deploy/shared/validate_odoo_config.py' in ' '.join(argv)]

    def test_a_restore_config_the_candidate_validator_rejects_is_refused_in_prepare_with_nothing_stopped(self):
        restore = self.set_restore_config()
        self.restore_config_invalid = True
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused odoo_config_invalid')
        self.assertIn(f'{restore} (LIWAN_RESTORE_ODOO_CONFIG)', self.log_stream.getvalue())
        self.assertEqual(self.compose_stops(), [])
        self.assertEqual(self.commands('psql'), [])
        self.assertEqual(self.worker_mutations(), [])
        self.assertEqual(self.candidate_renders, [])
        self.assertFalse((self.state / 'halted.json').exists())

    def test_a_set_restore_config_is_validated_as_the_restore_profile_and_the_live_one_is_not(self):
        restore = self.set_restore_config()
        self.assertEqual(self.main(), release.EXIT_OK)
        calls = self.validator_calls()
        self.assertEqual([argv[3] for argv, _ in calls], [str(self.pending_config), str(restore)])
        self.assertNotIn('LIWAN_RESTORE_ROLE', calls[0][1])
        self.assertEqual(calls[1][1]['LIWAN_RESTORE_ROLE'], '1')

    def test_an_unset_restore_config_is_skipped(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual([argv[3] for argv, _ in self.validator_calls()], [str(self.pending_config)])

    def test_a_valid_odoo_config_is_checked_once_by_the_candidates_validator_with_the_hosts_path(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        checks = [argv for argv in self.runner.calls if 'deploy/shared/validate_odoo_config.py' in ' '.join(argv)]
        self.assertEqual(len(checks), 1)
        self.assertEqual(checks[0][:2], ['python3', '-B'])
        self.assertTrue(checks[0][2].endswith(f'{NEW}/deploy/shared/validate_odoo_config.py'))
        self.assertEqual(checks[0][3], str(self.pending_config))

    # --- the candidate's compose files, rendered before the stop ------------------------------------------------
    def test_a_required_key_missing_from_the_shared_env_is_refused_in_prepare_with_nothing_stopped(self):
        self.missing_required = 'LIWAN_CONTROL_EDGE_NETWORK'
        self.assert_refused_before_anything_stops('does not satisfy the compose files of')  # the real Runner logs the tail naming the key
        self.assertFalse((self.state / 'candidate.env').exists())
        self.assertEqual(self.sql, [])

    def test_a_healthy_candidate_render_uses_its_own_tag_silently_and_leaves_what_is_served_alone(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        projects = {argv[argv.index('-p') + 1] for argv, _ in self.candidate_renders}
        self.assertEqual(projects, {'liwan', release.CONTROL_PROJECT})
        for argv, env_text in self.candidate_renders:
            self.assertIn(f'LIWAN_IMAGE_TAG={NEW}', env_text)
            self.assertNotIn('--output', argv)  # nothing of the rendered stack is printed or logged
            self.assertNotIn('--format', argv)
            self.assertEqual(argv[-1], '--quiet')
        self.assertFalse((self.state / 'candidate.env').exists())
        self.assertEqual(self.served(), NEW)

    def test_a_shared_odoo_config_file_passes(self):
        self.assertEqual(self.main(), release.EXIT_OK)

    # --- the Odoo config the release renders -------------------------------------------------------------------
    def rendered_config(self):
        return stack_render.odoo_conf(read_env_file(self.root / 'shared.env'))

    def test_the_rendered_config_replaces_the_live_one_at_activation_with_its_owner_and_mode(self):
        self.odoo_config.chmod(0o440)
        before = self.odoo_config.stat()
        self.assertEqual(self.main(), release.EXIT_OK)
        live = self.odoo_config.stat()
        self.assertEqual(self.odoo_config.read_text(), self.rendered_config())
        self.assertEqual((stat.S_IMODE(live.st_mode), live.st_uid, live.st_gid), (0o440, before.st_uid, before.st_gid))
        self.assertFalse(self.pending_config.exists())
        self.assertIn(release.RENDERED_MARKER, self.odoo_config.read_text())

    def test_the_live_config_is_not_touched_until_the_release_stops_and_activates(self):
        seen = []
        original = FakeRunner.answer

        def answer(runner, argv, stdin):
            if argv[:2] == ['docker', 'pull']:
                seen.append((self.odoo_config.read_text(), self.pending_config.exists()))
            return original(runner, argv, stdin)

        with mock.patch.object(FakeRunner, 'answer', answer):
            self.assertEqual(self.main(), release.EXIT_OK)
        self.assertTrue(seen)
        self.assertEqual({live for live, _ in seen}, {RENDERED + '[options]\n'})
        self.assertIn(True, [pending for _, pending in seen])

    def test_a_missing_live_config_is_refused_before_anything_stops(self):
        self.odoo_config.unlink()
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused odoo_config_missing')
        self.assertIn('A4.7', self.log_stream.getvalue())
        self.assertFalse(self.odoo_config.exists() or self.pending_config.exists())
        self.assertEqual(self.compose_stops(), [])
        self.assertEqual(self.worker_mutations(), [])
        self.assertEqual(self.served(), OLD)

    def test_an_adopted_hand_written_config_keeps_its_owner_group_and_mode_exactly(self):
        self.hand_written_config()
        self.odoo_config.chmod(0o440)
        before = self.odoo_config.stat()
        self.assertEqual(self.main(), release.EXIT_OK)
        after = self.odoo_config.stat()
        self.assertEqual((stat.S_IMODE(after.st_mode), after.st_uid, after.st_gid), (0o440, before.st_uid, before.st_gid))

    # --- each release renders its own stack ------------------------------------------------------------------
    def markers(self, *words):
        """The render marker each compose command ran on, for the commands that carry every word."""
        return [text.split()[1] for argv, text in self.runner.compose_files if all(word in argv for word in words)]

    def stub_old_and_new(self, **new_options):
        stub_renderer(self.paths.releases / OLD, 'old')
        self.candidate_stack = lambda checkout: stub_renderer(checkout, 'new', **new_options)

    def test_the_forward_run_renders_the_candidate_with_the_candidates_own_renderer(self):
        self.stub_old_and_new()
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertIn('new', self.markers('up'))
        self.assertEqual(set(self.markers('stop')), {'old'})  # the served release is stopped on its own render
        self.assertIn('marker = new', self.odoo_config.read_text())
        self.assertEqual({(name, os.path.realpath(path)) for name, _, path in self.runner.renders},
                         {(OLD, os.path.realpath(self.paths.releases / OLD)), (NEW, os.path.realpath(self.paths.releases / NEW))})
        for (_, argv, _), cwd in zip(self.runner.renders, [c for c in self.runner.cwds if c is not None]):
            self.assertEqual(argv[:5], ['python3', '-B', '-m', 'deploy.stack.render', 'bundle'])
            self.assertEqual(Path(argv[argv.index('--out') + 1]).parent, self.state / 'stack')
            self.assertEqual(stat.S_IMODE(Path(argv[argv.index('--out') + 1]).stat().st_mode), 0o700)

    def test_a_rollback_stops_on_the_failed_release_render_and_starts_on_the_previous_ones_with_its_own_odoo_conf(self):
        self.stub_old_and_new()
        self.odoo_config.write_text('[options]\nmarker = new\n')  # hand-written, and saying what the candidate renders
        self.odoo_config.chmod(0o440)
        before = self.odoo_config.stat()
        self.fail_health = True
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back health_check_failed')
        self.assertIn('new', self.markers('stop'))  # the failed release is stopped by its own code
        self.assertEqual(self.markers('up')[-1], 'old')
        after = self.odoo_config.stat()
        self.assertIn('marker = old', self.odoo_config.read_text())
        self.assertEqual((stat.S_IMODE(after.st_mode), after.st_uid, after.st_gid), (0o440, before.st_uid, before.st_gid))
        self.assertFalse(self.pending_config.exists())

    def future_candidate(self, checkout):
        """The real renderer and template with one more toggle of its own, which the served renderer has never heard of."""
        render = checkout / 'deploy/stack/render.py'
        text = render.read_text()
        self.assertIn("{'LIWAN_STACK_COMMERCIAL_EDGE', 'LIWAN_STACK_DB_HOST_LINK'}", text)
        render.write_text(text.replace("{'LIWAN_STACK_COMMERCIAL_EDGE', 'LIWAN_STACK_DB_HOST_LINK'}",
                                       "{'LIWAN_STACK_COMMERCIAL_EDGE', 'LIWAN_STACK_DB_HOST_LINK', 'LIWAN_STACK_FUTURE'}"))
        compose = checkout / 'deploy/stack/compose.yml'
        compose.write_text(compose.read_text() + '# @if LIWAN_STACK_FUTURE\n# future-block\n# @endif\n')

    def test_a_toggle_only_the_candidate_uses_is_ignored_by_the_served_renderer_and_the_release_commits(self):
        (self.root / 'shared.env').write_text((self.root / 'shared.env').read_text() + 'LIWAN_STACK_FUTURE=true\n')
        self.candidate_stack = self.future_candidate
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.result(), f'committed {NEW}')
        self.assertNotIn('future-block', (self.state / 'stack' / OLD / 'compose.yml').read_text())  # the served one ignored it
        self.assertIn('future-block', (self.state / 'stack' / NEW / 'compose.yml').read_text())  # the candidate rendered with it

    def test_a_candidate_whose_new_toggle_the_env_lacks_is_refused_before_anything_stops_naming_it(self):
        self.candidate_stack = self.future_candidate
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused invalid_shared_env')
        self.assertIn('LIWAN_STACK_FUTURE is missing', self.log_stream.getvalue())
        self.assertEqual(self.compose_stops(), [])
        self.assertEqual(self.served(), OLD)

    def test_a_candidate_renderer_that_refuses_the_env_values_is_refused_before_anything_stops_naming_keys_only(self):
        stub_renderer(self.paths.releases / OLD, 'old')
        self.candidate_stack = lambda checkout: stub_renderer(checkout, 'new', require='LIWAN_STACK_NEEDED')
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused invalid_shared_env')
        self.assertIn('LIWAN_STACK_NEEDED', self.log_stream.getvalue())
        self.assertNotIn(SECRET, self.log_stream.getvalue())
        self.assertEqual(self.compose_stops(), [])
        self.assertEqual(self.served(), OLD)

    def test_a_pre_stack_served_release_is_refused_before_anything_stops_is_pulled_or_recorded(self):
        shutil.rmtree(self.paths.releases / OLD / 'deploy/stack')
        seed_pre_stack(self.paths.releases / OLD)
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused previous_not_stack')
        self.assertIn('Pre-stack cutover', self.log_stream.getvalue())
        self.assertEqual(self.compose_stops(), [])
        self.assertEqual([call for call in self.runner.calls if call[:2] == ['docker', 'pull'] and 'liwan-release' not in call[-1]], [])  # only the release document's image
        self.assertEqual(self.worker_mutations(), [])
        self.assertFalse((self.state / 'run.json').exists() or (self.state / 'halted.json').exists())
        self.assertEqual(self.served(), OLD)

    def test_a_candidate_without_a_renderer_is_refused_before_anything_stops(self):
        self.candidate_stack = lambda checkout: (checkout / 'deploy/stack/render.py').unlink()
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused candidate_not_stack')
        self.assertEqual(self.compose_stops(), [])
        self.assertEqual(self.served(), OLD)

    def test_a_stack_contract_the_command_does_not_read_is_refused_before_anything_stops(self):
        for name, options in (('newer contract', {'contract': 2}), ('no manifest', {'manifest_name': 'other.json'})):
            with self.subTest(name):
                self.stub_old_and_new(**options)
                self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused stack_contract_mismatch')
                self.assertEqual(self.compose_stops(), [])
                self.assertEqual(self.worker_mutations(), [])
                self.assertEqual(self.served(), OLD)
                shutil.rmtree(self.paths.releases / NEW, ignore_errors=True)

    def test_a_rollback_over_a_hand_written_live_config_still_starts_the_previous_release(self):
        stub_renderer(self.paths.releases / OLD, 'old')
        self.candidate_stack = lambda checkout: stub_renderer(checkout, 'new')
        self.odoo_config.write_text('[options]\nmarker = new\n')  # adopted at prepare because it says what the candidate renders
        self.fail_health = True
        original = release.Releaser.prepare_odoo_config
        calls = []

        def spy(releaser, checkout, check_drift=True):
            calls.append((checkout.name, check_drift))
            if not check_drift:  # the failed release's config is on disk, but a hand edit after activation must not block it
                self.odoo_config.write_text('[options]\nmarker = edited-by-hand\n')
            return original(releaser, checkout, check_drift)

        with mock.patch.object(release.Releaser, 'prepare_odoo_config', spy):
            self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back health_check_failed')
        self.assertEqual(calls, [(NEW, True), (OLD, False)])
        self.assertIn('marker = old', self.odoo_config.read_text())
        self.assertEqual(self.markers('up')[-1], 'old')

    def test_a_halted_rollback_resumed_renders_the_previous_release_again_without_stale_files(self):
        stub_renderer(self.paths.releases / OLD, 'old')
        self.test_rollback_that_fails_halts_and_keeps_maintenance()
        stale = self.state / 'stack' / OLD / 'stale.txt'
        stale.parent.mkdir(parents=True, exist_ok=True)
        stale.write_text('left by the failed attempt')
        self.runner.answer = FakeRunner.answer.__get__(self.runner)
        self.runner.compose_files.clear()
        self.assertEqual(self.main('rollback', '--environment', 'staging'), release.EXIT_FAILED)
        self.assertFalse(stale.exists())
        self.assertEqual(set(self.markers('up')), {'old'})
        self.assertIn('marker = old', self.odoo_config.read_text())
        self.assertEqual(sorted(path.name for path in (self.state / 'stack' / OLD).iterdir()),
                         ['compose.yml', 'odoo.conf', 'sizing.env', 'stack.json'])

    def test_a_missing_classification_directory_is_refused_before_anything_stops(self):
        (self.root / 'control-state/classifications').rmdir()
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused classification_dir_missing')
        self.assertIn('classifications', self.log_stream.getvalue())
        self.assertEqual(self.compose_stops(), [])
        self.assertEqual(self.worker_mutations(), [])
        self.assertEqual(self.served(), OLD)

    def hand_written_config(self, **changes):
        options = release.Releaser.config_options(self.rendered_config())
        options.update(changes)
        self.odoo_config.write_text('[options]\n' + ''.join(f'{name} = {value}\n' for name, value in options.items()))

    def test_a_hand_written_config_that_differs_from_the_render_is_refused_by_key_name_only(self):
        self.hand_written_config(workers='2', limit_memory_hard='1', db_password='a-different-secret-never-logged')
        before = self.odoo_config.read_text()
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused odoo_config_drift')
        log = self.log_stream.getvalue()
        self.assertIn('db_password, limit_memory_hard, workers', log)
        self.assertIn('db_password', log)  # a secret that differs is reported by name
        self.assertNotIn('a-different-secret-never-logged', log)
        self.assertNotIn(SECRET, log)
        self.assertEqual(self.odoo_config.read_text(), before)
        self.assertFalse(self.pending_config.exists())
        self.assertEqual(self.compose_stops(), [])
        self.assertEqual(self.worker_mutations(), [])
        self.assertEqual(self.served(), OLD)

    def test_a_hand_written_config_missing_a_key_or_carrying_an_extra_one_is_drift(self):
        for name, text in (('missing', ''.join(line for line in self.rendered_config().splitlines(True) if not line.startswith('workers'))),
                           ('extra', self.rendered_config() + 'db_name = a_tenant\n')):
            with self.subTest(name):
                self.odoo_config.write_text(text.replace(release.RENDERED_MARKER, ';'))
                self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused odoo_config_drift')

    def test_a_changed_secret_is_drift_reported_by_name_and_never_by_value(self):
        for key in ('db_password', 'admin_passwd'):
            with self.subTest(key):
                self.hand_written_config(**{key: 'a-different-secret-never-logged'})
                self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused odoo_config_drift')
                log = self.log_stream.getvalue()
                self.assertIn(key, log)
                self.assertNotIn('a-different-secret-never-logged', log)
                self.assertNotIn(SECRET, log)

    def test_a_hand_written_config_that_says_what_the_render_says_is_adopted(self):
        self.hand_written_config()
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.odoo_config.read_text(), self.rendered_config())

    def test_a_missing_secret_for_the_config_is_refused_before_anything_stops(self):
        shared = self.root / 'shared.env'
        shared.write_text(shared.read_text().replace('LIWAN_ODOO_ADMIN_PASSWD=$pbkdf2-sha512$1$c2FsdA$aGFzaA\n', ''))
        self.assert_refused_before_anything_stops('LIWAN_ODOO_ADMIN_PASSWD')

    def test_a_resumed_activation_finds_no_pending_config_and_keeps_the_live_one(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        rendered = self.odoo_config.read_text()
        releaser = release.Releaser('staging', release.load_config(self.paths, 'staging'), self.paths, self.runner,
                                    lambda *_: None, self.environ, self.machine)
        releaser.adopt_odoo_config()
        self.assertEqual(self.odoo_config.read_text(), rendered)

    # --- the stack definition the release renders ----------------------------------------------------------------
    def test_every_compose_command_runs_the_rendered_stack_from_the_checkouts_deploy_directory(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        stack = [call for call in self.runner.calls if call[:2] == ['docker', 'compose'] and '--project-directory' in call
                 and call[call.index('-p') + 1] == 'liwan']
        self.assertTrue(stack)
        for call in stack:
            self.assertIn(os.path.realpath(call[call.index('--project-directory') + 1]),
                          [os.path.realpath(self.paths.releases / name / 'deploy') for name in (OLD, NEW)])
            compose = Path(call[call.index('-f') + 1])
            self.assertEqual(compose.parent.parent, self.state / 'stack')
            self.assertIn(compose.parent.name, (OLD, NEW))
            files = [call[index + 1] for index, word in enumerate(call) if word == '--env-file']
            self.assertEqual([Path(files[0]), files[1], Path(files[2]).name in ('release.env', 'candidate.env', 'previous.env')],
                             [compose.parent / 'sizing.env', str(self.root / 'shared.env'), True])
        self.assertFalse([call for call in self.runner.calls if call[:2] == ['docker', 'compose'] and '-f' in call
                          and call[call.index('-f') + 1].endswith('.yml') and 'docker-compose' in call[call.index('-f') + 1]])

    def test_the_toggles_of_the_shared_env_select_the_rendered_blocks(self):
        shared = self.root / 'shared.env'
        text = shared.read_text()
        for value, present in (('true', True), ('false', False)):
            with self.subTest(db_host_link=value):
                shared.write_text(text.replace('LIWAN_STACK_DB_HOST_LINK=true', f'LIWAN_STACK_DB_HOST_LINK={value}'))
                releaser = release.Releaser('staging', release.load_config(self.paths, 'staging'), self.paths, self.runner,
                                            lambda *_: None, self.environ, self.machine)
                releaser.state.mkdir(parents=True, exist_ok=True)
                releaser.compose(self.paths.releases / OLD)
                self.assertEqual('liwan-dbhost' in (self.state / 'stack' / OLD / 'compose.yml').read_text(), present)

    def test_a_shared_env_without_a_toggle_or_with_a_misspelled_one_is_refused_before_anything_stops(self):
        shared = self.root / 'shared.env'
        text = shared.read_text()
        for name, changed in (('missing', text.replace('LIWAN_STACK_DB_HOST_LINK=true\n', '')),
                              ('misspelled', text.replace('LIWAN_STACK_DB_HOST_LINK=true', 'LIWAN_STACK_DB_HOST_LNK=true')),
                              ('not a boolean', text.replace('LIWAN_STACK_DB_HOST_LINK=true', 'LIWAN_STACK_DB_HOST_LINK=yes'))):
            with self.subTest(name):
                shared.write_text(changed)
                self.assert_refused_before_anything_stops('cannot render the stack')

    def test_the_release_starts_named_services_so_the_tenant_storage_profile_never_comes_up(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        ups = [call for call in self.runner.calls if call[:2] == ['docker', 'compose'] and 'up' in call]
        self.assertTrue(ups)
        for call in ups:
            self.assertIn(call[-1], ('db', 'guard', 'control-db') + release.APP_SERVICES + (release.PROXY_SERVICE,) + release.CONTROL_SERVICES)
            self.assertNotIn('tenant-storage', ' '.join(call))
            self.assertNotIn('--profile', call)
        self.assertNotIn('tenant-storage', release.APP_SERVICES + release.CONTROL_SERVICES + (release.PROXY_SERVICE, release.EDGE_SERVICE))

    def test_only_a_root_owned_file_without_group_or_other_read_is_unreadable_by_the_worker(self):
        def info(uid, mode):
            return os.stat_result((0o100000 | mode, 0, 0, 1, uid, 0, 0, 0, 0, 0))
        self.assertTrue(release.unreadable_by_worker(info(0, 0o600)))
        self.assertFalse(release.unreadable_by_worker(info(0, 0o640)))
        self.assertFalse(release.unreadable_by_worker(info(0, 0o644)))
        self.assertFalse(release.unreadable_by_worker(info(990, 0o600)))

    def test_a_shared_env_is_unsafe_when_owned_outside_the_trust_set_or_writable_by_it(self):
        def info(uid, mode, gid=0):
            return os.stat_result((0o100000 | mode, 0, 0, 1, uid, gid, 0, 0, 0, 0))
        owners = {0, 990}
        self.assertFalse(unsafe_shared_file(info(0, 0o600), owners))
        self.assertFalse(unsafe_shared_file(info(0, 0o640, gid=999), owners, {0, 999}))  # A4.1: 640 root:docker
        self.assertFalse(unsafe_shared_file(info(990, 0o600), owners))
        self.assertTrue(unsafe_shared_file(info(0, 0o640, gid=1000), owners, {0, 999}))
        self.assertTrue(unsafe_shared_file(info(0, 0o660), owners, {0, 999}))
        self.assertTrue(unsafe_shared_file(info(0, 0o664), owners, {0, 999}))
        self.assertTrue(unsafe_shared_file(info(0, 0o644), owners, {0, 999}))
        self.assertTrue(unsafe_shared_file(info(1000, 0o600), owners, {0, 999}))

    def test_the_temporary_file_is_removed_when_the_owner_cannot_be_applied(self):
        with mock.patch.object(release.os, 'chown', side_effect=PermissionError('chown')):
            self.assertNotEqual(self.main(), release.EXIT_OK)
        self.assertFalse((self.root / 'shared.compose.json.tmp').exists())

    def test_a_rollback_renders_the_file_of_the_restored_release(self):
        self.fail_health = True
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.shared_compose(), OLD)  # the worker's view and the restored stack agree

    def test_a_failed_render_during_rollback_keeps_both_fences_closed(self):
        self.fail_health, self.fail_restore_render = True, True
        self.assertEqual(self.main(), release.EXIT_ROLLBACK_FAILED)
        self.assertEqual(self.result(), 'halted shared_compose_render_failed')
        self.assertTrue((self.state / 'halted.json').exists())
        self.assertNotIn('proxy', self.runner.reachable)
        self.assertTrue(self.pool.marker.exists())
        self.assertFalse(self.permit.exists())
        self.assertNotIn(['systemctl', 'start', release.SHARED_WORKER_UNIT], self.runner.calls)
        self.assertEqual(self.paths.current.resolve(), (self.paths.releases / OLD).resolve())
        self.assertFalse((self.root / 'shared.compose.json').exists())  # the failed release's render is gone: the worker fails closed

    def test_a_rollback_after_a_failed_restore_render_renders_the_file_and_starts_the_worker(self):
        self.fail_health, self.fail_restore_render = True, True
        self.assertEqual(self.main(), release.EXIT_ROLLBACK_FAILED)
        self.assertFalse((self.root / 'shared.compose.json').exists())
        self.fail_restore_render = False
        self.assertEqual(self.main('rollback', '--environment', 'staging'), release.EXIT_FAILED)
        self.assertEqual(self.shared_compose(), OLD)
        self.assertIn(['systemctl', 'start', release.SHARED_WORKER_UNIT], self.runner.calls)

    def capture_ports(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        return [call[call.index('--pg-port') + 1] for call in self.commands('capture')]

    def test_the_backup_uses_the_database_ports_the_overlays_default_to(self):
        self.assertEqual(self.capture_ports(), ['15433', '15432'])

    def test_the_backup_uses_the_database_ports_of_the_shared_env_file(self):
        shared = self.root / 'shared.env'
        shared.write_text(shared.read_text() + 'LIWAN_DB_HOST_PORT=25433\nLIWAN_CONTROL_DB_HOST_PORT=25432\n')
        self.assertEqual(self.capture_ports(), ['25433', '25432'])

    def test_current_that_points_nowhere_is_refused_before_anything_changes(self):
        shutil.rmtree(self.paths.releases / OLD)
        for command in ('run', 'rollback'):
            self.runner.calls.clear()
            self.assertEqual(self.main(command, '--environment', 'staging'), release.EXIT_REFUSED)
            self.assertEqual(self.result(), 'refused current_dangling')
            self.assertFalse(self.commands('docker') or self.commands('git') or self.worker_mutations())
        self.assertTrue(self.paths.current.is_symlink())

    def test_current_that_is_a_directory_is_refused_before_anything_changes(self):
        self.paths.current.unlink()
        self.paths.current.mkdir()
        for command in ('run', 'rollback'):
            self.runner.calls.clear()
            self.assertEqual(self.main(command, '--environment', 'staging'), release.EXIT_REFUSED)
            self.assertEqual(self.result(), 'refused current_not_symlink')
            self.assertFalse(self.commands('docker') or self.commands('git') or self.worker_mutations())
        self.assertTrue(self.paths.current.is_dir() and not self.paths.current.is_symlink())

    # --- database roles ---------------------------------------------------------------------------------------
    def psql_users(self):
        return {call[call.index('-U') + 1] for call in self.runner.calls if 'psql' in call and '-U' in call
                and 'control-db' not in call}

    def image_pulls(self):
        return [call for call in self.commands('pull') if 'liwan-release' not in call[-1]]  # the release document's own pull is not an image

    def assertion_runs(self):
        return [call for call, stdin in zip(self.runner.calls, self.runner.stdins)
                if 'psql' in call and stdin and 'privileged_or_missing_role' in stdin]

    def test_tooling_sql_and_the_dump_run_as_the_admin_role_and_the_grantee_is_the_runtime_role(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.psql_users(), {'postgres'})
        dumps = [call for call in self.commands('capture') if '--tenant' in call]  # the tenant dumps, not a control copy
        self.assertEqual({call[call.index('--pg-user') + 1] for call in dumps}, {'postgres'})
        self.assertEqual(len(dumps), len(self.tenant_names))

    def test_the_rollback_regrants_the_runtime_role_and_issues_no_tenant_database_admin_session(self):
        self.fail_upgrade_of = 'tenant_one'
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertTrue(any('GRANT CONNECT ON DATABASE "tenant_one" TO "odoo"' in sql for sql in self.sql))
        self.assertFalse(any('ON SCHEMA' in sql for sql in self.sql))  # the snapshot copy already carries the schema ACL
        psql_calls = [(call, stdin) for call, stdin in zip(self.runner.calls, self.runner.stdins, strict=True)
                     if 'psql' in call and not call[0].endswith(release.ENSURE_ROLES_SCRIPT)]
        # Admission and restored-build compatibility inspect liwan_control. Only these exact read-only probes
        # are exceptions; every administrative statement, including rollback, still targets postgres.
        schema_probe = """BEGIN READ ONLY;
-- FOUNDING_UPGRADE_SCHEMA
SELECT CASE WHEN NOT EXISTS (
 SELECT 1 FROM pg_catalog.pg_attribute WHERE attrelid=to_regclass('public.shared_onboardings')
 AND attname='founding_sha256' AND NOT attisdropped
) THEN 'absent' WHEN to_regclass('public.billing_source_founding_executions') IS NULL
 THEN 'legacy' ELSE 'tracked' END;
COMMIT;
"""
        restart_probe = """-- CONTROL_RESTART_SCHEMA
BEGIN READ ONLY;
SET LOCAL statement_timeout = '10s';
SET LOCAL lock_timeout = '5s';
SELECT version FROM public.schema_migrations ORDER BY version LIMIT 1000;
ROLLBACK;
"""
        checkout = (self.paths.releases / OLD).resolve()
        probe_command = ['docker', 'compose', '-p', 'liwan-control',
                         '-f', str(checkout / 'deploy/control-plane/compose.production.yml'),
                         '-f', str(checkout / 'deploy/control-plane/compose.host-link.yml'),
                         '--env-file', str(self.root / 'shared.env'), '--env-file', str(self.state / 'release.env'),
                         'exec', '-T', 'control-db', 'psql', '-U', 'liwan_control',
                         '-d', 'liwan_control', '-v', 'ON_ERROR_STOP=1', '-At', '-f', '-', '-q']
        administrative, probes = [], []
        for call, stdin in psql_calls:
            if call[call.index('-d') + 1] == 'liwan_control':
                self.assertIn(stdin, (schema_probe, demo_state.STAGING_TRIAL_INVENTORY_SQL, restart_probe))
                if stdin == demo_state.STAGING_TRIAL_INVENTORY_SQL:
                    candidate_probe = [word.replace(str(checkout), str((self.paths.releases / NEW).resolve()))
                                       for word in probe_command]
                    self.assertIn(call, (probe_command, candidate_probe))
                elif stdin == restart_probe:
                    # Recovery addresses the immutable previous checkout, not the resolved current symlink.
                    restart_command = [word.replace(str(checkout), str(self.paths.releases / OLD))
                                       for word in probe_command]
                    self.assertEqual(call, restart_command)
                else:
                    self.assertEqual(call, probe_command)
                probes.append(call)
            else:
                self.assertEqual(call[call.index('-d') + 1], 'postgres')
                administrative.append(call)
        self.assertTrue(probes)
        self.assertTrue(administrative)

    def test_the_role_assertion_runs_before_the_capture_when_a_release_is_served(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        calls = self.runner.calls
        first_assertion = calls.index(self.assertion_runs()[0])
        self.assertLess(first_assertion, calls.index(self.commands('capture')[0]))
        self.assertEqual(len(self.assertion_runs()), 3)  # first in prepare, then in capture, again in the start step
        self.assertLess(first_assertion, calls.index(self.image_pulls()[0]))
        self.assertIn("'tenant_one'", self.runner.stdins[first_assertion])
        self.assertLess(first_assertion, calls.index(self.compose_stops()[0]))

    def test_a_rejected_runtime_role_is_refused_before_anything_stops_and_the_served_release_is_untouched(self):
        self.runtime_role_violation = True
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused runtime_role_rejected')
        self.assertEqual(self.served(), OLD)
        self.assertEqual(self.compose_stops(), [])
        self.assertEqual(self.commands('capture'), [])
        self.assertEqual(self.commands('-u'), [])
        self.assertFalse(self.pool.marker.exists())
        self.assertEqual(self.alert_events(), ['deploy_failed'])
        self.assertEqual(len(self.assertion_runs()), 1)
        self.assertEqual(os.readlink(self.paths.current), str(self.paths.releases / OLD))

    def assertion_statements(self):
        return [stdin for call, stdin in zip(self.runner.calls, self.runner.stdins)
                if 'psql' in call and stdin and 'privileged_or_missing_role' in stdin]

    def test_the_prepare_step_asserts_the_owner_rule_and_the_capture_adds_the_binding_rule(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        prepare, capture, start = self.assertion_statements()
        self.assertNotIn('unbound_database_granted', prepare)  # the worker still runs: a tenant being provisioned holds CONNECT first
        for reason in ('privileged_or_missing_role', 'database_owner_rejected', 'database_create_granted'):
            self.assertIn(reason, prepare)
        self.assertIn('unbound_database_granted', capture)
        self.assertIn('unbound_database_granted', start)

    def test_a_database_the_registry_does_not_bind_is_refused_at_the_capture_after_the_worker_drained_and_is_named(self):
        self.stray_databases = {'cap_tpl'}
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused runtime_role_rejected')
        self.assertIn('unbound_database_granted: cap_tpl', self.log_stream.getvalue())
        self.assertEqual(self.served(), OLD)
        self.assertEqual(self.commands('capture'), [])
        self.assertEqual(self.commands('-u'), [])
        self.assertEqual(len(self.assertion_runs()), 2)  # prepare passed, the capture refused
        self.assertTrue(self.permit.exists())  # only the worker was stopped, and it is permitted again
        self.assertEqual(json.loads((self.state / 'failed.json').read_text())['reason'], 'runtime_role_rejected')
        self.assertFalse(self.pool.marker.exists())

    def test_a_tenant_being_provisioned_while_the_release_prepares_does_not_refuse_it(self):
        self.stray_databases = {'tenant_new'}  # cloned and granted CONNECT, its registry entry not published yet

        def published(argv, stdin):
            if 'pull' in argv:  # the prepare step has passed; the worker drains and finishes the tenant before the inventory
                self.retired_names = ['tenant_new']
        self.on_command = published
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.served(), NEW)
        self.assertFalse((self.state / 'failed.json').exists())

    def test_every_check_of_the_role_gets_the_databases_the_registry_binds_retired_tenants_included(self):
        self.two_tenants()
        self.retired_names = ['tenant_gone']
        self.stray_databases = {'tenant_gone'}  # granted, not live: only the registry's retired entry keeps it from being stray
        self.assertEqual(self.main(), release.EXIT_OK)
        runs = [stdin for call, stdin in zip(self.runner.calls, self.runner.stdins)
                if 'psql' in call and stdin and 'privileged_or_missing_role' in stdin]
        self.assertGreaterEqual(len(runs), 3)  # prepare, capture, and a start step for each database start
        for stdin in runs:
            self.assertIn("ARRAY['tenant_gone', 'tenant_one', 'tenant_two']", stdin)

    def test_the_bound_databases_are_read_with_the_candidates_own_resolver(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        reads = [call for call in self.runner.calls if call[0] == 'node' and '--databases' in call]
        self.assertTrue(reads)
        self.assertTrue(all(str(self.paths.releases / NEW) in call[1] for call in reads))

    def test_an_invalid_bound_database_name_is_refused_before_anything_stops(self):
        self.retired_names = ['Not-A-Database']
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused invalid_tenant_registry')
        self.assertEqual(self.compose_stops(), [])

    def test_an_old_volume_without_the_admin_role_is_refused_before_any_pull_and_once_per_candidate(self):
        self.admin_role_missing = True  # every `-U postgres` session fails, not only the role assertion
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused runtime_role_rejected')
        self.assertEqual(self.image_pulls(), [])
        self.assertEqual(self.compose_stops(), [])
        self.assertEqual(self.served(), OLD)
        self.assertEqual(self.alert_events(), ['deploy_failed'])
        queries = len(self.commands('psql'))
        # The next scheduled run does not pull, query or alert again until the candidate changes or `rollback` clears it.
        self.assertEqual(self.main(), release.EXIT_HALTED)
        self.assertIn('failed before (runtime_role_rejected)', self.result())
        self.assertEqual(self.image_pulls(), [])
        self.assertEqual(self.alert_events(), ['deploy_failed'])
        self.assertEqual(len(self.commands('psql')), queries)

    def test_a_failed_role_check_that_names_no_role_problem_is_retried_and_never_recorded(self):
        self.db_restarting = True  # the db container restarts while `prepare` asks the role question
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back runtime_role_check_failed')
        self.assertFalse((self.state / 'failed.json').exists())
        self.assertEqual(self.served(), OLD)
        self.assertEqual(self.compose_stops(), [])
        self.db_restarting = False  # the next scheduled run goes through
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.served(), NEW)

    def test_a_role_problem_in_the_output_is_recorded_once_per_candidate(self):
        self.runtime_role_violation = True
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertTrue((self.state / 'failed.json').exists())

    def test_a_wrong_admin_password_is_refused_and_recorded_once_per_candidate(self):
        self.admin_password_wrong = True  # DB_ADMIN_PASSWORD does not match the password of the volume's admin role
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused runtime_role_rejected')
        self.assertTrue((self.state / 'failed.json').exists())
        self.assertEqual(self.served(), OLD)
        self.assertEqual(self.compose_stops(), [])
        self.assertEqual(self.main(), release.EXIT_HALTED)

    def test_a_transient_connection_failure_is_retried_and_never_recorded(self):
        self.db_unreachable = True  # the server is not accepting connections yet, which says nothing about the volume
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back runtime_role_check_failed')
        self.assertFalse((self.state / 'failed.json').exists())
        self.assertEqual(self.served(), OLD)
        self.db_unreachable = False  # the next scheduled run goes through
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.served(), NEW)

    def test_the_role_check_separates_volume_problems_from_connection_problems(self):
        for output in ('FATAL: role "postgres" does not exist',
                       'psql: error: connection to server at "127.0.0.1", port 15433 failed: FATAL:  password '
                       'authentication failed for user "postgres"',
                       'FATAL:  role "postgres" is not permitted to log in',
                       'ERROR:  privileged_or_missing_role'):
            with self.subTest(output=output):
                self.assertTrue(release.runtime_role_failure_output(output))
        for output in ('Error response from daemon: Container abc is restarting, wait until the container is running',
                       'psql: error: connection to server at "127.0.0.1", port 15433 failed: Connection refused',
                       'psql: error: FATAL:  the database system is starting up',
                       'psql: error: could not connect to server: No such file or directory'):
            with self.subTest(output=output):
                self.assertFalse(release.runtime_role_failure_output(output))

    def test_a_rejected_runtime_role_on_a_first_deploy_starts_no_application(self):
        self.first_deploy()
        self.runtime_role_violation = True
        self.assertNotEqual(self.main(), release.EXIT_OK)
        started = [call for call in self.runner.calls if 'up' in call and 'odoo' in call]
        self.assertEqual(started, [])
        self.assertEqual(len(self.assertion_runs()), 1)
        self.assertTrue(any('db' == call[-1] for call in self.runner.calls if 'up' in call))
        self.assertFalse((self.state / 'served.json').exists())

    # --- first deploy -------------------------------------------------------------------------------------------
    def first_deploy(self):
        (self.state / 'served.json').unlink()
        (self.state / 'release.env').unlink()
        self.registry_file.unlink()
        self.permit.unlink()
        self.reboot_worker()
        self.runner.reachable.clear()

    def test_first_deploy_applies_without_snapshots(self):
        self.first_deploy()
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.served(), NEW)
        self.assertFalse(self.compose_stops() or self.commands('capture'))
        # Staging bootstrap skips demo inventory/cleanup before admission; the runtime role assertion still runs.
        self.assertEqual(len(self.sql), 1)
        self.assertIn("RAISE EXCEPTION 'privileged_or_missing_role: %', offenders", self.sql[0])
        (migration,) = self.control_migrations()
        self.assertEqual(migration[-3:], ['-e', 'CONTROL_ALLOW_EMPTY_DATABASE=1', 'control-migrate'])
        (roles,) = self.role_calls  # no capture on a first deploy, so the roles are made once, before the migration that needs them
        self.assertLess(self.runner.calls.index(roles[0]), self.runner.calls.index(migration))

    def test_first_deploy_failure_stops_halts_and_stays_in_maintenance(self):
        self.first_deploy()
        self.fail_health = True
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'halted health_check_failed')
        self.assertTrue(self.compose_stops() and self.pool.marker.exists())
        self.assertEqual(self.alert_events(), ['deploy_failed'])
        self.assertFalse(self.permit.exists() or self.worker_running)
        self.assertEqual(self.main(), release.EXIT_HALTED)

    # --- prune ----------------------------------------------------------------------------------------------------
    def host_images(self):
        """A docker daemon that holds the images of the ancient release (by digest) and of the previous one."""
        daemon = FakeDocker()
        daemon.image(f'{REGISTRY}/liwan-odoo', '<none>', '1', '1')
        daemon.image('liwan-odoo', OLD, '2')
        daemon.attach(self.runner)
        return daemon

    def test_commit_prunes_everything_older_than_the_previous_release(self):
        daemon = self.host_images()
        (self.paths.releases / ANCIENT).mkdir()
        (self.paths.releases / f'{ANCIENT}.partial').mkdir()
        release.write_json(self.state / f'releases/{ANCIENT}.json', {'images': [f'{REGISTRY}/liwan-odoo@sha256:{"1" * 64}']})
        release.write_json(self.state / f'releases/{OLD}.json', {'images': [f'liwan-odoo:{OLD}']})
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertFalse((self.paths.releases / ANCIENT).exists() or (self.paths.releases / f'{ANCIENT}.partial').exists())
        self.assertFalse((self.state / f'releases/{ANCIENT}.json').exists())
        self.assertTrue((self.paths.releases / OLD).exists() and (self.paths.releases / NEW).exists())
        self.assertTrue((self.state / f'releases/{OLD}.json').exists() and (self.state / f'releases/{NEW}.json').exists())
        removed = [call for call in self.runner.calls if call[:3] == ['docker', 'image', 'rm']]
        self.assertEqual(removed, [['docker', 'image', 'rm', f'{REGISTRY}/liwan-odoo@sha256:{"1" * 64}']])
        self.assertEqual(daemon.references(), [f'liwan-odoo:{OLD}'])

    def test_the_record_of_an_old_release_stays_while_an_image_of_it_cannot_be_removed(self):
        daemon = self.host_images()
        daemon.fail['image-rm'] = (1, 'Error response from daemon: conflict: image is being used')
        (self.paths.releases / ANCIENT).mkdir()
        release.write_json(self.state / f'releases/{ANCIENT}.json', {'images': [f'{REGISTRY}/liwan-odoo@sha256:{"1" * 64}']})
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.result(), f'committed {NEW}')
        self.assertTrue((self.state / f'releases/{ANCIENT}.json').exists())
        self.assertFalse((self.paths.releases / ANCIENT).exists())
        self.assertIn(f'release record {ANCIENT} stays', self.log_stream.getvalue())
        self.assertIn(f'{REGISTRY}/liwan-odoo@sha256:{"1" * 64}', daemon.references())  # still there for the next release

    def test_a_release_folder_that_cannot_be_removed_never_fails_the_release(self):
        ancient = self.paths.releases / ANCIENT
        ancient.mkdir()
        real_rmtree = shutil.rmtree

        def refuse_the_ancient_folder(path, *args, **kwargs):
            if Path(path) == ancient:
                raise PermissionError(13, 'Permission denied', str(path))
            return real_rmtree(path, *args, **kwargs)

        with mock.patch.object(release.shutil, 'rmtree', side_effect=refuse_the_ancient_folder):
            self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.result(), f'committed {NEW}')
        self.assertTrue(ancient.exists())
        self.assertEqual(self.alerts, [])
        self.assertIn(f'release folder {ANCIENT} was not removed (PermissionError)', self.log_stream.getvalue())

    # --- tenant template ---------------------------------------------------------------------------------
    def template_call(self, action):
        return next(call for call in self.template_calls if call[3] == action)

    def test_the_tenant_template_is_built_by_the_candidate_after_the_open_and_before_the_worker_starts(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        build = self.template_call('build')
        self.assertEqual(build[:3], ['python3', '-B', str(self.paths.releases / NEW / release.TEMPLATE_SCRIPT)])
        self.assertEqual(build[4:], ['--project', 'liwan', '--compose-file', f'{self.root}/shared.compose.json',
                                     '--env-file', f'{self.root}/shared.env',
                                     '--classification-dir', f'{self.root}/control-state/classifications',
                                     '--modules', 'liwan_api,liwan_core'])
        modules = next(call for call in self.runner.calls if release.RELEASE_MODULES_SCRIPT in ' '.join(call))
        self.assertEqual(modules, ['python3', '-B', str(self.paths.releases / NEW / release.RELEASE_MODULES_SCRIPT),
                                   '--release-modules', '--root', str(self.paths.releases / NEW)])
        calls = self.runner.calls
        opened = next(i for i, call in enumerate(calls) if 'up' in call and call[-1] == 'guard')
        started = len(calls) - 1 - calls[::-1].index(['systemctl', 'start', release.SHARED_WORKER_UNIT])
        self.assertLess(opened, calls.index(build))
        self.assertLess(calls.index(build), started)
        self.assertEqual(self.runner.timeouts[calls.index(build)], release.TEMPLATE_BUILD_TIMEOUT_SECONDS)
        self.assertIn('tenant template: liwan_template_x built', self.log_stream.getvalue())

    def test_a_failed_tenant_template_build_never_fails_the_release(self):
        self.fail_template_build = True
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.result(), f'committed {NEW}')
        self.assertEqual(self.worker_started_after_served, [True])
        self.assertEqual(self.alerts, [])
        self.assertIn('tenant template: not built; the first provision builds it', self.log_stream.getvalue())

    def test_a_rolled_back_release_builds_and_prunes_no_tenant_template(self):
        self.fail_upgrade_of = 'tenant_one'
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.template_calls, [])

    def test_the_prune_keeps_the_templates_of_the_served_and_the_previous_release(self):
        FakeDocker().attach(self.runner).image('liwan-odoo', ANCIENT, '1')
        (self.paths.releases / ANCIENT).mkdir()
        release.write_json(self.state / f'releases/{ANCIENT}.json', {'images': [f'liwan-odoo:{ANCIENT}']})
        self.assertEqual(self.main(), release.EXIT_OK)
        prune = self.template_call('prune')
        self.assertEqual(prune[:3], ['python3', '-B', str(self.paths.releases / NEW / release.TEMPLATE_SCRIPT)])
        self.assertEqual(prune[-4:], ['--keep-tag', OLD, '--keep-tag', NEW])
        self.assertNotIn(ANCIENT, prune)
        # A template is named from its image, so the templates go while the images are still there.
        self.assertLess(self.runner.calls.index(prune), self.runner.calls.index(['docker', 'image', 'rm', f'liwan-odoo:{ANCIENT}']))
        self.assertIn('tenant template: liwan_template_y dropped', self.log_stream.getvalue())

    def test_a_failed_tenant_template_prune_never_fails_the_release(self):
        self.fail_template_prune = True
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.result(), f'committed {NEW}')
        self.assertIn('tenant templates were not pruned', self.log_stream.getvalue())

    # --- the 24-hour demos ---------------------------------------------------------------------------------
    DEMO, OTHER_DEMO = 'liwan_demo_0123456789ab', 'liwan_demo_fedcba987654'
    DEMO_SEALED = 'liwan_demo_template_' + 'a' * 16 + '_' + 'b' * 16
    DEMO_BUILD = DEMO_SEALED + '_build'
    # Not one of these is a live demo or a half-built demo template, however close the name is.
    DEMO_LOOKALIKES = (DEMO_SEALED, 'liwan_demo_manual', 'liwan_demo_0123456789abc', 'liwan_demo_0123456789AB', 'liwan_demo_template_manual_build')

    def demo_registry(self):
        return self.root / 'control-state/demo-registry/registry.json'

    def non_staging_maintenance(self):
        """Intentional destructive maintenance remains supported outside ordinary staging delivery."""
        self.environment = 'lab'
        self.write_config(self.root / 'shared.env', self.environment)
        self.plan = pools.plan({}, self.environment, self.paths.state_root)
        self.pool = self.plan.paths('default')
        self.state = self.pool.state
        self.serve(OLD)

    def make_demos(self, *names):
        """The databases with their filestores and classifications, and a registry that names them, as the worker leaves it."""
        targets = []
        for name in names:
            self.postgres.databases.add(name)
            (self.filestore(name) / 'ab').mkdir(parents=True)
            (self.filestore(name) / 'ab/file').write_text('demo')
            (self.root / f'control-state/classifications/{name}.json').write_text('{}')
            match = demo_state.DEMO_DATABASE.fullmatch(name)
            if match:
                targets.append({'host': f'demo-{match.group(1)}.example.test', 'tenantId': f'demo_{match.group(1)}', 'database': name,
                                'filestore': name, 'enabled': True, 'registryRevision': 1})
        self.demo_registry().parent.mkdir(exist_ok=True)
        self.demo_registry().write_text(json.dumps({'schemaVersion': 1, 'snapshotRevision': 5, 'targets': targets}))

    def assert_no_demo_left(self, *names):
        for name in names:
            self.assertNotIn(name, self.postgres.databases)
            self.assertFalse(self.filestore(name).exists())
            self.assertFalse((self.root / f'control-state/classifications/{name}.json').exists())
        self.assertEqual(self.demo_registry().read_text(), demo_state.EMPTY_SNAPSHOT)
        self.assertEqual(stat.S_IMODE(self.demo_registry().stat().st_mode), 0o644)

    def call_index(self, matches):
        return next(index for index, call in enumerate(self.runner.calls) if matches(call, self.runner.stdins[index] or ''))

    def test_a_host_without_demos_is_only_asked_for_them_and_nothing_else_happens(self):
        for registry in (None, demo_state.EMPTY_SNAPSHOT):
            with self.subTest(registry=registry):
                self.setUp()
                self.non_staging_maintenance()
                shutil.rmtree(self.demo_registry().parent)
                if registry is not None:
                    self.demo_registry().parent.mkdir()
                    self.demo_registry().write_text(registry)
                    before = self.demo_registry().stat()
                self.postgres.databases.update(self.DEMO_LOOKALIKES)
                self.assertEqual(self.main(), release.EXIT_OK)
                self.assertEqual(self.commands('demo-drain'), [])
                self.assertLessEqual(set(self.DEMO_LOOKALIKES), self.postgres.databases)
                self.assertFalse([sql for sql in self.sql if 'DROP DATABASE' in sql and 'liwan_demo_' in sql])
                self.assertNotIn('demo database', self.log_stream.getvalue())
                if registry is None:
                    self.assertFalse(self.demo_registry().parent.exists())
                else:
                    after = self.demo_registry().stat()
                    self.assertEqual((before.st_ino, before.st_mtime_ns), (after.st_ino, after.st_mtime_ns))

    def test_a_release_drops_every_live_demo_and_half_built_demo_template_before_the_inventory(self):
        self.non_staging_maintenance()
        self.make_demos(self.DEMO, self.OTHER_DEMO, self.DEMO_BUILD)
        pending = self.demo_registry().with_name('registry.json.pending')
        pending.touch()
        for name in self.DEMO_LOOKALIKES:
            self.postgres.databases.add(name)
            self.filestore(name).mkdir(exist_ok=True)  # one differs from the demo by case only, which some file systems fold
        self.filestore(self.DEMO + '.deleting-' + '0' * 8).mkdir()  # an interrupted removal by the effect
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.result(), f'committed {NEW}')
        self.assertFalse(pending.exists())
        self.assertFalse(self.filestore(self.DEMO + '.deleting-' + '0' * 8).exists())
        self.assert_no_demo_left(self.OTHER_DEMO, self.DEMO_BUILD)
        self.assertNotIn(self.DEMO, self.postgres.databases)
        self.assertLessEqual(set(self.DEMO_LOOKALIKES), self.postgres.databases)
        for name in (self.DEMO_SEALED, 'liwan_demo_manual', 'liwan_demo_0123456789abc', 'liwan_demo_template_manual_build', 'tenant_one'):
            self.assertTrue(self.filestore(name).is_dir(), name)
        (drain,) = self.commands('demo-drain')  # the served release's image: the control schema is still its own
        self.assertEqual(drain[:4], ['docker', 'compose', '-p', 'liwan-control'])
        self.assertEqual(drain[drain.index('-f') + 1], str((self.paths.releases / OLD).resolve() / 'deploy/control-plane/compose.production.yml'))
        self.assertEqual(drain[drain.index('--profile'):],
                         ['--profile', 'admin', 'run', '--rm', '--pull', 'never', '-T', 'control-admin', 'demo-drain',
                          '--reason', f'release {NEW}', '--operator', 'release'])
        self.assertEqual(self.runner.timeouts[self.runner.calls.index(drain)], release.DEMO_DRAIN_TIMEOUT_SECONDS)
        stopped = self.runner.calls.index(['systemctl', 'stop', release.SHARED_WORKER_UNIT])
        dropped = self.call_index(lambda call, sql: f'DROP DATABASE IF EXISTS "{self.DEMO}"' in sql)
        inventory = next(index for index, call in enumerate(self.runner.calls) if index > stopped and call[0] == 'node')
        self.assertLess(stopped, self.runner.calls.index(drain))
        self.assertLess(self.runner.calls.index(drain), dropped)
        self.assertLess(dropped, inventory)
        self.assertFalse([call for call in self.commands('capture') if 'liwan_demo_' in ' '.join(call)])  # never backed up
        self.assertNotIn('liwan_demo_', json.dumps(self.grace()))  # nor snapshotted or counted as a tenant

    def test_a_demo_drain_that_fails_is_logged_and_the_demos_still_go(self):
        self.non_staging_maintenance()
        self.make_demos(self.DEMO)
        self.fail_demo_drain = True
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assert_no_demo_left(self.DEMO)
        self.assertIn('demo sessions were not drained (exit 1)', self.log_stream.getvalue())

    def test_a_demo_that_cannot_be_dropped_ends_the_run_before_any_capture_and_the_worker_goes_back(self):
        self.non_staging_maintenance()
        self.make_demos(self.DEMO)
        self.undroppable = {self.DEMO}
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back demo_drop_failed')
        self.assertIn(f'the demo database {self.DEMO} could not be dropped', self.log_stream.getvalue())
        self.assertEqual((self.commands('capture'), self.compose_stops()), ([], []))
        self.assertTrue(self.filestore(self.DEMO).is_dir())  # the files of a database that is still there stay
        self.assertEqual(release.read_json(self.permit)['commit'], OLD)
        self.assertTrue(self.worker_running)

    def test_a_demo_registry_that_cannot_be_reset_never_stops_a_release_and_is_never_written_through(self):
        for planted in ('file', 'directory'):
            with self.subTest(link=planted):
                self.setUp()
                self.non_staging_maintenance()
                self.make_demos(self.DEMO)
                elsewhere = self.root / 'elsewhere'
                elsewhere.mkdir()
                victim = elsewhere / 'registry.json'
                victim.write_text('victim')
                if planted == 'file':
                    self.demo_registry().unlink()
                    self.demo_registry().symlink_to(victim)
                else:
                    shutil.rmtree(self.demo_registry().parent)
                    self.demo_registry().parent.symlink_to(elsewhere)
                self.assertEqual(self.main(), release.EXIT_OK)
                self.assertEqual((victim.read_text(), sorted(path.name for path in elsewhere.iterdir())), ('victim', ['registry.json']))
                self.assertNotIn(self.DEMO, self.postgres.databases)
                if planted == 'file':  # the link itself is replaced by the empty snapshot
                    self.assertFalse(self.demo_registry().is_symlink())
                    self.assert_no_demo_left(self.DEMO)
                else:
                    self.assertIn('demo-registry was not reset', self.log_stream.getvalue())

    def test_a_rollback_whose_database_service_is_down_starts_it_drops_the_demos_and_completes(self):
        self.interrupted('starting')
        self.make_demos(self.DEMO, self.DEMO_BUILD)
        self.database_down = True
        self.assertEqual(self.main('rollback', '--environment', 'staging'), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back operator_rollback')
        self.assertEqual(self.served(), OLD)
        self.assert_no_demo_left(self.DEMO, self.DEMO_BUILD)
        dropped = self.call_index(lambda call, sql: f'DROP DATABASE IF EXISTS "{self.DEMO}"' in sql)
        swapped = self.call_index(lambda call, sql: self.renames_served_database(sql))
        self.assertLess(dropped, swapped)
        self.assertTrue(self.worker_running)

    def test_a_rollback_that_cannot_drop_a_demo_halts_before_any_database_is_swapped(self):
        self.interrupted('starting')
        self.make_demos(self.DEMO)
        self.undroppable = {self.DEMO}
        self.assertEqual(self.main('rollback', '--environment', 'staging'), release.EXIT_ROLLBACK_FAILED)
        self.assertEqual(self.result(), 'halted demo_drop_failed')
        self.assertEqual(self.renames(), [])
        self.undroppable = set()
        self.assertEqual(self.main('rollback', '--environment', 'staging'), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back operator_rollback')
        self.assert_no_demo_left(self.DEMO)

    def test_a_resumed_rolled_back_run_drops_the_demos_its_worker_made_meanwhile(self):
        self.interrupted('starting')
        self.worker_ready = False  # the permit is written and the worker started, but it does not settle
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.phase_record()['phase'], 'rolled_back')
        self.make_demos(self.DEMO)
        self.database_down = self.worker_ready = True  # then the host rebooted
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back interrupted')
        self.assert_no_demo_left(self.DEMO)

    def test_an_incomplete_commit_whose_worker_made_a_demo_recovers_after_its_ingress_failed(self):
        self.non_staging_maintenance()
        self.serve(NEW)
        self.interrupted('cleanup')
        self.reboot_worker()
        self.runner.reachable.pop('guard')
        self.make_demos(self.DEMO)
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), f'incomplete {NEW} candidate_ingress_not_ready')
        self.assertIn(self.DEMO, self.postgres.databases)
        before = len(self.runner.calls)
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.result(), f'committed {NEW}')
        self.assert_no_demo_left(self.DEMO)
        dropped = self.call_index(lambda call, sql: f'DROP DATABASE IF EXISTS "{self.DEMO}"' in sql)
        self.assertIn(['systemctl', 'stop', release.SHARED_WORKER_UNIT], self.runner.calls[before:dropped])  # drained first

    EFFECT_UNIT, EFFECT_CONTAINER = 'liwan-effect@7-41.service', 'liwan-effect-demo-clone-0123456789ab'

    def committed_without_ingress(self, phase='committed'):
        """A committed release whose worker had its permit when the ingress failed: the marker is back and the next run resumes it."""
        self.fake_clock()
        self.serve(NEW)
        self.interrupted(phase)
        self.reboot_worker()
        self.runner.reachable.pop('guard')
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), f'incomplete {NEW} candidate_ingress_not_ready')

    def resume_committed(self, reason):
        """The resumed run commits although the drain failed for ``reason``. Returns its commands up to the start of the database
        and the seconds it had waited by then."""
        before, began, started = len(self.runner.calls), self.now, []

        def note_the_start(argv, _stdin):
            if 'up' in argv and argv[-1] == 'db' and not started:
                started.append((len(self.runner.calls), self.now - began))
        self.on_command = note_the_start
        self.assertEqual(self.main(), release.EXIT_OK)
        self.on_command = None
        self.assertEqual(self.result(), f'committed {NEW}')
        self.assertEqual(self.runner.tenant_request(), 200)
        self.assertIn(f'the worker was not proven drained ({reason})', self.log_stream.getvalue())
        index, waited = started[0]
        return self.runner.calls[before:index], waited

    def test_a_worker_that_cannot_be_proven_drained_never_keeps_a_committed_release_down(self):
        for phase in ('committed', 'cleanup'):
            for uncertain in ('leftover gate', 'worker result'):
                with self.subTest(phase=phase, uncertain=uncertain):
                    self.setUp()
                    self.committed_without_ingress(phase)
                    if uncertain == 'leftover gate':
                        (self.root / 'control-state/runtime-gate').touch()
                    else:
                        self.worker_result = 'exit-code'
                    earlier, waited = self.resume_committed('worker_drain_uncertain')
                    self.assertIn(['systemctl', 'stop', release.SHARED_WORKER_UNIT], earlier)
                    self.assertEqual(waited, 0)  # nothing runs any more, so nobody waits
                    self.assertNotIn('still there after', self.log_stream.getvalue())

    def test_a_committed_release_whose_drain_failed_waits_for_the_effects_that_still_end(self):
        self.committed_without_ingress()
        self.worker_result = 'exit-code'
        self.effect_units, self.effect_containers = [self.EFFECT_UNIT], ['liwan-odoo-1', self.EFFECT_CONTAINER]
        began = self.now

        def end_one_after_the_other():
            if self.now - began >= 20:
                self.effect_units = []
            if self.now - began >= 40:
                self.effect_containers = ['liwan-odoo-1']
        self.on_sleep = end_one_after_the_other
        earlier, waited = self.resume_committed('worker_drain_uncertain')
        self.assertEqual(waited, 40)
        self.assertGreater(len([call for call in earlier if call[:2] == ['systemctl', 'list-units']]), 2)
        self.assertNotIn('still there after', self.log_stream.getvalue())

    def test_a_committed_release_starts_after_the_bound_and_names_what_never_ended(self):
        for label, result, reason in (('failed worker', 'exit-code', 'worker_drain_uncertain'),
                                      ('effects outlive the drain', 'success', 'worker_drain_timed_out')):
            with self.subTest(label):
                self.setUp()
                self.committed_without_ingress()
                self.worker_result = result
                if result != 'success':
                    self.worker_state = 'deactivating'
                self.effect_units, self.effect_containers = [self.EFFECT_UNIT], ['liwan-odoo-1', self.EFFECT_CONTAINER]
                _, waited = self.resume_committed(reason)
                drained = release.WORKER_DRAIN_SECONDS if result == 'success' else 0
                self.assertEqual(waited - drained, release.UNPROVEN_DRAIN_WAIT_SECONDS)
                worker = [release.SHARED_WORKER_UNIT] if result != 'success' else []
                self.assertIn('still there after 90 seconds: ' + ', '.join([*worker, self.EFFECT_UNIT, self.EFFECT_CONTAINER]) + '\n',
                              self.log_stream.getvalue())

    def test_a_worker_whose_stop_times_out_is_waited_for_before_the_database_starts(self):
        self.committed_without_ingress()
        self.stop_times_out, self.worker_state = True, 'deactivating'
        began = self.now

        def stop_at_last():
            if self.now - began >= 30:
                self.worker_state = 'failed'
        self.on_sleep = stop_at_last
        _, waited = self.resume_committed('worker_drain_timed_out')
        self.assertEqual(waited, 30)
        self.assertNotIn('still there after', self.log_stream.getvalue())

    def resume_with_a_failing_listing(self, failure, logged):
        self.committed_without_ingress()
        self.worker_result, self.docker_ps_fails, self.effect_units = 'exit-code', failure, [self.EFFECT_UNIT]
        _, waited = self.resume_committed('worker_drain_uncertain')
        self.assertEqual(waited, release.UNPROVEN_DRAIN_WAIT_SECONDS)
        self.assertIn(f'what the worker left running could not be listed ({logged})', self.log_stream.getvalue())
        self.assertIn(f'still there after 90 seconds: {self.EFFECT_UNIT}, what could not be listed\n', self.log_stream.getvalue())

    def test_a_listing_that_fails_during_the_wait_is_logged_and_refuses_nothing(self):
        self.resume_with_a_failing_listing(True, 'docker exited 1')

    def test_a_listing_that_cannot_be_launched_is_logged_and_refuses_nothing(self):
        self.resume_with_a_failing_listing(OSError('fork failed'), 'fork failed')

    def test_a_live_demo_does_not_refuse_the_emergency_restore(self):
        self.committed()
        self.make_demos(self.DEMO, self.OTHER_DEMO)
        before = len(self.runner.calls)
        self.assertEqual(self.emergency(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back emergency_restore')
        self.assertEqual(self.served(), OLD)
        self.assert_no_demo_left(self.DEMO, self.OTHER_DEMO)
        (drain,) = [call for call in self.runner.calls[before:] if 'demo-drain' in call]  # the committed release migrated the control schema
        self.assertEqual(drain[drain.index('-f') + 1], str((self.paths.releases / NEW).resolve() / 'deploy/control-plane/compose.production.yml'))

    def test_the_emergency_restore_is_refused_when_a_demo_cannot_be_dropped_and_the_worker_goes_back(self):
        self.committed()
        self.make_demos(self.DEMO)
        self.undroppable = {self.DEMO}
        self.assertEqual(self.emergency(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'failed demo_drop_failed')
        self.assertEqual(self.served(), NEW)
        self.assertFalse((self.state / 'run.json').exists() or self.pool.marker.exists())
        self.assertEqual(release.read_json(self.permit)['commit'], NEW)
        self.assertTrue(self.worker_running)

    def test_the_demo_template_is_built_after_the_tenant_template_and_before_the_worker_starts(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        build, prune = self.demo_template_calls
        self.assertEqual(build, ['python3', '-B', str(self.paths.releases / NEW / release.DEMO_TEMPLATE_SCRIPT), 'build',
                                 '--project', 'liwan', '--compose-file', f'{self.root}/shared.compose.json',
                                 '--env-file', f'{self.root}/shared.env',
                                 '--classification-dir', f'{self.root}/control-state/classifications',
                                 '--modules', 'liwan_api,liwan_core'])
        calls = self.runner.calls
        started = len(calls) - 1 - calls[::-1].index(['systemctl', 'start', release.SHARED_WORKER_UNIT])
        self.assertLess(calls.index(self.template_call('build')), calls.index(build))
        self.assertLess(calls.index(build), started)
        self.assertGreater(self.runner.timeouts[calls.index(build)], demo_template.DEMO_BUILD_WORST_CASE_SECONDS)
        self.assertEqual(prune[2:4], [str(self.paths.releases / NEW / release.DEMO_TEMPLATE_SCRIPT), 'prune'])
        self.assertEqual(prune[-4:], ['--keep-tag', OLD, '--keep-tag', NEW])
        self.assertIn('demo template: liwan_demo_template_x built', self.log_stream.getvalue())
        self.assertIn('demo template: liwan_demo_template_y dropped', self.log_stream.getvalue())
        demo_template.parse_args(build[3:])  # the script accepts what the release passes
        demo_template.parse_args(prune[3:])

    def test_the_demo_templates_are_pruned_while_the_images_they_are_named_from_are_still_there(self):
        FakeDocker().attach(self.runner).image('liwan-odoo', ANCIENT, '1')
        (self.paths.releases / ANCIENT).mkdir()
        release.write_json(self.state / f'releases/{ANCIENT}.json', {'images': [f'liwan-odoo:{ANCIENT}']})
        self.assertEqual(self.main(), release.EXIT_OK)
        prune = self.demo_template_calls[-1]
        self.assertNotIn(ANCIENT, prune)
        self.assertLess(self.runner.calls.index(prune), self.runner.calls.index(['docker', 'image', 'rm', f'liwan-odoo:{ANCIENT}']))

    def test_a_failed_demo_template_build_or_prune_never_fails_the_release(self):
        self.fail_demo_template = True
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual((self.result(), self.alerts), (f'committed {NEW}', []))
        self.assertEqual(self.worker_started_after_served, [True])
        self.assertIn('demo template: not built; the first demo builds it', self.log_stream.getvalue())
        self.assertIn('demo templates were not pruned; the next release prunes them', self.log_stream.getvalue())

    def test_commit_prunes_the_rendered_stacks_of_older_and_refused_releases_with_their_odoo_conf(self):
        for name in (ANCIENT, 'c' * 40):  # an old release and a candidate that was refused earlier
            (self.state / 'stack' / name).mkdir(parents=True)
            (self.state / 'stack' / name / 'odoo.conf').write_text(f'db_password = {SECRET}\n')
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(sorted(path.name for path in (self.state / 'stack').iterdir()), sorted([OLD, NEW]))

    def test_the_render_cache_follows_the_inputs_of_the_one_directory_a_commit_has(self):
        releaser = release.Releaser('staging', release.load_config(self.paths, 'staging'), self.paths, self.runner,
                                    lambda *_: None, self.environ, self.machine)
        releaser.state.mkdir(parents=True, exist_ok=True)
        checkout = self.paths.releases / OLD
        first, second = self.root / 'one.env', self.root / 'two.env'
        first.write_text('LIWAN_STACK_DB_HOST_LINK=true\n')
        second.write_text('LIWAN_STACK_DB_HOST_LINK=false\n')
        rendered = lambda: 'liwan-dbhost' in (self.state / 'stack' / OLD / 'compose.yml').read_text()  # noqa: E731
        releaser.stack(checkout, first)
        self.assertTrue(rendered())
        releaser.stack(checkout, second)
        self.assertFalse(rendered())
        releaser.stack(checkout, first)  # back to the first inputs: the files on disk are re-rendered, not the stale entry
        self.assertTrue(rendered())
        before = len(self.runner.renders)
        releaser.stack(checkout, first)
        self.assertEqual(len(self.runner.renders), before)  # unchanged inputs reuse the render

    def test_a_rolled_back_run_prunes_nothing(self):
        (self.paths.releases / ANCIENT).mkdir()
        self.fail_health = True
        self.main()
        self.assertTrue((self.paths.releases / ANCIENT).exists())

    # --- review fixes -------------------------------------------------------------------------------------------
    def test_a_candidate_that_failed_after_the_stop_is_not_retried_until_rollback_clears_it(self):
        self.fail_health = True
        self.assertEqual(self.main(), release.EXIT_FAILED)
        failed = json.loads((self.state / 'failed.json').read_text())
        self.assertEqual((failed['commit'], failed['reason']), (NEW, 'health_check_failed'))
        self.runner.calls.clear()
        self.assertEqual(self.main(), release.EXIT_HALTED)  # red in the job, nothing touched
        self.assertEqual(self.result(), f'nothing to do: {NEW} failed before (health_check_failed); run "rollback" to try it again')
        self.assertFalse(self.compose_stops() or self.commands('capture'))
        self.tags = {'release/19.0.1.0.8': 'c' * 40}  # a new candidate is tried
        self.document = document('c' * 40)
        self.add_config(f'{release.STAGING_MAINTENANCE_COMMIT_KEY}={"c" * 40}\n')
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.served(), 'c' * 40)

    def test_rollback_command_clears_the_failed_candidate(self):
        release.write_json(self.state / 'failed.json', {'commit': NEW, 'reason': 'x'})
        self.assertEqual(self.main('rollback', '--environment', 'staging'), release.EXIT_OK)
        self.assertFalse((self.state / 'failed.json').exists())
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.served(), NEW)

    def test_a_failure_before_the_snapshot_is_recorded_too(self):
        original = self.runner.answer
        self.runner.answer = lambda argv, stdin: (1, 'store down') if 'capture' in argv else original(argv, stdin)
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(json.loads((self.state / 'failed.json').read_text())['reason'], 'backup_failed')

    def test_registry_entry_without_tenant_id_is_refused_before_the_worker_stops(self):
        self.tenant_entry = {'database': 'tenant_one', 'filestore': 'tenant_one'}
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused invalid_tenant_registry')
        self.assertFalse(self.worker_mutations() or self.compose_stops())
        self.assertFalse((self.state / 'run.json').exists())

    def test_an_unexpected_error_prints_a_result_line_and_leaves_the_run_resumable(self):
        original = self.runner.answer

        def broken(argv, stdin):
            if 'capture' in argv:
                raise RuntimeError('boom')
            return original(argv, stdin)
        self.runner.answer = broken
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'failed unexpected_error RuntimeError')
        self.assertEqual(json.loads((self.state / 'run.json').read_text())['phase'], 'captured')

    def test_a_failure_after_the_marker_phase_is_incomplete_and_never_rolls_back(self):
        with mock.patch.object(release.Releaser, 'leave_maintenance', side_effect=OSError('disk')):
            self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertTrue(self.result().startswith(f'incomplete {NEW}'))
        self.assertEqual(json.loads((self.state / 'run.json').read_text())['phase'], 'opened')
        self.assertFalse(self.renames())
        self.assertEqual(os.readlink(self.paths.current), str(self.paths.releases / NEW))
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.served(), NEW)

    RUN_ENDINGS = ('commit', 'rollback', 'cancel')

    def seed_run_folder(self):
        """What a killed capture and an operator's restore leave under ``runs/<commit>``."""
        folder = self.state / 'runs' / NEW
        for name in ('backup/capture-killed/db.dump', 'restore/t1.json', 'upgrade-tenant_one.log'):
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text('{}')
        return folder

    def end_a_run(self, ending):
        """Run the command that ends a run in ``ending``; the exit code and the RESULT line it ends with when nothing fails."""
        if ending == 'cancel':
            self.interrupted('captured')
            self.main('rollback', '--environment', 'staging')
            return release.EXIT_OK, f'cancelled {NEW} before anything was stopped or snapshotted'
        self.fail_health = ending == 'rollback'
        self.main()
        return (release.EXIT_OK, f'committed {NEW}') if ending == 'commit' else (release.EXIT_FAILED, 'rolled back health_check_failed')

    def assert_run_ended_without_its_capture_work(self, folder):
        self.assertFalse((folder / 'backup').exists() or (self.state / 'run.json').exists())
        self.assertTrue((folder / 'restore/t1.json').exists() and (folder / 'upgrade-tenant_one.log').exists())

    def test_the_end_of_a_run_removes_the_work_root_of_its_captures(self):
        for ending in self.RUN_ENDINGS:
            with self.subTest(ending=ending):
                self.setUp()
                folder = self.seed_run_folder()
                _code, result = self.end_a_run(ending)
                self.assertEqual(self.result(), result)
                self.assert_run_ended_without_its_capture_work(folder)

    def test_capture_work_that_cannot_be_removed_keeps_the_run_and_the_site_and_the_next_run_removes_it(self):
        for ending in self.RUN_ENDINGS:
            for failure in (PermissionError(errno.EACCES, 'Permission denied'), OSError(errno.EBUSY, 'Device or resource busy')):
                with self.subTest(ending=ending, failure=failure.strerror):
                    self.setUp()
                    folder = self.seed_run_folder()
                    with self.removing_entry('db.dump', mock.Mock(side_effect=failure)):
                        code, result = self.end_a_run(ending)
                    self.assertEqual(self.result(), f'incomplete {NEW} capture_work_not_removed' if ending == 'commit'
                                     else 'failed capture_work_not_removed')
                    self.assertIn(f'{folder / "backup"} was not removed ({failure.strerror})', self.log_stream.getvalue())
                    self.assertTrue((folder / 'backup').exists() and (self.state / 'run.json').exists())
                    self.assertFalse(self.pool.marker.exists() or (self.state / 'halted.json').exists())
                    self.assertEqual(self.runner.tenant_request(), 200)
                    self.assertTrue(self.permit.exists() and self.worker_running)
                    self.assertEqual(self.main(), code)
                    self.assertEqual(self.result(), result)
                    self.assert_run_ended_without_its_capture_work(folder)

    def test_a_kill_while_the_capture_work_is_removed_leaves_the_run_unfinished(self):
        def killed(_unlink, *_args, **_kwargs):
            raise KeyboardInterrupt

        folder = self.seed_run_folder()
        with self.removing_entry('db.dump', killed), self.assertRaises(KeyboardInterrupt):
            self.main()
        self.assertEqual(self.phase_record()['phase'], 'cleanup')
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assert_run_ended_without_its_capture_work(folder)

    # --- the marker that names the databases a run may hold a plain copy of ------------------------------------------
    def copies_marker(self):
        return databases.copies_marker(self.root / 'control-state', self.pool.id, NEW)

    @staticmethod
    def copies_plain_data(argv):
        """The two commands that write under ``runs/<commit>/backup``: a capture, and the restore of the migration rehearsal."""
        return argv[:5] == ['python3', '-B', '-m', 'deploy.backup', 'capture'] or \
            any(word.endswith('restore_control_plane.py') for word in argv)

    def killed_while_copying(self, copied_before=0):
        """The run dies in its capture number ``copied_before + 1`` and leaves a plain dump in the work folder."""
        copies = []

        def die(argv, _stdin):
            if self.copies_plain_data(argv):
                copies.append(argv)
                if len(copies) > copied_before:
                    raise KeyboardInterrupt

        self.on_command = die
        with self.assertRaises(KeyboardInterrupt):
            self.main()
        self.on_command = None
        return self.seed_run_folder()

    def test_a_run_names_its_databases_before_it_copies_one_whatever_the_umask(self):
        self.two_tenants()
        seen = []

        def look(argv, _stdin):
            if self.copies_plain_data(argv):
                marker = self.copies_marker()
                seen.append((databases.marked_databases(json.loads(marker.read_text())),
                             stat.S_IMODE(marker.stat().st_mode), stat.S_IMODE(marker.parent.stat().st_mode)))

        self.on_command = look
        previous = os.umask(0o077)
        try:
            self.assertEqual(self.main(), release.EXIT_OK)
        finally:
            os.umask(previous)
        self.assertEqual(seen, [(['tenant_one', 'tenant_two'], 0o644, 0o755)] * 4)  # two tenants, the control plane, the rehearsal
        self.assertEqual(list(self.copies_marker().parent.iterdir()), [])

    def test_the_marker_and_its_new_directory_are_on_disk_before_the_first_copy(self):
        """A power loss must not lose the entry of a directory made a moment ago: its parent is synced too."""
        marker, synced, copied = self.copies_marker(), [], []
        sync = os.fsync

        def recorded(descriptor):
            synced.append(os.fstat(descriptor).st_ino)
            sync(descriptor)

        def look(argv, _stdin):
            if self.copies_plain_data(argv) and not copied:
                copied.extend(synced)

        self.on_command = look
        with mock.patch.object(os, 'fsync', recorded):
            self.assertEqual(self.main(), release.EXIT_OK)
        directory = marker.parent
        self.assertIn(directory.parent.stat().st_ino, copied)  # the state directory, which names the marker's directory
        self.assertIn(directory.stat().st_ino, copied)

    def test_the_marker_of_a_killed_capture_stays_until_the_run_ends_whichever_way_it_ends(self):
        def cancel():
            self.main('rollback', '--environment', 'staging')
            return f'cancelled {NEW} before anything was stopped or snapshotted'

        def commit():
            self.main()
            return f'committed {NEW}'

        def roll_back():
            self.fail_health = True
            self.main()
            return 'rolled back health_check_failed'

        for end in (cancel, commit, roll_back):
            for copied_before in (0, 1):
                with self.subTest(end=end.__name__, copied_before=copied_before):
                    self.setUp()
                    folder = self.killed_while_copying(copied_before)
                    self.assertEqual(json.loads(self.copies_marker().read_text()), {'databases': ['tenant_one']})
                    held = []

                    def watched(unlink, *args, held=held, **kwargs):
                        held.append(self.copies_marker().exists())
                        unlink(*args, **kwargs)

                    with self.removing_entry('db.dump', watched):
                        result = end()
                    self.assertEqual((self.result(), held), (result, [True]))
                    self.assertFalse(self.copies_marker().exists())
                    self.assert_run_ended_without_its_capture_work(folder)

    def test_a_failed_capture_ends_with_no_marker_left(self):
        original = self.runner.answer
        self.runner.answer = lambda argv, stdin: (1, '') if 'capture' in argv else original(argv, stdin)
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back backup_failed')
        self.assertFalse(self.copies_marker().exists())

    def test_the_marker_outlives_a_work_folder_that_cannot_be_removed_and_a_kill_there(self):
        def killed(_unlink, *_args, **_kwargs):
            raise KeyboardInterrupt

        folder = self.killed_while_copying()
        with self.removing_entry('db.dump', self.removal_denied):
            self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertTrue(self.copies_marker().exists())
        with self.removing_entry('db.dump', killed), self.assertRaises(KeyboardInterrupt):
            self.main()
        self.assertTrue(self.copies_marker().exists())
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertFalse(self.copies_marker().exists())
        self.assert_run_ended_without_its_capture_work(folder)

    def test_a_marker_that_cannot_be_removed_keeps_the_run_unfinished_and_names_itself(self):
        folder = self.killed_while_copying()
        unlink = Path.unlink

        def refused(path, *args, **kwargs):
            if path == self.copies_marker():
                raise PermissionError(errno.EACCES, 'Permission denied')
            unlink(path, *args, **kwargs)

        with mock.patch.object(Path, 'unlink', refused):
            self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), f'incomplete {NEW} capture_work_not_removed')
        self.assertIn(f"remove it as root: rm -f -- '{self.copies_marker()}'. ", self.log_stream.getvalue())
        self.assertTrue((self.state / 'run.json').exists() and self.copies_marker().exists())
        self.assertEqual(self.printed_commands(), [['run', '--environment', 'staging']])
        self.assert_only_ends_the_run((), release.EXIT_OK, f'committed {NEW}')
        self.assertFalse(self.copies_marker().exists())
        self.assert_run_ended_without_its_capture_work(folder)

    def test_a_marker_directory_that_is_not_the_releases_own_is_refused_before_anything_is_copied(self):
        def link(directory):
            (self.root / 'elsewhere').mkdir()
            directory.symlink_to(self.root / 'elsewhere')

        def loose(directory):
            directory.mkdir()
            directory.chmod(0o775)

        def foreign(directory):
            directory.mkdir(mode=0o755)

        for make in (link, loose, foreign, Path.touch):
            with self.subTest(make=make.__name__):
                self.setUp()
                directory = self.copies_marker().parent
                make(directory)
                others = {os.fspath(directory)} if make is foreign else set()
                with mock.patch.object(os, 'lstat', side_effect=fake_owner_lstat(others, os.geteuid() + 1)):
                    self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused release_copies_unusable')
                self.assertIn(f'{directory} must be a directory owned by the running user', self.log_stream.getvalue())
                self.assertFalse(self.commands('capture') or self.compose_stops() or self.renames())
                self.assertFalse((self.root / 'elsewhere').exists() and any((self.root / 'elsewhere').iterdir()))
                self.assertFalse((self.state / 'run.json').exists())
                self.assertTrue(self.permit.exists() and self.worker_running)
                self.assertEqual(self.served(), OLD)

    def test_a_marker_that_cannot_be_written_is_refused_before_anything_is_copied(self):
        write = release.write_json

        def full(path, *args, **kwargs):
            if path == self.copies_marker():
                raise OSError(errno.ENOSPC, 'No space left on device')
            write(path, *args, **kwargs)

        with mock.patch.object(release, 'write_json', full):
            self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused release_copies_unusable')
        self.assertIn('No space left on device', self.log_stream.getvalue())
        self.assertFalse(self.commands('capture') or (self.state / 'run.json').exists())

    def test_a_marker_holds_nothing_but_a_list_of_database_names(self):
        self.assertEqual(databases.marked_databases(databases.copies_payload(['acme', 'acme_x'])), ['acme', 'acme_x'])
        self.assertEqual(databases.marked_databases(databases.copies_payload([])), [])
        for payload in (None, [], {}, {'databases': None}, {'databases': 'acme'}, {'databases': [None]}, {'databases': ['acme ']},
                        {'databases': [['acme']]}, {'databases': ['acme'], 'more': 1}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                databases.marked_databases(payload)

    def stick(self, ending):
        """End a run in ``ending`` while its work folder cannot be removed: the folder, and the code and RESULT line it owes."""
        if ending == 'emergency':
            self.committed()
        folder = self.seed_run_folder()
        with self.removing_entry('db.dump', self.removal_denied):
            if ending == 'emergency':
                self.emergency()
                return folder, release.EXIT_FAILED, 'rolled back emergency_restore'
            return folder, *self.end_a_run(ending)

    def host_state(self):
        """Every file an ending writes, with the time of its last write, and what the databases, copies and alerts are."""
        paths = [self.permit, self.pool.marker, self.pool.grace, *(self.state / name for name in
                 ('served.json', 'failed.json', 'halted.json', 'release.env')), *(self.root / 'data/filestore').glob('*')]
        return ({str(path): path.stat().st_mtime_ns if path.exists() else None for path in paths},
                sorted(self.postgres.databases), len(self.alerts), len(self.sql), self.worker_running)

    def assert_only_ends_the_run(self, argv, code, result):
        """``argv`` answers ``result`` and, but for the read of the worker unit every command makes, runs no command."""
        before, state = len(self.runner.calls), self.host_state()
        self.assertEqual(self.main(*argv), code)
        self.assertEqual(self.result(), result)
        self.assertEqual([call for call in self.runner.calls[before:]
                          if call[:2] != ['systemctl', 'show'] and call[0] != 'busctl'], [])
        self.assertEqual(self.host_state(), state)

    def test_a_run_whose_ending_is_done_is_only_ended_by_the_next_command(self):
        run, rollback = ('run', '--environment', 'staging'), ('rollback', '--environment', 'staging')
        for ending in (*self.RUN_ENDINGS, 'emergency'):
            for argv in (run, rollback):
                if (ending, argv) == ('commit', rollback):
                    continue  # refused: the run opened
                with self.subTest(ending=ending, command=argv[0]):
                    self.setUp()
                    folder, code, result = self.stick(ending)
                    self.stop_times_out = self.fail_previous_ingress = self.fail_health = True  # a repeated ending would meet these
                    stuck = f'incomplete {NEW} capture_work_not_removed' if ending == 'commit' else 'failed capture_work_not_removed'
                    self.assertEqual(self.result(), stuck)
                    for _attempt in range(2):
                        with self.removing_entry('db.dump', self.removal_denied):
                            self.assert_only_ends_the_run(argv, release.EXIT_FAILED, stuck)
                        self.assertTrue((self.state / 'run.json').exists())
                    shutil.rmtree(folder / 'backup')  # what the operator is told to do
                    self.assert_only_ends_the_run(argv, code, result)
                    self.assert_run_ended_without_its_capture_work(folder)

    def test_a_cancel_that_is_stuck_before_the_worker_was_fenced_never_continues_the_candidate(self):
        self.seed_run_folder()
        self.interrupted('verified')
        with self.removing_entry('db.dump', self.removal_denied):
            self.assertEqual(self.main('rollback', '--environment', 'staging'), release.EXIT_FAILED)
        self.assertEqual(self.phase_record()['phase'], 'verified')
        self.assert_only_ends_the_run((), release.EXIT_OK, f'cancelled {NEW} before anything was stopped or snapshotted')
        self.assertEqual(self.served(), OLD)
        self.assertFalse((self.state / 'run.json').exists())

    def test_a_kill_after_the_ending_was_recorded_repeats_nothing_of_it(self):
        for ending in self.RUN_ENDINGS:
            with self.subTest(ending=ending):
                self.setUp()
                folder = self.seed_run_folder()
                with mock.patch.object(release.Releaser, 'clear_run', side_effect=KeyboardInterrupt), \
                        self.assertRaises(KeyboardInterrupt):
                    self.end_a_run(ending)
                ended = self.phase_record()['ended']
                self.assert_only_ends_the_run((), ended['code'], ended['result'])
                self.assert_run_ended_without_its_capture_work(folder)

    def test_a_failed_first_deploy_that_is_stuck_keeps_its_own_halt_record_and_rollback_ends_it(self):
        self.first_deploy()
        folder = self.seed_run_folder()
        self.fail_health = True
        with self.removing_entry('db.dump', self.removal_denied):
            self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'failed capture_work_not_removed')
        self.assertEqual(release.read_json(self.state / 'halted.json')['reason'], 'health_check_failed')
        self.assertEqual(self.alert_events(), ['deploy_failed'])
        self.assertEqual(self.printed_commands(), [['rollback', '--environment', 'staging', '--pool', self.pool.id]])
        self.assert_only_ends_the_run((), release.EXIT_HALTED, 'halted health_check_failed')  # the halt record still stops `run`
        self.assertTrue((self.state / 'run.json').exists())
        self.assert_only_ends_the_run(('rollback', '--environment', 'staging'), release.EXIT_FAILED, 'halted health_check_failed')
        self.assert_run_ended_without_its_capture_work(folder)
        self.assertTrue((self.state / 'halted.json').exists())

    def test_a_stuck_rebuild_is_ended_by_the_same_command_and_still_refused_to_run(self):
        folder, _code, result = self.stick('commit')
        release.write_json(self.state / 'run.json', {**self.phase_record(), 'mode': release.REBUILD_MODE})
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused rebuild_in_progress')
        rebuild = ('rebuild', '--environment', 'staging', '--tag', 'release/19.0.1.0.7')
        with self.removing_entry('db.dump', self.removal_denied):
            self.assert_only_ends_the_run(rebuild, release.EXIT_FAILED, f'incomplete {NEW} capture_work_not_removed')
        self.assertEqual(self.printed_commands(), [list(rebuild)])
        self.assert_only_ends_the_run(rebuild, release.EXIT_OK, result)
        self.assert_run_ended_without_its_capture_work(folder)

    def test_a_stuck_run_keeps_the_refusals_of_run(self):
        self.stick('commit')
        self.assertEqual(self.main('run', '--environment', 'staging', '--tag', 'release/19.0.1.0.7'), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused tag_not_allowed')
        self.loaded_worker_fence = False
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused worker_unit_unfenced')
        self.assertTrue((self.state / 'run.json').exists())

    def printed_commands(self, introduction='Then end the run with '):
        """The commands of the last ``capture_work_not_removed`` in the log, or of the last line with another ``introduction``,
        each as the arguments ``release.py`` gets."""
        line = [line for line in self.log_stream.getvalue().splitlines() if introduction in line][-1]
        tool = f'python3 -B {REPOSITORY}/deploy/release/release.py '
        credential = f'set -a; . {self.paths.config_root}/github-read; set +a; '
        commands = re.findall('"([^"]+)"', line.split(introduction)[1])
        arguments = [command.removeprefix(credential).removeprefix(tool).split() for command in commands]
        for command, (name, *_rest) in zip(commands, arguments):
            self.assertTrue(command.startswith(tool if name == 'rollback' else credential + tool), command)
        return arguments

    def test_the_operator_is_told_what_is_left_and_every_printed_command_ends_the_run(self):
        rollback = ['rollback', '--environment', 'staging', '--pool', self.pool.id]
        for policy, tag in (('highest', []), ('explicit', ['--tag', self.tag])):
            run = ['run', '--environment', 'staging', *tag]
            for ending in (*self.RUN_ENDINGS, 'emergency'):
                expected = [run] if ending == 'commit' else [run, rollback]
                for chosen in range(len(expected)):
                    with self.subTest(policy=policy, ending=ending, command=expected[chosen][0]):
                        self.setUp()
                        folder, code, result = self.stick(ending)
                        shared = self.root / 'shared.env'
                        shared.write_text(shared.read_text().replace(POLICY, f'LIWAN_RELEASE_TAG_POLICY={policy}\n'))
                        with self.removing_entry('db.dump', self.removal_denied):
                            self.main(*expected[chosen])
                        self.assertIn(f"may hold an unencrypted copy of a database. Fix the cause and remove it as root: "
                                      f"rm -rf -- '{folder / 'backup'}'. ", self.log_stream.getvalue())
                        self.assertEqual(self.printed_commands(), expected)
                        self.assert_only_ends_the_run(self.printed_commands()[chosen], code, result)

    def test_what_the_operator_is_told_of_the_other_commands_is_true_for_every_ending(self):
        answers = {'commit': 'run_unfinished', 'rollback': 'no_grace_record', 'cancel': 'no_grace_record', 'emergency': 'no_grace_record'}
        for ending, reason in answers.items():
            with self.subTest(ending=ending):
                self.setUp()
                self.stick(ending)
                self.assertIn('Until then emergency-restore is refused, prune-snapshots answers run_unfinished, ', self.log_stream.getvalue())
                self.assertEqual(self.emergency(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), f'refused {reason}')
                self.assertEqual(self.main('prune-snapshots', '--environment', 'staging'), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused run_unfinished')

    def test_status_answers_while_a_run_holds_the_lock(self):
        with open(self.state / 'lock', 'a+') as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with mock.patch('sys.stdout', new=io.StringIO()) as out:
                self.assertEqual(self.main('status', '--environment', 'staging'), release.EXIT_OK)
        self.assertEqual(json.loads(out.getvalue())['pools']['default']['served']['commit'], OLD)

    def test_commit_prunes_run_folders_of_older_releases(self):
        for commit in (ANCIENT, OLD):
            (self.state / 'runs' / commit).mkdir(parents=True)
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertFalse((self.state / 'runs' / ANCIENT).exists())
        self.assertTrue((self.state / 'runs' / OLD).exists() and (self.state / 'runs' / NEW).exists())


    def test_a_failing_child_that_echoes_a_config_secret_is_masked_in_the_log(self):
        log = make_log([USER, TOKEN], self.log_stream)

        class TailingRunner(FakeRunner):  # logs the output tail of a failed command like deploy.release.common.Runner
            def __call__(inner, argv, **kwargs):  # noqa: N805
                try:
                    return super().__call__(argv, **kwargs)
                except CommandFailed:
                    log('  ' + inner.last_output)
                    raise

            def answer(inner, argv, stdin):  # noqa: N805
                if 'capture' in argv:
                    inner.last_output = f'db password {SECRET} and s3 {BACKUP_SECRET} and token {TOKEN}'
                    return 1, inner.last_output
                return super().answer(argv, stdin)
        runner = TailingRunner(self)
        release.main(['run', '--environment', 'staging'], paths=self.paths, runner=runner, log=log,
                     environ=self.environ, machine=self.machine)
        logged = self.log_stream.getvalue()
        self.assertIn('db password *** and s3 *** and token ***', logged)
        for secret in (SECRET, BACKUP_SECRET, TOKEN, GITHUB_TOKEN):
            self.assertNotIn(secret, logged)

    def test_quoted_and_url_secrets_are_masked_without_their_quotes_or_user_info(self):
        env = self.root / 'quoted.env'
        env.write_text('FOO_PASSWORD="quoted-secret-1"\nBAR_TOKEN=\'single-secret-2\'\n'
                       'DATABASE_URL=postgres://dbuser:url-password-3@db:5432/x\nPLAIN=visible-value\n')
        values = sensitive_values(read_env_file(env))
        self.assertIn('quoted-secret-1', values)
        self.assertIn('single-secret-2', values)
        self.assertIn('url-password-3', values)
        self.assertNotIn('visible-value', values)
        log = make_log(values, self.log_stream)
        log('tail: quoted-secret-1 single-secret-2 url-password-3 visible-value')
        self.assertIn('tail: *** *** *** visible-value', self.log_stream.getvalue())

    def test_production_refuses_a_tag_that_is_not_on_main(self):
        self.use_production(OLD, [1, 0, 6])
        self.tags = {'release/19.0.1.0.7': NEW}
        self.on_main = False
        self.assertEqual(self.main('run', '--environment', 'production', '--tag', self.tag), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused not_on_main')
        self.assertFalse(self.compose_stops() or self.product_pulls())
        self.on_main = True
        self.assertEqual(self.main('run', '--environment', 'production', '--tag', self.tag), release.EXIT_OK)

    # --- registry and tenants ---------------------------------------------------------------------------------------
    def test_invalid_registry_entries_are_refused_before_anything_stops(self):
        bad = [{'tenantId': 't1', 'database': 'Bad-Name;', 'filestore': 'Bad-Name;'},
               {'tenantId': 't1', 'database': 'tenant_one', 'filestore': '../etc'},
               {'tenantId': 't1', 'database': 'tenant_one', 'filestore': 'other_one'}]
        for entry in bad:
            with self.subTest(entry=entry):
                self.runner.calls.clear()
                self.tenant_entry = entry
                self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused invalid_tenant_registry')
                self.assertFalse(self.compose_stops() or self.commands('capture'))

    def test_document_missing_a_published_image_is_refused(self):
        self.builds = BUILDS + f'{REGISTRY}/liwan-control-plane\tliwan-control-plane\tcontrol\tD\t.\t\n'
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused document_images_mismatch')
        self.assertFalse(self.compose_stops())

    # --- pools: the config, per-pool state, the marker and the migration -----------------------------------
    def write_pool_config(self, **values):
        """Add pool keys to the staging release config, which the fixture keeps mode 0600 and owned by this user."""
        config = self.paths.config_root / 'staging.env'
        config.write_text(config.read_text() + ''.join(f'{key}={value}\n' for key, value in values.items()))
        config.chmod(0o600)

    def two_pool_plan(self):
        """A plan of two pools, built directly: a config that declares two is refused until the host renders one stack each."""
        return release.pools.Plan(ids=('a', 'b'), owner='a', order=('a', 'b'), root=self.root / 'pools')

    def legacy_state(self):
        """The state layout of a host that predates pools: directly in the environment directory, with the host's link."""
        environment = self.paths.state_root / 'staging'
        self.legacy_entries = sorted(entry.name for entry in self.state.iterdir())
        for entry in sorted(self.state.iterdir()):
            os.replace(entry, environment / entry.name)
        shutil.rmtree(self.pool.root)
        self.assertFalse(self.pool.current.is_symlink())

    def test_a_config_that_declares_two_pools_is_refused_before_any_command(self):
        self.write_pool_config(LIWAN_RELEASE_POOLS='a,b')
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused pools_per_host_unsupported')
        self.assertEqual(self.runner.calls, [])

    def test_an_owner_pool_outside_the_list_is_refused_before_any_command(self):
        self.write_pool_config(LIWAN_RELEASE_OWNER_POOL='b')
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused owner_pool_missing')
        self.assertEqual(self.runner.calls, [])

    def test_run_refuses_a_pool_argument_and_status_refuses_an_unknown_one(self):
        self.assertEqual(self.main('run', '--environment', 'staging', '--pool', 'default'), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused pool_not_allowed')
        self.assertEqual(self.runner.calls, [])
        with mock.patch('sys.stdout', new=io.StringIO()):
            self.assertEqual(self.main('status', '--environment', 'staging', '--pool', 'other'), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused unknown_pool')

    def test_the_maintenance_marker_lives_in_the_pool_state_and_is_removed_once_opened(self):
        seen = []
        original = self.runner.answer

        def watch(argv, stdin):
            if argv[-1] == 'control-migrate':  # the production migration, not the pre-maintenance rehearsal
                seen.append(self.pool.marker.exists())
            return original(argv, stdin)
        self.runner.answer = watch
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(seen, [True])
        self.assertFalse(self.pool.marker.exists())

    def test_every_compose_command_of_a_pool_mounts_its_own_maintenance_directory(self):
        self.assertEqual(self.main(), release.EXIT_OK)
        envs = [env for call, env in zip(self.runner.calls, self.runner.envs) if call[:2] == ['docker', 'compose']]
        self.assertTrue(envs)
        for env in envs:
            self.assertEqual(env['LIWAN_MAINTENANCE_DIR'], str(self.pool.maintenance))

    def test_a_host_that_predates_pools_is_migrated_once_before_its_state_is_read(self):
        self.legacy_state()
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.result(), f'committed {NEW}')
        # The served record was read as served: the run backed up and stopped what it would otherwise have skipped.
        self.assertTrue(self.commands('capture') and self.compose_stops())
        self.assertEqual(self.served(), NEW)
        self.assertTrue((self.state / 'served.json').exists())
        self.assertFalse((self.paths.state_root / 'staging/served.json').exists())
        self.assertIn(f'migrated served.json -> {self.state / "served.json"}', self.log_stream.getvalue())
        self.assertEqual(os.readlink(self.pool.current), str(self.paths.releases / NEW))
        self.assertEqual(self.main(), release.EXIT_OK)  # nothing left to migrate
        self.assertEqual(self.result(), f'nothing to do: serving {NEW}')
        self.assertEqual(self.log_stream.getvalue().count('migrated '), len(self.legacy_entries))

    def test_a_served_pool_state_without_a_current_link_is_refused_before_runtime_mutation(self):
        # The migration seeds the pool's link from the host's, so a refused pool current is one neither can supply: the
        # served release would be read and stopped through a link that is not there.
        self.pool.current.unlink()
        self.paths.current.unlink()
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused current_missing')
        self.assertFalse(self.commands('docker') or self.commands('git') or self.worker_mutations())

    def test_an_unfinished_run_that_predates_pools_blocks_run_until_rollback_finishes_it(self):
        self.interrupted('upgrading')
        self.legacy_state()
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused legacy_state_ambiguous')
        self.assertFalse(self.compose_stops())
        self.runner.calls.clear()
        self.assertEqual(self.main('rollback', '--environment', 'staging'), release.EXIT_FAILED)
        self.assertTrue(self.result().startswith('rolled back'))
        self.assertEqual(self.served(), OLD)
        self.assertFalse((self.paths.state_root / 'staging/run.json').exists())
        self.assertTrue((self.state / 'served.json').exists())

    def test_prune_keeps_a_commit_another_pool_still_serves(self):
        plan = self.two_pool_plan()
        releaser = release.Releaser('staging', release.load_config(self.paths, 'staging'), self.paths, self.runner,
                                    make_log([USER, TOKEN], self.log_stream), self.environ, self.machine,
                                    plan=plan, pool=plan.paths('a'))
        other = 'c' * 40
        releaser.state.mkdir(parents=True)
        for name in (NEW, ANCIENT, other):
            (self.paths.releases / name).mkdir()
            release.write_json(releaser.state / f'releases/{name}.json', {'images': []})
        plan.paths('b').state.mkdir(parents=True)
        release.write_json(plan.paths('b').state / 'served.json',
                           {'commit': other, 'ref': 'refs/tags/release/19.0.1.0.8', 'version': [1, 0, 8]})
        releaser.prune({'commit': NEW, 'previous': None})
        self.assertTrue((self.paths.releases / other).exists())  # pool b serves it
        self.assertFalse((self.paths.releases / ANCIENT).exists())  # no pool serves it
        self.assertTrue((releaser.state / f'releases/{other}.json').exists())
        self.assertFalse((releaser.state / f'releases/{ANCIENT}.json').exists())

    def pool_releases(self, plan, failing=()):
        """One fake release per pool of ``plan`` and in its order, the pools in ``failing`` returning a failure."""
        return [FakePoolRelease(plan.paths(pool_id), release.EXIT_FAILED if pool_id in failing else release.EXIT_OK)
                for pool_id in plan.order]

    def test_run_pools_upgrades_the_owner_first_and_then_the_rest_in_the_plans_order(self):
        plan = release.pools.Plan(ids=('a', 'b', 'c'), owner='b', order=('b', 'a', 'c'), root=self.root / 'pools')
        releasers = self.pool_releases(plan)
        self.assertEqual(release.run_pools(releasers), release.EXIT_OK)
        self.assertEqual([pool_id for releaser in releasers for pool_id in releaser.starts], ['b', 'a', 'c'])
        self.assertEqual([releaser.served for releaser in releasers], ['new'] * 3)

    def test_run_pools_stops_at_a_failing_pool_and_keeps_the_committed_ones(self):
        plan = release.pools.Plan(ids=('a', 'b', 'c'), owner='b', order=('b', 'a', 'c'), root=self.root / 'pools')
        releasers = self.pool_releases(plan, failing=('a',))
        self.assertEqual(release.run_pools(releasers), release.EXIT_FAILED)
        self.assertEqual([pool_id for releaser in releasers for pool_id in releaser.starts], ['b', 'a'])
        owner, failed, after = releasers
        self.assertEqual(owner.served, 'new')  # the pool that committed keeps the new release
        self.assertEqual(failed.served, 'old')  # the failing pool rolled back only itself
        self.assertEqual(after.starts, [])  # nothing after the failing pool started

    def test_status_reports_every_pool_in_order_and_exits_3_when_halted(self):
        release.write_json(self.state / 'halted.json', {'reason': 'x'})
        with mock.patch('sys.stdout', new=io.StringIO()) as out:
            self.assertEqual(self.main('status', '--environment', 'staging'), release.EXIT_HALTED)
        report = json.loads(out.getvalue())
        self.assertEqual(report['order'], ['default'])
        self.assertEqual(sorted(report['pools']), ['default'])
        entry = report['pools']['default']
        self.assertEqual(sorted(entry), ['grace', 'halted', 'run', 'served', 'unsettled'])
        self.assertEqual(entry['served']['commit'], OLD)
        self.assertIsNone(entry['run'])
        self.assertIsNone(entry['grace'])
        self.assertEqual(entry['halted']['reason'], 'x')

    def test_status_of_one_pool_prints_only_that_pool(self):
        plan = self.two_pool_plan()
        for pool_id, commit in (('a', OLD), ('b', NEW)):
            pool = plan.paths(pool_id)
            pool.state.mkdir(parents=True)
            release.write_json(pool.state / 'served.json', {'commit': commit, 'ref': 'refs/tags/x', 'version': [1, 0, 6]})
            release.write_json(pool.state / 'run.json', {'commit': 'd' * 40, 'ref': 'refs/tags/y', 'phase': 'upgrading',
                                                         'updatedAt': 'now', 'previous': None})
        report = release.status_report('staging', plan)
        self.assertEqual((report['order'], sorted(report['pools'])), (['a', 'b'], ['a', 'b']))
        self.assertEqual(report['pools']['b']['served']['commit'], NEW)
        only = release.status_report('staging', plan, 'b')
        self.assertEqual(sorted(only['pools']), ['b'])
        self.assertEqual(only['pools']['b']['run'], {'commit': 'd' * 40, 'ref': 'refs/tags/y', 'phase': 'upgrading',
                                                     'updatedAt': 'now'})
        with self.assertRaises(release.ReleaseError) as caught:
            release.status_report('staging', plan, 'c')
        self.assertEqual(caught.exception.reason, 'unknown_pool')

    def test_rollback_of_one_pool_clears_only_that_pools_records(self):
        plan = self.two_pool_plan()
        for pool_id in ('a', 'b'):
            pool = plan.paths(pool_id)
            pool.state.mkdir(parents=True)
            release.write_json(pool.state / 'halted.json', {'reason': f'{pool_id}-halt'})
            release.write_json(pool.state / 'failed.json', {'commit': NEW, 'reason': f'{pool_id}-failed', 'at': 'now'})
            pool.current.symlink_to(self.paths.releases / OLD)
        releaser = release.Releaser('staging', release.load_config(self.paths, 'staging'), self.paths, self.runner,
                                    make_log([USER, TOKEN], self.log_stream), self.environ, self.machine,
                                    plan=plan, pool=plan.paths('a'))
        self.assertEqual(releaser.rollback(), release.EXIT_OK)
        self.assertFalse((plan.paths('a').state / 'halted.json').exists())
        self.assertFalse((plan.paths('a').state / 'failed.json').exists())
        self.assertTrue((plan.paths('b').state / 'halted.json').exists())
        self.assertTrue((plan.paths('b').state / 'failed.json').exists())

    def test_rollback_without_a_pool_refuses_when_the_host_serves_several(self):
        plan = self.two_pool_plan()
        with self.assertRaises(release.ReleaseError) as caught:
            release.rollback_target(plan, None)
        self.assertEqual((caught.exception.reason, caught.exception.exit_code),
                         ('rollback_ambiguous_pool', release.EXIT_REFUSED))
        self.assertEqual(release.rollback_target(plan, 'b'), plan.paths('b'))
        self.assertEqual(release.rollback_target(self.plan, None), self.pool)


    # --- the snapshot grace period ---------------------------------------------------------------------------
    THIRD = 'c' * 40

    def freeze_time(self, at='2026-12-12T10:00:00+00:00'):
        """The release's own clock (`release.now`), moved only by `pass_hours`: no test sleeps or reads the wall clock."""
        self.clock = at
        patcher = mock.patch.object(release, 'now', lambda: self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def pass_hours(self, hours):
        self.clock = (datetime.fromisoformat(self.clock) + timedelta(hours=hours)).isoformat(timespec='seconds')

    def append_config(self, line):
        config = self.paths.config_root / 'staging.env'
        config.write_text(config.read_text() + line + '\n')

    def grace(self):
        return release.read_json(self.pool.grace)

    def token_files(self):
        return sorted(path.name.removeprefix('.liwan-copies-') for path in (self.root / 'data/filestore').glob('.liwan-copies-*'))

    def unsettled(self):
        """The listed copies by their name."""
        return {item['name']: item for item in (release.read_json(self.pool.unsettled) or {'items': []})['items']}

    def kept_snapshot_databases(self):
        return sorted(name for name in self.postgres.databases if name.startswith('liwan_pre_'))

    def committed(self):
        """A clean run to NEW at the frozen time; the snapshots of OLD are kept."""
        self.freeze_time()
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.served(), NEW)

    def status(self):
        with mock.patch('sys.stdout', new=io.StringIO()) as out:
            self.assertEqual(self.main('status', '--environment', 'staging'), release.EXIT_OK)
        return json.loads(out.getvalue())['pools']['default']

    def test_a_commit_keeps_the_snapshots_and_records_how_to_restore_them(self):
        self.two_tenants()
        self.committed()
        record = self.grace()
        self.assertEqual(sorted(record), ['access', 'bound', 'commit', 'committedAt', 'copiesToken', 'expiresAt', 'previous',
                                          'previousReleaseEnv', 'ref', 'snapshots', 'tenants'])
        self.assertEqual(record['bound'], [tenant['database'] for tenant in record['tenants']])  # what an emergency restore's role check needs, read from the registry once
        self.assertRegex(record['copiesToken'], r'^[0-9a-f]{32}$')
        self.assertEqual((self.postgres.tokens, self.token_files()), ({record['copiesToken']}, [record['copiesToken']]))
        self.assertEqual((record['commit'], record['ref']), (NEW, 'refs/tags/release/19.0.1.0.7'))
        self.assertEqual(record['previous']['commit'], OLD)
        self.assertEqual(record['previousReleaseEnv'], release.release_env_text(OLD, 'e' * 40))
        self.assertEqual([tenant['database'] for tenant in record['tenants']], ['tenant_one', 'tenant_two'])
        self.assertEqual(sorted(record['snapshots']), ['liwan_control', 'tenant_one', 'tenant_two'])
        self.assertEqual(sorted(record['access']), ['liwan_control', 'tenant_one', 'tenant_two'])
        for database, snapshot in record['snapshots'].items():
            self.assertEqual(snapshot['oid'], self.postgres.oid(databases.snapshot_name(database)))
        self.assertEqual(self.kept_snapshot_databases(), sorted(databases.snapshot_name(name) for name in record['snapshots']))
        for name in ('tenant_one', 'tenant_two'):
            self.assertTrue(self.filestore(name).with_name(name + '.pre').is_dir())
        self.assertEqual(record['committedAt'], '2026-12-12T10:00:00+00:00')
        self.assertEqual(record['committedAt'], json.loads((self.state / 'served.json').read_text())['at'])
        self.assertEqual(record['expiresAt'], '2026-12-13T10:00:00+00:00')  # the default grace period is 24 hours
        self.assertFalse((self.state / 'run.json').exists())

    def test_the_grace_period_is_set_in_hours(self):
        self.append_config(f'{release.GRACE_HOURS_KEY}=6')
        self.committed()
        self.assertEqual(self.grace()['expiresAt'], '2026-12-12T16:00:00+00:00')

    def test_zero_hours_drops_the_snapshots_at_the_commit_and_leaves_nothing_to_restore(self):
        self.append_config(f'{release.GRACE_HOURS_KEY}=0')
        self.committed()
        self.assertFalse(self.pool.grace.exists())
        self.assertEqual(self.kept_snapshot_databases(), [])
        self.assertFalse(self.filestore('tenant_one').with_name('tenant_one.pre').exists())
        self.assertEqual(self.emergency(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused no_grace_record')

    def test_a_malformed_grace_period_is_refused_before_anything_stops(self):
        for value in ('x', '-1', '1.5', '24h', '721', '0x10', '9999'):
            with self.subTest(value=value):
                self.write_config(self.root / 'shared.env', 'staging')
                self.append_config(f'{release.GRACE_HOURS_KEY}={value}')
                before = len(self.runner.calls)
                self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused invalid_snapshot_grace')
                self.assertFalse([call for call in self.runner.calls[before:] if 'stop' in call or call[0] == 'systemctl'
                                  and call[1] in ('stop', 'start')])
                self.assertEqual(self.served(), OLD)
                self.assertFalse(self.pool.grace.exists())

    def test_a_commit_that_leaves_too_little_disk_drops_the_snapshots_at_once_and_says_why(self):
        self.freeze_time()

        def low_disk_after_the_disk_check(argv, stdin):
            if 'catalog-sync' in argv:
                self.free = 0

        self.on_command = low_disk_after_the_disk_check
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.served(), NEW)
        self.assertFalse(self.pool.grace.exists())
        self.assertEqual(self.kept_snapshot_databases(), [])
        self.assertFalse(self.filestore('tenant_one').with_name('tenant_one.pre').exists())
        self.assertIn('the snapshots are dropped at the commit: 0 bytes are free', self.log_stream.getvalue())

    def test_a_resumed_cleanup_keeps_the_choice_it_journaled(self):
        self.freeze_time()
        self.serve(NEW)
        self.interrupted('cleanup')
        run = release.read_json(self.state / 'run.json')
        release.write_json(self.state / 'run.json', {**run, 'keepSnapshots': False})
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertFalse(self.pool.grace.exists())
        self.assertEqual(self.kept_snapshot_databases(), [])

    def test_a_resumed_cleanup_writes_the_record_again_from_the_journal(self):
        self.freeze_time()
        self.interrupted('cleanup')
        self.assertEqual(self.main(), release.EXIT_OK)
        record = self.grace()
        self.assertEqual((record['commit'], record['previous']['commit'], record['committedAt']), (NEW, OLD, self.clock))
        self.assertEqual(sorted(record['snapshots']), ['liwan_control', 'tenant_one'])

    def test_an_expired_record_is_dropped_by_the_next_run_even_when_there_is_nothing_to_do(self):
        self.committed()
        self.pass_hours(23)
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.result(), f'nothing to do: serving {NEW}')
        self.assertTrue(self.pool.grace.exists())  # an hour is left
        self.pass_hours(1)
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.result(), f'nothing to do: serving {NEW}')
        self.assertFalse(self.pool.grace.exists())
        self.assertEqual(self.kept_snapshot_databases(), [])
        self.assertFalse(self.filestore('tenant_one').with_name('tenant_one.pre').exists())
        self.assertEqual(self.emergency(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused no_grace_record')

    def prune_snapshots(self):
        return self.main('prune-snapshots', '--environment', 'staging')

    def test_prune_snapshots_drops_an_expired_record_and_keeps_one_inside_its_period(self):
        self.assertEqual(self.prune_snapshots(), release.EXIT_OK)
        self.assertEqual(self.result(), 'nothing to do: no snapshots are kept')
        self.committed()
        self.pass_hours(23)
        self.assertEqual(self.prune_snapshots(), release.EXIT_OK)
        self.assertEqual(self.result(), f'nothing to do: the snapshots of {OLD} are kept until 2026-12-13T10:00:00+00:00')
        self.assertTrue(self.pool.grace.exists() and self.kept_snapshot_databases())
        self.pass_hours(1)
        self.assertEqual(self.prune_snapshots(), release.EXIT_OK)
        self.assertEqual(self.result(), f'pruned the snapshots of {OLD}')
        self.assertFalse(self.pool.grace.exists())
        self.assertEqual(self.kept_snapshot_databases(), [])
        self.assertFalse(self.filestore('tenant_one').with_name('tenant_one.pre').exists())
        self.assertEqual(self.served(), NEW)
        self.assertEqual(self.prune_snapshots(), release.EXIT_OK)  # nothing is left to do
        self.assertEqual(self.result(), 'nothing to do: no snapshots are kept')

    def test_prune_snapshots_refuses_while_a_run_is_unfinished(self):
        self.committed()
        self.pass_hours(25)
        release.write_json(self.state / 'run.json', {'commit': NEW, 'phase': 'verified', 'previous': None})
        self.assertEqual(self.prune_snapshots(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused run_unfinished')
        self.assertTrue(self.pool.grace.exists() and self.kept_snapshot_databases())

    PHASES = ('verified', 'quiescing', 'captured', 'stopping', 'snapshotted', 'upgrading', 'starting', 'rolling_back', 'opening',
              'opened', 'committed', 'cleanup')

    def assert_every_copy_is_kept(self, *tenants):
        self.assertEqual(self.kept_snapshot_databases(), sorted(databases.snapshot_name(name) for name in ('liwan_control', *tenants)))
        for name in tenants:
            self.assertTrue(self.filestore(name).with_name(f'{name}.pre').is_dir(), name)
        self.assertTrue(self.pool.grace.exists())

    def test_one_prune_drops_the_expired_copies_of_the_control_database_and_of_every_tenant(self):
        self.two_tenants()
        self.committed()
        self.pass_hours(23)
        self.assertEqual(self.prune_snapshots(), release.EXIT_OK)
        self.assert_every_copy_is_kept('tenant_one', 'tenant_two')
        self.pass_hours(1)
        self.assertEqual(self.prune_snapshots(), release.EXIT_OK)
        self.assertEqual(self.result(), f'pruned the snapshots of {OLD}')
        self.assertEqual(self.kept_snapshot_databases(), [])
        self.assertFalse(list((self.root / 'data/filestore').glob('*.pre')) or self.pool.grace.exists())
        self.assertLessEqual({'liwan_control', 'tenant_one', 'tenant_two'}, self.postgres.databases)

    def test_the_prune_needs_no_credential_and_nothing_but_a_path_from_its_environment(self):
        self.committed()
        self.pass_hours(24)
        self.assertEqual(self.main('prune-snapshots', '--environment', 'staging', environ={'PATH': '/usr/bin:/bin'}), release.EXIT_OK)
        self.assertEqual(self.result(), f'pruned the snapshots of {OLD}')

    def assert_prune_is_refused_for_the_run(self, *said):
        """``prune-snapshots`` runs no command, drops nothing and says why; the commands it prints."""
        before, copies = len(self.runner.calls), self.kept_snapshot_databases()
        self.assertEqual(self.prune_snapshots(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused run_unfinished')
        self.assertEqual((self.runner.calls[before:], self.kept_snapshot_databases()), ([], copies))
        for text in said:
            self.assertIn(text, self.log_stream.getvalue().splitlines()[-2])
        return self.printed_commands('. Continue or end it with ')

    def test_the_prune_beside_an_unfinished_run_keeps_every_copy_and_every_command_it_prints_ends_the_run(self):
        rollback = ['rollback', '--environment', 'staging', '--pool', self.pool.id]
        for policy, tag, phases in (('highest', [], self.PHASES), ('explicit', ['--tag', self.tag], ('upgrading', 'committed'))):
            run = ['run', '--environment', 'staging', *tag]
            for phase in phases:
                expected = [run] if phase in release.POST_OPEN_PHASES else [run, rollback]
                for chosen, command in enumerate(expected):
                    with self.subTest(policy=policy, phase=phase, command=command[0]):
                        self.setUp()
                        self.freeze_time()
                        self.interrupted(phase)
                        shared = self.root / 'shared.env'
                        shared.write_text(shared.read_text().replace(POLICY, f'LIWAN_RELEASE_TAG_POLICY={policy}\n'))
                        printed = self.assert_prune_is_refused_for_the_run(
                            f'the run of {NEW} is unfinished in phase {phase}', 'no snapshots are recorded as kept', 'it was interrupted: run ')
                        self.assertEqual(printed, expected)
                        self.main(*printed[chosen])
                        self.assertFalse((self.state / 'run.json').exists(), self.result())

    def test_the_prune_beside_an_unfinished_run_says_whether_the_kept_snapshots_are_past_their_period(self):
        for phase in self.PHASES:
            for hours, said in ((23, 'are inside their period, which ends at'), (24, 'are past their period, which ended at')):
                with self.subTest(phase=phase, hours=hours):
                    self.setUp()
                    self.committed()
                    self.interrupted(phase)
                    self.pass_hours(hours)
                    self.assert_prune_is_refused_for_the_run(f'the kept snapshots of {OLD} {said} 2026-12-13T10:00:00+00:00')
                    self.assert_every_copy_is_kept('tenant_one')

    def test_the_prune_beside_a_run_that_only_has_its_work_folder_left_names_the_folder_and_what_ends_it(self):
        for ending in (*self.RUN_ENDINGS, 'emergency'):
            with self.subTest(ending=ending):
                self.setUp()
                folder, code, result = self.stick(ending)
                commands = self.assert_prune_is_refused_for_the_run(
                    f'the removal of {folder / "backup"}, which may hold an unencrypted copy of a database')
                self.assertEqual([command[0] for command in commands], ['run'] if ending == 'commit' else ['run', 'rollback'])
                self.assert_only_ends_the_run(commands[-1], code, result)

    def test_the_prune_beside_a_halted_run_prints_rollback_alone(self):
        self.committed()
        self.fail_restore_render = True
        self.assertEqual(self.emergency(), release.EXIT_ROLLBACK_FAILED)
        self.pass_hours(24)
        commands = self.assert_prune_is_refused_for_the_run('it halted (shared_compose_render_failed)', 'are past their period')
        self.assertEqual(commands, [['rollback', '--environment', 'staging', '--pool', self.pool.id]])
        self.fail_restore_render = False
        self.assertEqual(self.main(*commands[0]), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back emergency_restore')
        self.assertFalse((self.state / 'run.json').exists())

    def test_the_prune_beside_an_opened_run_with_a_stray_halt_record_prints_no_command_that_is_refused(self):
        self.interrupted('committed')
        release.write_json(self.state / 'halted.json', {'commit': NEW, 'phase': 'upgrading', 'reason': 'left_over'})
        self.assertEqual(self.prune_snapshots(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused run_unfinished')
        self.assertIn(f'{self.state / "halted.json"} (left_over) stops every other command', self.last_detail())
        self.assertNotIn('release.py', self.last_detail())
        (self.state / 'halted.json').unlink()  # what the operator is told to do
        self.assertEqual([command[0] for command in self.assert_prune_is_refused_for_the_run('it was interrupted: run resumes it')], ['run'])

    def test_the_prune_beside_a_first_deploy_that_halted_with_its_work_folder_left_prints_rollback_alone(self):
        self.first_deploy()
        self.seed_run_folder()
        self.fail_health = True
        with self.removing_entry('db.dump', self.removal_denied):
            self.main()
        commands = self.assert_prune_is_refused_for_the_run('which may hold an unencrypted copy of a database')
        self.assertEqual([command[0] for command in commands], ['rollback'])
        self.assert_only_ends_the_run(commands[0], release.EXIT_FAILED, 'halted health_check_failed')

    def test_a_prune_has_nothing_to_do_while_another_run_holds_a_lock(self):
        self.committed()
        self.pass_hours(24)
        for lock in (self.paths.state_root / 'lock', self.state / 'lock'):
            with self.subTest(where=lock.parent.name), open(lock, 'a+') as handle:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.assertEqual(self.prune_snapshots(), release.EXIT_OK)
                self.assertEqual(self.result(), 'nothing to do: another run holds the lock')
                self.assert_every_copy_is_kept('tenant_one')

    def test_what_the_other_commands_answer_while_a_prune_holds_the_lock(self):
        idle, held = (release.EXIT_OK, 'nothing to do: another run holds the lock'), (release.EXIT_REFUSED, 'refused lock_held')
        staging = ('--environment', 'staging')
        for argv, answer in ((('prune-snapshots', *staging), idle), (('run', *staging), idle), (('rollback', *staging), idle),
                             (('rebuild', *staging, '--tag', 'release/19.0.1.0.7'), held),
                             (('emergency-restore', *staging, '--release', NEW), held),
                             (('settle-copy', *staging, '--copy', 'tenant_one.pre@x', '--note', 'gone'), held)):
            with self.subTest(command=argv[0]):
                self.setUp()
                self.committed()
                self.pass_hours(24)
                answers = []
                self.once_at(lambda _argv, stdin: stdin.startswith('DROP DATABASE "liwan_pre_'),
                             lambda argv=argv, answers=answers: answers.append((self.main(*argv), self.result())))
                self.assertEqual(self.prune_snapshots(), release.EXIT_OK)
                self.assertEqual(self.result(), f'pruned the snapshots of {OLD}')
                self.assertEqual(answers, [answer])
                self.assertEqual((self.served(), self.kept_snapshot_databases()), (NEW, []))

    def last_detail(self):
        """The log line before the last RESULT line."""
        return self.log_stream.getvalue().splitlines()[-2]

    def test_a_copy_that_is_a_dangling_link_is_listed_and_stays(self):
        self.committed()
        self.pass_hours(24)
        copy, target = self.replace_a_copy_by_a_link()
        shutil.rmtree(target)
        self.assert_moved_to_the_list('something else has its name', copy.name)
        self.assertTrue(copy.is_symlink())

    def assert_moved_to_the_list(self, reason, *names):
        """The prune is red and names each copy with ``reason``, the record goes and nothing else does; a run with nothing to do stays green,
        and every later look keeps the entries as they are."""
        serving = self.served()
        self.assertEqual((self.prune_snapshots(), self.result()), (release.EXIT_FAILED, 'failed snapshot_grace_drop_failed'))
        listed = self.unsettled()
        self.assertEqual((sorted(listed), self.pool.grace.exists()), (sorted(names), False))
        for command, answer in ((self.main, (release.EXIT_OK, f'nothing to do: serving {serving}')),
                                (self.prune_snapshots, (release.EXIT_FAILED, 'failed snapshot_grace_drop_failed'))):
            before = len(self.log_stream.getvalue())
            self.assertEqual((command(), self.result()), answer)
            for name in names:
                self.assertRegex(self.log_stream.getvalue()[before:], rf'unsettled copy {re.escape(listed[name]["id"])}, of .*: .*(?:{reason})')
        self.assertEqual((self.unsettled(), self.served()), (listed, serving))

    def assert_the_list_settles_itself(self):
        self.assertEqual((self.prune_snapshots(), self.result()), (release.EXIT_OK, 'pruned the unsettled copies of earlier releases'))
        self.assertEqual((self.kept_snapshot_databases(), sorted((self.root / 'data/filestore').glob('*.pre*'))), ([], []))
        self.assertFalse(self.pool.unsettled.exists() or self.pool.grace.exists())
        self.assertEqual((self.prune_snapshots(), self.result()), (release.EXIT_OK, 'nothing to do: no snapshots are kept'))

    def test_a_copy_whose_folder_became_a_link_is_not_removed_through_it(self):
        for removed in (False, True):
            with self.subTest(removed_by_hand=removed):
                self.setUp()
                folder, moved = self.expired(), self.root.resolve() / 'moved'
                folder.rename(moved)
                folder.symlink_to(moved)
                if removed:
                    shutil.rmtree(moved / 'tenant_one.pre')
                self.assert_moved_to_the_list('its folder is a symbolic link', 'tenant_one.pre')
                self.assertEqual((moved / 'tenant_one.pre').exists(), not removed)
                folder.unlink()
                moved.rename(folder)
                self.assert_the_list_settles_itself()

    def test_a_volume_that_was_moved_and_linked_still_loses_its_expired_copies(self):
        self.committed()
        self.pass_hours(24)
        data = (self.root / 'data').resolve()
        data.rename(data.with_name('bigdisk'))
        data.symlink_to(data.with_name('bigdisk'))
        self.assertEqual(self.prune_snapshots(), release.EXIT_OK)
        self.assertFalse((data.with_name('bigdisk') / 'filestore/tenant_one.pre').exists() or self.pool.grace.exists())
        self.assertTrue((data.with_name('bigdisk') / 'filestore/tenant_one/f').exists())

    def test_a_copy_whose_folder_is_not_there_is_not_taken_for_a_dropped_one(self):
        """The disk is not mounted, or the volume was moved and linked to a place the unit cannot see (``ProtectHome``)."""
        for linked in (False, True):
            with self.subTest(linked=linked):
                self.setUp()
                data, away = self.expired().parent, self.root.resolve() / 'home'
                data.rename(away)
                if linked:
                    data.symlink_to(self.root.resolve() / 'hidden')
                self.assert_moved_to_the_list('its place could not be looked into .No such file or directory', 'tenant_one.pre')
                self.assertTrue((away / 'filestore/tenant_one.pre/f').exists())
                if linked:
                    data.unlink()
                away.rename(data)
                self.assert_the_list_settles_itself()

    def expired(self):
        self.committed()
        self.pass_hours(24)
        return (self.root / 'data/filestore').resolve()

    def test_a_missing_copy_in_the_mount_point_of_a_disk_is_not_taken_for_a_dropped_one(self):
        """The disk of the ``filestore`` folder is not mounted; Odoo may have written into the empty mount point since."""
        for written in (False, True):
            with self.subTest(written=written):
                self.setUp()
                folder, disk = self.expired(), self.root.resolve() / 'disk'
                folder.rename(disk)
                folder.mkdir()
                if written:
                    (folder / 'tenant_one').mkdir()
                self.assert_moved_to_the_list('it was not found, and the place does not show the token', 'tenant_one.pre')
                self.assertTrue((disk / 'tenant_one.pre/f').exists())
                shutil.rmtree(folder)
                disk.rename(folder)
                self.assert_the_list_settles_itself()

    def test_a_host_without_a_tenant_or_a_copy_left_drops_its_record(self):
        folder = self.expired()
        for name in ('tenant_one', 'tenant_two'):
            shutil.rmtree(folder / name)
        self.postgres.databases.discard('tenant_one')
        self.tenant_names = []
        self.assertEqual((self.prune_snapshots(), self.result()), (release.EXIT_OK, f'pruned the snapshots of {OLD}'))
        self.assertEqual([path.name for path in folder.iterdir()], [f'.liwan-copies-{token}' for token in self.token_files()])
        self.assertFalse(self.pool.grace.exists() or self.pool.unsettled.exists())

    def test_a_snapshot_database_that_another_cluster_does_not_hold_is_not_taken_for_a_dropped_one(self):
        """The database service runs on an empty volume, on another one, or on a backup made before the run: none shows the token."""
        for tokens in (None, set(), {'0' * 32}):
            with self.subTest(tokens=tokens):
                self.setUp()
                self.expired()
                before, self.postgres = self.postgres, FakePostgres()
                self.postgres.tokens = tokens
                copies = [databases.snapshot_name(name) for name in ('tenant_one', 'liwan_control')]
                self.assert_moved_to_the_list('it was not found, and the place does not show the token|has another name', *copies)
                for name, container in (('tenant_one', 'liwan-db-1'), ('liwan_control', f'{release.CONTROL_PROJECT}-control-db-1')):
                    self.assertIn(f', of {name} in container {container}: ', self.log_stream.getvalue())
                self.postgres = before
                self.assert_the_list_settles_itself()

    def test_a_database_of_another_cluster_with_the_recorded_name_or_number_is_never_dropped(self):
        for same_number in (False, True):
            with self.subTest(same_number=same_number):
                self.setUp()
                self.expired()
                copy, before = databases.snapshot_name('tenant_one'), self.postgres
                self.postgres = FakePostgres()
                self.postgres.databases.add(copy)
                self.postgres.oids[copy] = before.oid(copy) + (not same_number)
                self.assert_moved_to_the_list('does not show the token|something else has its name|has another name', copy, databases.snapshot_name('liwan_control'))
                self.assertEqual(self.kept_snapshot_databases(), [copy])

    def test_a_database_service_that_refuses_or_says_nothing_forgets_no_copy(self):
        for answer in ((1, 'Error response from daemon: container is not running'), (0, ''), (0, 'warning: no answer')):
            with self.subTest(answer=answer):
                self.setUp()
                real = self.runner.answer
                self.expired()
                kept = self.kept_snapshot_databases()
                with mock.patch.object(self.runner, 'answer', lambda argv, stdin, answer=answer, real=real: answer if 'psql' in argv else real(argv, stdin)):
                    self.assert_moved_to_the_list('its place could not be looked into', *kept)
                self.assertEqual(self.kept_snapshot_databases(), kept)
                self.assert_the_list_settles_itself()

    def test_a_commit_that_keeps_nothing_and_loses_the_disk_is_committed_with_the_copy_listed(self):
        self.append_config(f'{release.GRACE_HOURS_KEY}=0')
        self.freeze_time()
        folder, disk = (self.root / 'data/filestore').resolve(), self.root.resolve() / 'disk'

        def lose_the_disk(_argv, stdin):
            if stdin.startswith('DROP DATABASE "liwan_pre_') and self.phase_record().get('phase') == 'cleanup' and not disk.exists():
                folder.rename(disk)
                folder.mkdir()
        self.on_command = lose_the_disk
        self.assertEqual((self.main(), self.result()), (release.EXIT_OK, f'committed {NEW}'))
        self.on_command = None
        self.assertEqual((list(self.unsettled()), (self.state / 'run.json').exists()), (['tenant_one.pre'], False))
        shutil.rmtree(folder)
        disk.rename(folder)
        self.assert_the_list_settles_itself()

    def test_a_record_file_that_cannot_be_read_never_says_that_nothing_is_kept(self):
        self.expired()
        for name in ('grace.json', 'run.json'):
            path, away = self.state / name, self.state / f'{name}.away'
            for unknown in ('a dangling link', errno.EIO, errno.EACCES):
                with self.subTest(name, unknown=unknown):
                    self.addCleanup(away.unlink, missing_ok=True)
                    present = path.exists()
                    if unknown == 'a dangling link':
                        if present:
                            path.rename(away)
                        path.symlink_to(self.root / 'not-mounted')
                        self.assertEqual(self.prune_snapshots(), release.EXIT_FAILED)
                        path.unlink()
                        if present:
                            away.rename(path)
                    else:
                        with self.failing_path(path, unknown, 'stat', 'lstat'):
                            self.assertEqual(self.prune_snapshots(), release.EXIT_FAILED)
                    self.assertEqual(self.result(), 'failed state_file_unreadable')
                    self.assertIn(f'{path} cannot be read', self.last_detail())
                    self.assertTrue(self.pool.grace.exists() and self.kept_snapshot_databases())

    def test_an_emergency_restore_that_cannot_check_a_copy_is_refused_and_does_not_call_it_gone(self):
        self.committed()
        copy = self.filestore('tenant_one').resolve().with_name('tenant_one.pre')
        with self.failing_path(copy, errno.EIO, 'stat', 'lstat'):
            self.assertEqual((self.emergency(), self.result()), (release.EXIT_REFUSED, 'refused grace_snapshots_missing'))
        self.assertIn('the kept snapshot of tenant_one could not be checked (Input/output error)', self.last_detail())
        self.assertTrue(self.pool.grace.exists() and self.worker_running)

    def test_a_kept_copy_that_gives_an_odd_answer_or_became_a_link_is_a_refusal_of_the_emergency_restore(self):
        self.committed()
        real = self.runner.answer

        def odd(argv, stdin):
            code, output = real(argv, stdin)
            return code, f'NOTICE: a line of its own\n{output}' if 'pg_database WHERE datname' in stdin else output

        with mock.patch.object(self.runner, 'answer', odd):
            self.assert_refused_and_untouched('grace_snapshots_missing')
        self.assertIn('the kept snapshot of tenant_one could not be checked (', self.last_detail())
        self.replace_a_copy_by_a_link()
        self.assert_refused_and_untouched('grace_snapshots_missing')
        self.assertIn('the kept snapshot of tenant_one could not be checked (invalid_filestore)', self.last_detail())

    def test_a_host_whose_state_records_no_release_does_not_claim_that_nothing_is_kept(self):
        self.committed()
        self.state.rename(self.state.with_name('disk'))
        self.state.mkdir()  # the mount point of the disk that holds the state
        self.assertEqual((self.prune_snapshots(), self.result()), (release.EXIT_OK, f'nothing to do: {self.state} records no release'))
        self.assertEqual((self.emergency(), self.result()), (release.EXIT_REFUSED, 'refused no_grace_record'))
        self.assertIn(f'{self.state} records no release, so whether snapshots are kept is unknown', self.last_detail())
        self.assertEqual(self.status(), {'served': None, 'run': None, 'halted': None, 'unsettled': [], 'grace': {'unknown': f'{self.state} records no release'}})

    def test_a_link_in_place_of_the_run_folders_is_refused_before_anything_is_prepared(self):
        """Behind a link to a disk that is not mounted the plain dump of a run would look removed. A missing folder is the state before the first run."""
        runs = self.state / 'runs'
        for name, make in (('a link', lambda: runs.symlink_to(self.root / 'data')), ('a dangling link', lambda: runs.symlink_to(self.root / 'not-mounted'))):
            with self.subTest(name):
                make()
                self.assertEqual((self.main(), self.result()), (release.EXIT_REFUSED, 'refused release_state_untrusted'))
                self.assertIn(f'{runs} must be a plain folder of the pool state', self.log_stream.getvalue())
                self.assertEqual((self.served(), self.product_pulls(), self.compose_stops()), (OLD, [], []))
                self.assertFalse((self.state / 'run.json').exists() or (self.state / 'failed.json').exists())
                runs.unlink()
        self.assertEqual((self.main(), self.result()), (release.EXIT_OK, f'committed {NEW}'))

    def test_a_data_root_that_moved_without_a_link_loses_its_expired_copies_once_the_old_path_is_linked(self):
        old = self.expired().parent
        new = old.with_name('bigdisk')
        old.rename(new)
        config = self.paths.config_root / 'staging.env'
        config.write_text(re.sub(r'(?m)^LIWAN_RELEASE_ODOO_DATA_DIR=.*$', f'LIWAN_RELEASE_ODOO_DATA_DIR={new}', config.read_text()))
        self.assert_moved_to_the_list('its place could not be looked into', 'tenant_one.pre')
        self.assertIn('`ln -s <new folder> <old folder>`', self.README.split('### A copy that is not settled')[1].split('\n### ')[0])
        old.symlink_to(new)
        self.assertEqual(self.prune_snapshots(), release.EXIT_OK)
        self.assertFalse((new / 'filestore/tenant_one.pre').exists() or self.pool.unsettled.exists())
        self.assertTrue((new / 'filestore/tenant_one/f').exists())

    @contextlib.contextmanager
    def failing_path(self, failing, number, *functions):
        """Each of the ``os`` ``functions`` answers the error ``number`` for the path ``failing``, and works for every other."""
        def failing_for(real):
            def patched(path, *args, **kwargs):
                if path == failing or path == str(failing) or (kwargs.get('dir_fd') is not None and path == failing.name):
                    raise OSError(number, os.strerror(number), str(path))
                return real(path, *args, **kwargs)
            return patched

        with contextlib.ExitStack() as patches:
            for name in functions:
                patches.enter_context(mock.patch.object(os, name, failing_for(getattr(os, name))))
            yield

    def test_a_copy_that_cannot_be_looked_at_is_not_taken_for_a_dropped_one(self):
        for number in (errno.EIO, errno.ESTALE, errno.EACCES):
            with self.subTest(errno.errorcode[number]):
                self.setUp()
                copy = self.expired() / 'tenant_one.pre'
                with self.failing_path(copy, number, 'stat'):
                    self.assert_moved_to_the_list(rf'its place could not be looked into .{os.strerror(number)}', copy.name)
                self.assertTrue((copy / 'f').exists())
                self.assert_the_list_settles_itself()

    def test_a_missing_copy_in_a_folder_that_cannot_be_read_is_not_taken_for_a_dropped_one(self):
        folder = self.expired()
        shutil.rmtree(folder / 'tenant_one.pre')
        real = os.listdir

        def unreadable(path='.'):
            if isinstance(path, int):
                raise PermissionError(errno.EACCES, os.strerror(errno.EACCES))
            return real(path)

        with mock.patch.object(os, 'listdir', unreadable):
            self.assert_moved_to_the_list('its place could not be looked into .Permission denied', 'tenant_one.pre')
        self.assert_the_list_settles_itself()

    def test_a_drop_inside_the_period_stops_at_the_first_failure_and_the_emergency_restore_still_works(self):
        self.two_tenants()
        self.committed()
        self.next_release_is_there()
        record = self.pool.grace.read_bytes()
        self.undroppable = {databases.snapshot_name(name) for name in ('tenant_one', 'tenant_two', 'liwan_control')}
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back snapshot_grace_drop_failed')
        self.assertIn('none after it was tried', self.log_stream.getvalue())
        self.assertNotIn('settle-copy', self.log_stream.getvalue())  # it is in the record still, so the command would be refused
        self.assert_every_copy_is_kept('tenant_one', 'tenant_two')
        self.assertEqual((self.pool.grace.read_bytes(), self.pool.unsettled.exists()), (record, False))
        self.undroppable = set()
        self.assertEqual(self.emergency(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back emergency_restore')
        self.assertEqual(self.served(), OLD)

    def next_release_is_there(self):
        self.tags['release/19.0.1.0.8'] = self.THIRD
        self.document = document(self.THIRD)
        self.expected_worker_commit = self.THIRD
        self.add_config(f'{release.STAGING_MAINTENANCE_COMMIT_KEY}={self.THIRD}\n')

    def test_every_other_copy_is_dropped_when_some_cannot_be_and_each_that_stayed_is_named(self):
        self.two_tenants()
        folder, stuck = self.expired(), databases.snapshot_name('tenant_one')
        self.undroppable = {stuck}
        link = folder / 'tenant_two.pre'
        shutil.rmtree(link)
        link.symlink_to(self.root)
        self.assert_moved_to_the_list('could not be removed|something else has its name', stuck, link.name)
        self.assertEqual(self.kept_snapshot_databases(), [stuck])  # the control database's own copy, the last one, is gone
        self.assertFalse((folder / 'tenant_one.pre').exists())
        self.undroppable = set()
        link.unlink()
        self.assert_the_list_settles_itself()

    def test_a_stack_that_cannot_be_rendered_does_not_keep_the_copies_that_need_none(self):
        self.committed()
        self.pass_hours(24)
        shutil.rmtree(self.paths.releases / NEW / 'deploy/stack')
        self.assertEqual(self.prune_snapshots(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'failed snapshot_grace_drop_failed')
        self.assertRegex(self.log_stream.getvalue(), r', of tenant_one in container liwan-db-1: its place could not be looked into \(candidate_not_stack: ')
        self.assertEqual(self.kept_snapshot_databases(), [databases.snapshot_name('tenant_one')])
        self.assertFalse(self.filestore('tenant_one').with_name('tenant_one.pre').exists())

    README = (REPOSITORY / 'deploy/release/README.md').read_text(encoding='utf-8')

    def damaged_grace_section(self):
        """The README's by-hand procedure and the pattern it lists the snapshot databases with."""
        section = self.README.split('### A damaged grace record')[1].split('\n## ')[0]
        return section, re.search(r"datname ~ '([^']+)'", section).group(1)

    def drop_by_hand_as_the_readme_says(self):
        section, pattern = self.damaged_grace_section()
        for name in [name for name in self.postgres.databases if re.search(pattern, name)]:
            sql = re.search(r'DROP DATABASE .*? WITH \(FORCE\)', section).group(0).replace('\\"', '"').replace('<name>', name)
            self.assertEqual(self.postgres.run(sql + ';\n', self), (0, ''))
        for copy in (self.root / 'data').glob('filestore/*.pre'):
            shutil.rmtree(copy)
        self.pool.grace.unlink()
        self.assertEqual(self.kept_snapshot_databases(), [])

    def test_the_readme_names_the_copies_of_a_lost_record_as_the_release_does(self):
        section, pattern = self.damaged_grace_section()
        for name in ('tenant_one', 'liwan_control'):
            self.assertRegex(databases.snapshot_name(name), pattern)
            self.assertNotRegex(name, pattern)
        self.assertIn('/filestore/*' + databases.FILESTORE_SNAPSHOT_SUFFIX, section)
        self.assertIn(f'docker exec {release.CONTROL_PROJECT}-control-db-1 psql -U {release.CONTROL_DB_USER} -d postgres', section)
        self.assertIn(f'-db-1 psql -U {release.POSTGRES_ADMIN_ROLE} -d postgres', section)
        self.committed()
        self.pool.grace.write_text('x')
        self.drop_by_hand_as_the_readme_says()
        self.assertLessEqual({'tenant_one', 'liwan_control'}, self.postgres.databases)
        self.assertEqual(self.prune_snapshots(), release.EXIT_OK)
        self.assertEqual(self.result(), 'nothing to do: no snapshots are kept')

    def damage_the_grace_record(self, damage):
        record = self.grace()
        if callable(damage):
            damage(record)
            release.write_json(self.pool.grace, record)
        else:
            self.pool.grace.write_text(damage)

    DAMAGED_GRACE = {
        'not JSON': 'x', 'not an object': '[]', 'an empty object': '{}',
        **{f'no {field}': lambda record, field=field: record.pop(field) for field in (
            'commit', 'ref', 'previous', 'previousReleaseEnv', 'committedAt', 'expiresAt', 'tenants', 'snapshots', 'access')},
        'an expiry that is no time': lambda record: record.update(expiresAt='soon'),
        'an expiry that is a number': lambda record: record.update(expiresAt=5),
        'an expiry without a zone': lambda record: record.update(expiresAt='2026-12-13T10:00:00'),
        'a previous release without its commit': lambda record: record['previous'].pop('commit'),
        'no snapshot of one database': lambda record: record['snapshots'].pop('liwan_control'),
        'a snapshot without its oid': lambda record: record['snapshots']['tenant_one'].pop('oid'),
        'a snapshot of no tenant': lambda record: record['tenants'].clear(),
        'a tenant without its database': lambda record: record['tenants'][0].pop('database'),
        'a filestore that is not the tenant\'s': lambda record: record['tenants'][0].update(filestore='/srv/other'),
        'no access of one database': lambda record: record['access'].pop('tenant_one'),
        'a bound list that is none': lambda record: record.update(bound='tenant_one'),
        'a token that is none': lambda record: record.update(copiesToken='x')}

    def test_a_grace_record_that_cannot_be_read_never_hides_an_unfinished_run(self):
        for name in ('not JSON', 'an empty object', 'no expiresAt', 'an expiry without a zone', 'no snapshots'):
            with self.subTest(name):
                self.setUp()
                self.committed()
                self.interrupted('upgrading')
                self.damage_the_grace_record(self.DAMAGED_GRACE[name])
                commands = self.assert_prune_is_refused_for_the_run('is unfinished in phase upgrading', f'{self.pool.grace} is not a usable record')
                self.assertEqual([command[0] for command in commands], ['run', 'rollback'])

    def test_a_grace_record_that_cannot_be_read_is_refused_by_its_file_and_drops_nothing(self):
        emergency = ('emergency-restore', '--environment', 'staging', '--release', NEW)
        for name, damage in self.DAMAGED_GRACE.items():
            self.setUp()
            self.committed()
            self.pass_hours(100)
            self.damage_the_grace_record(damage)
            stops, damaged = len(self.worker_mutations()), self.pool.grace.read_bytes()
            for argv in (('prune-snapshots', '--environment', 'staging'), ('run', '--environment', 'staging'), emergency):
                with self.subTest(name, command=argv[0]):
                    self.assertEqual(self.main(*argv), release.EXIT_REFUSED)
                    self.assertEqual(self.result(), 'refused grace_record_invalid')
                    self.assertIn(f'{self.pool.grace} is not a usable record', self.last_detail())
                    self.assert_every_copy_is_kept('tenant_one')
                    self.assertEqual((self.served(), len(self.worker_mutations()), self.pool.grace.read_bytes()), (NEW, stops, damaged))

    def test_a_resumed_prepare_refuses_a_damaged_grace_record_and_ends_the_run(self):
        for name in ('not JSON', 'no commit', 'no snapshots'):
            with self.subTest(name):
                self.setUp()
                self.committed()
                self.tags['release/19.0.1.0.8'] = self.THIRD
                self.document = document(self.THIRD)
                self.add_config(f'{release.STAGING_MAINTENANCE_COMMIT_KEY}={self.THIRD}\n')
                with mock.patch.object(release.Releaser, 'prepare', side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                    self.main()
                self.damage_the_grace_record(self.DAMAGED_GRACE[name])
                self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused grace_record_invalid')
                self.assert_every_copy_is_kept('tenant_one')
                self.assertEqual((self.served(), self.worker_running, (self.state / 'run.json').exists()), (NEW, True, False))

    def test_every_record_the_release_writes_is_usable(self):
        for tenants in (1, 2):
            for hours, bound in (('1', True), ('720', False)):
                with self.subTest(tenants=tenants, hours=hours, bound=bound):
                    self.setUp()
                    if tenants == 2:
                        self.two_tenants()
                    self.append_config(f'{release.GRACE_HOURS_KEY}={hours}')
                    self.committed()
                    if not bound:
                        self.without_bound(self.pool.grace)
                    self.assertEqual(release.grace_problems(self.grace()), [])

    def test_status_reports_a_damaged_grace_record_and_everything_else(self):
        for name, damage in self.DAMAGED_GRACE.items():
            with self.subTest(name):
                self.setUp()
                self.committed()
                release.write_json(self.state / 'run.json', {'commit': self.THIRD, 'ref': 'refs/tags/x', 'phase': 'captured', 'updatedAt': self.clock,
                                                             'previous': None})
                release.write_json(self.state / 'halted.json', {'reason': 'some_reason', 'commit': NEW})
                self.damage_the_grace_record(damage)
                with mock.patch('sys.stdout', new=io.StringIO()) as out:
                    self.assertEqual(self.main('status', '--environment', 'staging'), release.EXIT_HALTED)
                entry = json.loads(out.getvalue())['pools']['default']
                self.assertEqual((entry['served']['commit'], entry['run']['phase'], entry['halted']['reason']), (NEW, 'captured', 'some_reason'))
                self.assertEqual(list(entry['grace']), ['invalid'])
                self.assertIn(f'{self.pool.grace} is not a usable record', entry['grace']['invalid'])

    def replace_a_copy_by_a_link(self):
        """The copy of ``tenant_one`` is a link to a folder that is not the release's."""
        copy, target = self.filestore('tenant_one').resolve().with_name('tenant_one.pre'), self.root / 'elsewhere'
        target.mkdir()
        (target / 'f').write_text('not a copy')
        shutil.rmtree(copy)
        copy.symlink_to(target)
        return copy, target

    def test_a_copy_that_became_a_link_is_named_and_neither_it_nor_its_target_is_removed(self):
        self.expired()
        copy, target = self.replace_a_copy_by_a_link()
        self.assert_moved_to_the_list('something else has its name', copy.name)
        self.assertTrue(copy.is_symlink())
        self.assertEqual((target / 'f').read_text(), 'not a copy')
        copy.unlink()
        self.assert_the_list_settles_itself()

    def test_anything_but_a_folder_at_a_name_the_snapshot_needs_ends_the_next_release_before_anything_stops(self):
        """Recorded or not, dangling or not: the snapshot would fail on it with the site stopped."""
        makes = {'a link': lambda copy: copy.symlink_to(self.root), 'a dangling link': lambda copy: copy.symlink_to(self.root / 'nowhere'),
                 'a file': lambda copy: copy.write_text('x')}
        for name, make in makes.items():
            for recorded in (False, True):
                for hours in ((0, 24) if recorded else (0,)):
                    with self.subTest(name, recorded=recorded, hours=hours):
                        self.setUp()
                        copy = (self.root / 'data/filestore').resolve() / 'tenant_one.pre'
                        serving = OLD
                        if recorded:
                            self.committed()
                            self.pass_hours(hours)
                            self.next_release_is_there()
                            shutil.rmtree(copy)
                            serving = NEW
                        make(copy)
                        stops = len(self.compose_stops())
                        self.assertEqual((self.main(), self.result()), (release.EXIT_FAILED, 'rolled back snapshot_grace_drop_failed'))
                        self.assertIn(f'{copy} stands in the way of the snapshot: it is not a folder', self.log_stream.getvalue())
                        self.assertEqual((self.served(), len(self.compose_stops()), self.worker_running), (serving, stops, True))
                        self.assertTrue(os.path.lexists(copy))
                        copy.unlink()
                        self.main('rollback', '--environment', 'staging')
                        self.assertEqual(self.main(), release.EXIT_OK, self.result())

    def test_a_commit_that_keeps_nothing_and_cannot_remove_a_copy_is_committed_and_lists_it(self):
        self.freeze_time()
        self.append_config(f'{release.GRACE_HOURS_KEY}=0')
        with self.removing_entry('f', self.removal_denied):
            self.assertEqual((self.main(), self.result()), (release.EXIT_OK, f'committed {NEW}'))
            self.assertIn('tenant_one.pre: it is there and could not be removed (denied)', self.log_stream.getvalue())
            self.assertFalse((self.state / 'run.json').exists())
            self.assertEqual((list(self.unsettled()), self.kept_snapshot_databases()), (['tenant_one.pre'], []))
            self.assertEqual(self.prune_snapshots(), release.EXIT_FAILED)
        self.assert_the_list_settles_itself()

    def test_a_snapshot_database_that_cannot_be_dropped_is_named_and_listed_until_it_can(self):
        copy = databases.snapshot_name('tenant_one')

        def docker_is_missing(argv, stdin):
            if stdin.startswith(f'DROP DATABASE "{copy}"'):
                raise FileNotFoundError(errno.ENOENT, 'No such file or directory', 'docker')

        for name, undroppable, hook in (('refused by the server', {copy}, None), ('no docker', set(), docker_is_missing)):
            with self.subTest(name):
                self.setUp()
                self.expired()
                self.undroppable, self.on_command = undroppable, hook
                self.assert_moved_to_the_list('it is there and could not be removed', copy)
                self.assertEqual(self.kept_snapshot_databases(), [copy])
                self.undroppable, self.on_command = set(), None
                self.assert_the_list_settles_itself()

    def never_released(self, *, current):
        """A host that was brought up but where the release command never ran: a config, no state directory."""
        self.first_deploy()
        shutil.rmtree(self.paths.state_root)
        if not current:
            self.paths.current.unlink()

    def first_run(self):
        """The first ``run`` of a host: how it ends, the commands it runs and the state it leaves, without this test's own folder."""
        before = len(self.runner.calls)
        code = self.main()
        commands = [re.sub(r'(tmp|proof-|rehearsal_|drop_)[A-Za-z0-9_]{8,}', r'\1', ' '.join(call).replace(str(self.root), ''))
                    for call in self.runner.calls[before:]]
        entries = {str(path.relative_to(self.root)): stat.S_IMODE(path.lstat().st_mode)
                   for path in self.paths.state_root.rglob('*') if 'repo.git' not in path.parts}
        return code, self.result(), commands, entries, os.readlink(self.pool.current).replace(str(self.root), '')

    def test_a_prune_on_a_host_that_never_released_has_nothing_to_do_and_changes_nothing_of_the_first_run(self):
        for current in (True, False):
            with self.subTest(current=current):
                self.never_released(current=current)
                expected = self.first_run()
                self.assertEqual(expected[:2], (release.EXIT_OK, f'committed {NEW}'))
                self.setUp()
                self.never_released(current=current)
                for _hour in range(2):
                    self.assertEqual(self.prune_snapshots(), release.EXIT_OK)
                    self.assertEqual(self.result(), f'nothing to do: {self.state} records no release')
                self.assertEqual(self.runner.calls, [])
                self.assertFalse((self.state / 'served.json').exists() or (self.state / 'run.json').exists())
                self.assertEqual(self.first_run(), expected)
            self.setUp()

    def test_a_prune_without_the_release_config_is_refused_and_makes_no_state(self):
        self.never_released(current=True)
        (self.paths.config_root / 'staging.env').unlink()
        self.assertEqual(self.prune_snapshots(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused missing_config')
        self.assertFalse(self.paths.state_root.exists())

    def test_an_unexpired_record_is_superseded_by_the_next_release_before_its_snapshot_and_the_disk_check(self):
        self.committed()
        first = self.grace()
        self.tags['release/19.0.1.0.8'] = self.THIRD
        self.document = document(self.THIRD)
        self.add_config(f'{release.STAGING_MAINTENANCE_COMMIT_KEY}={self.THIRD}\n')
        self.expected_worker_commit = self.THIRD
        start = len(self.sql)
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.served(), self.THIRD)
        later = self.sql[start:]
        drop = next(index for index, sql in enumerate(later) if sql.startswith('DROP DATABASE "liwan_pre_'))
        self.assertLess(drop, next(index for index, sql in enumerate(later) if 'pg_database_size' in sql))
        self.assertLess(drop, next(index for index, sql in enumerate(later) if 'CREATE DATABASE "liwan_pre_' in sql))
        self.assertIn(f'dropping the snapshots kept for {NEW}', self.log_stream.getvalue())
        record = self.grace()
        self.assertEqual((record['commit'], record['previous']['commit']), (self.THIRD, NEW))
        self.assertNotEqual(record['snapshots']['tenant_one']['oid'], first['snapshots']['tenant_one']['oid'])
        self.assertEqual(self.kept_snapshot_databases(), sorted(databases.snapshot_name(name) for name in record['snapshots']))

    def test_status_lists_the_kept_snapshots_of_every_pool(self):
        self.assertIsNone(self.status()['grace'])
        self.committed()
        self.assertEqual(self.status()['grace'], {
            'commit': NEW, 'previous': OLD, 'snapshots': ['liwan_control', 'tenant_one'],
            'committedAt': '2026-12-12T10:00:00+00:00', 'expiresAt': '2026-12-13T10:00:00+00:00'})

    def test_the_prune_and_the_kept_commits_keep_the_release_an_emergency_restore_would_start(self):
        self.committed()
        record = self.grace()
        self.pool.grace.unlink()
        releaser = release.Releaser('staging', release.load_config(self.paths, 'staging'), self.paths, self.runner,
                                    make_log([USER, TOKEN], self.log_stream), self.environ, self.machine,
                                    plan=self.plan, pool=self.pool)
        (self.paths.releases / ANCIENT).mkdir()
        release.write_json(self.state / f'releases/{ANCIENT}.json', {'images': []})
        run = {'commit': NEW, 'previous': {'commit': OLD}}
        self.assertNotIn(ANCIENT, releaser.kept_commits(run))
        release.write_json(self.pool.grace, {**record, 'previous': {**record['previous'], 'commit': ANCIENT}})
        self.assertIn(ANCIENT, releaser.kept_commits(run))
        releaser.prune(run)
        self.assertTrue((self.paths.releases / ANCIENT).exists() and (self.state / f'releases/{ANCIENT}.json').exists())
        self.pool.grace.unlink()
        releaser.prune(run)
        self.assertFalse((self.paths.releases / ANCIENT).exists() or (self.state / f'releases/{ANCIENT}.json').exists())

    def without_bound(self, path):
        record = release.read_json(path)
        del record['bound']
        release.write_json(path, record)

    def registry_reads(self):
        return [call for call in self.runner.calls if call[0] == 'node' and '--databases' in call]

    def test_a_run_record_without_the_bound_list_reads_the_registry_once_where_the_capture_needs_it(self):
        self.serve(OLD)
        self.interrupted('quiescing')
        self.without_bound(self.state / 'run.json')
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.served(), NEW)
        self.assertEqual(len(self.registry_reads()), 1)  # the transition read: the inventory already ran, so this is the only one
        self.assertIn("'tenant_one'", self.assertion_statements()[0])

    def test_a_rollback_of_a_run_record_without_the_bound_list_starts_the_database_with_the_registry_list(self):
        self.serve(OLD)
        self.interrupted('upgrading')
        self.without_bound(self.state / 'run.json')
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back interrupted')
        self.assertEqual(self.served(), OLD)
        self.assertEqual(len(self.registry_reads()), 1)
        self.assertIn("'tenant_one'", self.assertion_statements()[-1])

    def test_a_run_record_without_the_bound_list_is_refused_with_a_named_reason_before_the_rollback_changes_anything(self):
        self.serve(OLD)
        self.interrupted('upgrading')
        self.without_bound(self.state / 'run.json')
        unreadable = release.ReleaseError('tenant_registry_unavailable')
        before, sql_before = len(self.runner.calls), len(self.runner.stdins)
        for command in ((), ('rollback', '--environment', 'staging')):  # the scheduled resume and the operator's rollback
            with mock.patch.object(release.Releaser, 'bound_databases', side_effect=unreadable):
                self.assertEqual(self.main(*command), release.EXIT_REFUSED)
            self.assertEqual(self.result(), 'refused bound_databases_unreadable')
        self.assertFalse([call for call in self.runner.calls[before:] if ('compose' in call and 'stop' in call)
                          or call[:2] in (['systemctl', 'stop'], ['systemctl', 'start'])])
        self.assertFalse([sql for sql in self.runner.stdins[sql_before:]
                          if sql and ('RENAME TO' in sql or 'DROP DATABASE' in sql or 'ALLOW_CONNECTIONS' in sql)])
        self.assertEqual(release.read_json(self.state / 'run.json')['phase'], 'upgrading')  # untouched, still resumable
        self.assertFalse((self.state / 'halted.json').exists() or (self.state / 'failed.json').exists())
        self.assertEqual(self.main(), release.EXIT_FAILED)  # the registry answers again: the same record rolls back
        self.assertEqual(self.result(), 'rolled back interrupted')
        self.assertEqual(self.served(), OLD)

    # --- the emergency restore ---------------------------------------------------------------------------------
    def emergency(self, name=NEW, *extra):
        return self.main('emergency-restore', '--environment', 'staging', '--release', name, *extra)

    def assert_refused_and_untouched(self, reason, name=NEW, kept=True):
        """The command named its reason, stopped nothing, changed no database and left the record where it was."""
        before, sql_before = len(self.runner.calls), len(self.runner.stdins)
        self.assertEqual(self.emergency(name), release.EXIT_REFUSED)
        self.assertEqual(self.result(), f'refused {reason}')
        self.assertFalse([call for call in self.runner.calls[before:] if ('compose' in call and 'stop' in call)
                          or call[:2] in (['systemctl', 'stop'], ['systemctl', 'start'])])
        self.assertFalse([sql for sql in self.runner.stdins[sql_before:]
                          if sql and ('RENAME TO' in sql or 'DROP DATABASE' in sql or 'ALLOW_CONNECTIONS' in sql)])
        self.assertNotIn('WARNING', self.log_stream.getvalue())
        self.assertEqual(self.served(), NEW if kept else OLD)
        self.assertEqual(self.pool.grace.exists(), kept)
        self.assertFalse(self.pool.marker.exists() or (self.state / 'failed.json').exists())
        self.assertTrue(self.permit.exists())

    def test_the_emergency_restore_cannot_be_started_without_naming_the_release(self):
        before = len(self.runner.calls)
        self.assertEqual(self.main('emergency-restore', '--environment', 'staging'), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused release_required')
        self.assertEqual(self.main('run', '--environment', 'staging', '--release', NEW), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused release_not_allowed')
        self.assertEqual(self.main('rollback', '--environment', 'staging', '--release', NEW), release.EXIT_REFUSED)
        self.assertEqual(len(self.runner.calls), before)

    def test_the_emergency_restore_is_refused_without_a_kept_record(self):
        self.assert_refused_and_untouched('no_grace_record', kept=False)

    def test_the_emergency_restore_is_refused_for_a_release_the_record_does_not_name(self):
        self.committed()
        for name in (OLD, self.THIRD, NEW[:7], 'release/19.0.1.0.6', 'release/19.0.1.0.7 ', ''):
            with self.subTest(release=name):
                self.assert_refused_and_untouched('grace_release_mismatch', name)

    def test_the_emergency_restore_is_refused_when_the_period_has_ended(self):
        self.committed()
        self.pass_hours(24)  # the period ends at the second its record names
        self.assert_refused_and_untouched('grace_expired')

    def test_the_emergency_restore_is_refused_while_a_run_is_unfinished(self):
        self.committed()
        release.write_json(self.state / 'run.json', {'commit': self.THIRD, 'phase': 'verified', 'previous': None})
        self.assert_refused_and_untouched('run_unfinished')

    def test_the_emergency_restore_is_refused_while_a_halt_record_exists(self):
        self.committed()
        release.write_json(self.state / 'halted.json', {'commit': NEW, 'phase': 'upgrading', 'reason': 'x', 'event': 'e', 'at': 'now'})
        self.assert_refused_and_untouched('halt_record_present')
        self.assertTrue((self.state / 'halted.json').exists())

    def test_the_emergency_restore_is_refused_when_the_registry_holds_a_tenant_the_snapshots_lack(self):
        self.committed()
        self.tenant_names = ['tenant_one', 'tenant_two']
        self.assert_refused_and_untouched('tenant_created_since')
        self.assertIn('the registry holds t2', self.log_stream.getvalue())

    def test_the_emergency_restore_is_refused_when_a_kept_snapshot_is_gone(self):
        self.committed()
        snapshot = databases.snapshot_name('liwan_control')
        self.postgres.databases.discard(snapshot)
        self.assert_refused_and_untouched('grace_snapshots_missing')
        self.postgres.databases.add(snapshot)
        shutil.rmtree(self.filestore('tenant_one').with_name('tenant_one.pre'))
        self.assert_refused_and_untouched('grace_snapshots_missing')

    def test_the_emergency_restore_swaps_every_database_and_filestore_back_and_serves_the_previous_release(self):
        self.two_tenants()
        self.committed()
        record = self.grace()
        (self.filestore('tenant_one') / 'f').write_text('written after the commit')
        self.assertEqual(self.emergency(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back emergency_restore')
        warning = next(line for line in self.log_stream.getvalue().splitlines() if 'WARNING' in line)
        self.assertIn(f'restoring {OLD} discards everything written since {record["committedAt"]}', warning)
        self.assertIn('control database (subscriptions, tenants created since)', warning)
        for database, snapshot in record['snapshots'].items():  # the snapshots are the live databases now
            self.assertEqual(self.postgres.oid(database), snapshot['oid'])
        self.assertEqual(self.kept_snapshot_databases(), [])
        for name in ('tenant_one', 'tenant_two'):
            self.assertEqual((self.filestore(name) / 'f').read_text(), 'old')
            self.assertFalse(self.filestore(name).with_name(name + '.pre').exists())
        self.assertEqual(release.read_json(self.state / 'served.json'), record['previous'])
        self.assertEqual(self.served(), OLD)
        self.assertEqual(os.readlink(self.paths.current), str(self.paths.releases / OLD))
        self.assertEqual(os.readlink(self.pool.current), str(self.paths.releases / OLD))
        self.assertEqual((self.state / 'release.env').read_text(), record['previousReleaseEnv'])
        failed = json.loads((self.state / 'failed.json').read_text())
        self.assertEqual((failed['commit'], failed['reason']), (NEW, 'emergency_restore'))
        self.assertFalse(self.pool.grace.exists() or (self.state / 'run.json').exists() or (self.state / 'halted.json').exists()
                         or self.pool.marker.exists())
        self.assertEqual(json.loads(self.permit.read_text())['commit'], OLD)
        self.assertEqual(json.loads(self.permit.read_text())['state'], 'rolled_back')
        self.assertEqual(self.alert_events(), ['deploy_failed'])
        self.assertEqual(self.runner.reachable['proxy'], OLD)
        self.assertEqual(self.main(), release.EXIT_HALTED)  # the restored-from release is not applied again by itself
        self.assertEqual(self.result(), f'nothing to do: {NEW} failed before (emergency_restore); run "rollback" to try it again')

    def test_the_emergency_restore_of_a_record_without_the_bound_list_reads_the_registry_once(self):
        self.two_tenants()
        self.committed()
        self.without_bound(self.pool.grace)
        before = len(self.registry_reads())
        self.assertEqual(self.emergency(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back emergency_restore')
        self.assertEqual(self.served(), OLD)
        self.assertEqual(len(self.registry_reads()) - before, 1)
        self.assertIn("ARRAY['tenant_one', 'tenant_two']", self.assertion_statements()[-1])

    def test_the_emergency_restore_of_a_record_without_the_bound_list_is_refused_when_the_registry_cannot_be_read(self):
        self.two_tenants()
        self.committed()
        self.without_bound(self.pool.grace)
        unreadable = release.ReleaseError('tenant_registry_unavailable')
        with mock.patch.object(release.Releaser, 'bound_databases', side_effect=unreadable):
            self.assert_refused_and_untouched('bound_databases_unreadable')

    def test_the_emergency_restore_is_refused_when_a_database_the_snapshots_do_not_bind_holds_connect(self):
        self.committed()
        self.retired_names = ['tenant_late']  # created and retired in the grace period: the registry binds it, the kept list lacks it
        self.stray_databases = {'tenant_late'}
        before, sql_before = len(self.runner.calls), len(self.runner.stdins)
        self.assertEqual(self.emergency(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused runtime_role_rejected')
        self.assertIn("ARRAY['tenant_one']", self.assertion_statements()[-1])
        self.assertIn('unbound_database_granted', self.assertion_statements()[-1])
        self.assertFalse([call for call in self.runner.calls[before:] if 'compose' in call and 'stop' in call])
        self.assertFalse([sql for sql in self.runner.stdins[sql_before:]
                          if sql and ('RENAME TO' in sql or 'DROP DATABASE' in sql or 'ALLOW_CONNECTIONS' in sql)])
        self.assertEqual(self.served(), NEW)
        self.assertTrue(self.pool.grace.exists() and self.kept_snapshot_databases())
        self.assertFalse((self.state / 'run.json').exists() or (self.state / 'halted.json').exists()
                         or (self.state / 'failed.json').exists() or self.pool.marker.exists())
        permit = release.read_json(self.permit)
        self.assertEqual((permit['commit'], permit['state']), (NEW, 'committed'))  # the worker has its permit back
        self.assertTrue(self.worker_running)
        self.assertNotIn('WARNING', self.log_stream.getvalue())
        self.assert_all_lockable()

    def test_the_emergency_restore_accepts_the_tag_of_the_release(self):
        self.committed()
        self.assertEqual(self.emergency('release/19.0.1.0.7'), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back emergency_restore')
        self.assertEqual(self.served(), OLD)

    def test_the_emergency_restore_is_refused_for_an_unknown_pool(self):
        self.committed()
        self.assertEqual(self.emergency(NEW, '--pool', 'other'), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused unknown_pool')

    def test_a_failure_in_the_middle_of_an_emergency_restore_halts_in_maintenance_and_rollback_finishes_it(self):
        self.committed()
        record = self.grace()
        self.fail_restore_render = True  # the previous release's shared compose file cannot be rendered
        self.assertEqual(self.emergency(), release.EXIT_ROLLBACK_FAILED)
        self.assertEqual(self.result(), 'halted shared_compose_render_failed')
        self.assertTrue((self.state / 'halted.json').exists() and self.pool.marker.exists())
        self.assertFalse(self.permit.exists())
        self.assertEqual(release.read_json(self.state / 'run.json')['phase'], 'rolling_back')
        self.assertTrue(release.read_json(self.state / 'run.json')['emergency'])
        self.assertEqual(self.served(), NEW)  # served.json moves only once the data is back and the config rendered
        swaps = len(self.renames())
        self.assertEqual(self.main('run', '--environment', 'staging'), release.EXIT_HALTED)  # the halt blocks the next run
        self.fail_restore_render = False
        self.assertEqual(self.main('rollback', '--environment', 'staging'), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back emergency_restore')
        self.assertEqual(len(self.renames()), swaps)  # the data was swapped once; the second pass only finished the rest
        self.assertEqual(release.read_json(self.state / 'served.json'), record['previous'])
        self.assertFalse(self.pool.grace.exists() or (self.state / 'run.json').exists() or (self.state / 'halted.json').exists()
                         or self.pool.marker.exists())
        self.assertEqual(json.loads((self.state / 'failed.json').read_text())['commit'], NEW)
        self.assertEqual(self.kept_snapshot_databases(), [])
        self.assertEqual(json.loads(self.permit.read_text())['commit'], OLD)


    def delete_tenant_two(self):
        """What the deletion path does: the live database goes and the registry stops listing the tenant."""
        self.postgres.databases.discard('tenant_two')
        self.tenant_names = ['tenant_one']

    def test_a_tenant_deleted_inside_the_period_does_not_stop_the_drop_of_the_kept_snapshots(self):
        self.two_tenants()
        self.committed()
        self.delete_tenant_two()
        self.pass_hours(24)
        self.assertEqual(self.prune_snapshots(), release.EXIT_OK)
        self.assertEqual(self.result(), f'pruned the snapshots of {OLD}')
        self.assertEqual(self.kept_snapshot_databases(), [])  # the deleted tenant's copy goes with the rest
        self.assertFalse(self.filestore('tenant_two').with_name('tenant_two.pre').exists())
        self.assertFalse(self.pool.grace.exists())

    def test_a_tenant_deleted_inside_the_period_does_not_stop_the_next_run(self):
        self.two_tenants()
        self.committed()
        self.delete_tenant_two()
        self.pass_hours(24)
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.result(), f'nothing to do: serving {NEW}')
        self.assertEqual(self.kept_snapshot_databases(), [])
        self.assertFalse(self.pool.grace.exists())

    def test_a_tenant_deleted_inside_the_period_does_not_stop_the_next_release_either(self):
        self.two_tenants()
        self.committed()
        self.delete_tenant_two()
        self.tags['release/19.0.1.0.8'] = self.THIRD
        self.document = document(self.THIRD)
        self.add_config(f'{release.STAGING_MAINTENANCE_COMMIT_KEY}={self.THIRD}\n')
        self.expected_worker_commit = self.THIRD
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.served(), self.THIRD)
        self.assertEqual(sorted(self.grace()['snapshots']), ['liwan_control', 'tenant_one'])
        self.assertEqual(self.kept_snapshot_databases(), sorted(databases.snapshot_name(name) for name in ('liwan_control', 'tenant_one')))

    def remove_copies_of_tenant_two(self):
        """A snapshot of a deleted tenant that is gone before the release drops it."""
        self.postgres.databases.discard(databases.snapshot_name('tenant_two'))
        shutil.rmtree(self.filestore('tenant_two').with_name('tenant_two.pre'))

    @staticmethod
    def removal_denied(_unlink, *_args, **_kwargs):
        raise PermissionError(errno.EACCES, 'denied')

    @contextlib.contextmanager
    def removing_entry(self, name, act):
        """``act(unlink, *args, **kwargs)`` runs instead of the unlink of every entry called ``name`` inside a removed folder."""
        unlink = os.unlink

        def patched(path, *args, **kwargs):
            if kwargs.get('dir_fd') is not None and path == name:
                return act(unlink, path, *args, **kwargs)
            return unlink(path, *args, **kwargs)

        with mock.patch.object(os, 'unlink', patched):
            yield

    def test_dropping_the_kept_snapshots_accepts_a_copy_that_is_already_gone(self):
        self.two_tenants()
        self.committed()
        copy = self.filestore('tenant_one').with_name('tenant_one.pre')
        (copy / 'nested').mkdir()
        for path in (copy / 'e', copy / 'g', copy / 'nested/f'):
            path.write_text('old')
        self.delete_tenant_two()
        self.remove_copies_of_tenant_two()
        self.pass_hours(24)

        def gone_meanwhile(unlink, *args, **kwargs):
            unlink(*args, **kwargs)
            unlink(*args, **kwargs)  # another process was first: this one finds nothing

        with self.removing_entry('f', gone_meanwhile):
            self.assertEqual(self.prune_snapshots(), release.EXIT_OK)
        self.assertEqual(self.result(), f'pruned the snapshots of {OLD}')
        self.assertFalse(copy.exists())  # one vanished entry does not leave the rest of the folder behind
        self.assertEqual(self.kept_snapshot_databases(), [])
        self.assertFalse(self.pool.grace.exists())

    # --- the token that marks the places of the copies --------------------------------------------------------
    def test_the_token_is_journaled_and_written_before_any_copy_and_before_anything_but_the_worker_stops(self):
        self.two_tenants()
        seen = []

        def watch(argv, stdin):
            if 'INSERT INTO public.liwan_release_copies' in stdin:
                run = self.phase_record()
                seen.append((run['phase'], run['copiesToken'] in stdin, len(self.compose_stops()), self.kept_snapshot_databases()))
        self.on_command = watch
        self.committed()
        self.assertEqual(seen, [('quiescing', True, 0, [])] * 2)  # the tenant cluster and the control cluster
        token = self.grace()['copiesToken']
        self.assertEqual((self.postgres.tokens, self.token_files()), ({token}, [token]))
        mark = self.root / 'data/filestore' / f'.liwan-copies-{token}'
        self.assertEqual((stat.S_IMODE(mark.stat().st_mode), mark.stat().st_size), (0o600, 0))

    def test_a_token_no_record_names_goes_with_the_next_one_and_a_listed_one_stays(self):
        self.expired()
        first = self.grace()['copiesToken']
        with self.removing_entry('f', self.removal_denied):
            self.prune_snapshots()
        self.next_release_is_there()
        self.delete_tenant_one_of_two()
        with self.removing_entry('f', self.removal_denied):
            self.assertEqual(self.main(), release.EXIT_OK, self.result())
        second = self.grace()['copiesToken']
        self.assertEqual((self.postgres.tokens, self.token_files()), ({first, second}, sorted((first, second))))
        self.assertEqual(self.prune_snapshots(), release.EXIT_OK)  # the listed copy goes, and with it the last name of the first token
        (self.root / 'data/filestore' / f'.liwan-copies-{"d" * 32}').mkdir()  # the Odoo user can make one, and it stops nothing
        self.tags['release/19.0.1.0.9'] = 'f' * 40
        self.document, self.expected_worker_commit = document('f' * 40), 'f' * 40
        self.add_config(f'{release.STAGING_MAINTENANCE_COMMIT_KEY}={"f" * 40}\n')
        self.assertEqual(self.main(), release.EXIT_OK, self.result())
        third = self.grace()['copiesToken']
        self.assertEqual((self.postgres.tokens, self.token_files(), len({first, second, third})), ({third}, sorted((third, 'd' * 32)), 3))

    def delete_tenant_one_of_two(self):
        """The live workspace of ``tenant_one`` goes and its kept copies stay: a deletion could not remove them."""
        self.postgres.databases.discard('tenant_one')
        self.tenant_names = ['tenant_two']

    def test_a_token_that_cannot_be_written_ends_the_run_without_downtime(self):
        def refuse(_argv, stdin):
            if 'public.liwan_release_copies' in stdin:
                raise CommandFailed(['docker'], 1)

        def link_the_folder():
            folder = (self.root / 'data/filestore').resolve()
            folder.rename(folder.with_name('real'))
            folder.symlink_to(folder.with_name('real'))

        def mend_the_folder():
            folder = self.root.resolve() / 'data/filestore'
            folder.unlink()
            folder.with_name('real').rename(folder)

        for name, spoil, mend in (('the database', lambda: setattr(self, 'on_command', refuse), lambda: setattr(self, 'on_command', None)),
                                  ('the folder', lambda: self.once_at(lambda _argv, stdin: 'public.liwan_release_copies' in stdin, link_the_folder), mend_the_folder)):
            with self.subTest(name):
                self.setUp()
                spoil()
                self.assertEqual((self.main(), self.result()), (release.EXIT_FAILED, 'rolled back copies_token_not_written'))
                self.assertEqual((self.served(), self.compose_stops(), self.kept_snapshot_databases(), self.worker_running), (OLD, [], [], True))
                mend()
                self.assertEqual(self.main('rollback', '--environment', 'staging'), release.EXIT_OK)
                self.assertEqual((self.main(), self.result()), (release.EXIT_OK, f'committed {NEW}'))

    def test_a_run_resumed_before_its_copies_keeps_its_token(self):
        self.once_at(lambda _argv, stdin: 'public.liwan_release_copies' in stdin, mock.Mock(side_effect=KeyboardInterrupt))
        with self.assertRaises(KeyboardInterrupt):
            self.main()
        token = self.phase_record()['copiesToken']
        self.committed()
        self.assertEqual((self.grace()['copiesToken'], self.token_files()), (token, [token]))

    def test_a_first_deploy_makes_no_copy_and_writes_no_token(self):
        self.first_deploy()
        self.assertEqual(self.main(), release.EXIT_OK, self.result())
        self.assertEqual((self.postgres.tokens, self.token_files()), (None, []))

    def test_a_token_the_odoo_user_deleted_stops_no_emergency_restore(self):
        self.committed()
        for path in (self.root / 'data/filestore').glob('.liwan-copies-*'):
            path.unlink()
        self.postgres.tokens = None
        self.assertEqual((self.emergency(), self.result()), (release.EXIT_FAILED, 'rolled back emergency_restore'))
        self.assertEqual((self.served(), self.kept_snapshot_databases()), (OLD, []))

    # --- the state table of the kept copies (README, "A copy that is not settled"): one test per cell ----------
    # How the copy of tenant_two comes into each row. "without the token": the place does not show the token of the record.
    WAYS = {
        'ours': {'database': ('at its name',), 'files': ('at its name', 'renamed by a deletion')},
        'other': {'database': ('something else has the name',), 'files': ('something else has the name',)},
        'gone': {'database': ('removed', 'swapped in'), 'files': ('removed',)},
        'unknown': {'database': ('removed, without the token', 'there, without the token', 'renamed by hand'),
                    'files': ('removed, without the token', 'there, without the token')},
        'no_token': {'database': ('removed',), 'files': ('removed',)}}

    def ways(self, row, *without):
        return [(kind, how) for kind, hows in self.WAYS[row].items() for how in hows if how not in without]

    def number_there(self, kind):
        """The number of what has the exact name of the copy of tenant_two."""
        if kind == 'database':
            name = databases.snapshot_name('tenant_two')
            return self.postgres.oid(name) if name in self.postgres.databases else None
        copy = self.filestore('tenant_two').with_name('tenant_two.pre')
        return copy.stat().st_ino if copy.exists() else None

    def arrange(self, kind, how):
        postgres, name, copy = self.postgres, databases.snapshot_name('tenant_two'), self.filestore('tenant_two').with_name('tenant_two.pre')
        if how.endswith('without the token'):
            if kind == 'database':
                postgres.tokens = set()
            else:
                for path in copy.parent.glob('.liwan-copies-*'):
                    path.unlink()
        if how.startswith('removed'):
            postgres.databases.discard(name) if kind == 'database' else shutil.rmtree(copy)
        elif how == 'something else has the name':
            if kind == 'database':
                postgres.oids.pop(name)
            else:
                copy.rename(self.root / 'aside')
                copy.mkdir()
                (copy / 'f').write_text('not a copy')
        elif how in ('swapped in', 'renamed by hand'):
            postgres.databases.discard('tenant_two' if how == 'swapped in' else '')
            postgres.run(f'ALTER DATABASE "{name}" RENAME TO "{"tenant_two" if how == "swapped in" else "kept_aside"}";\n', self)
        elif how == 'renamed by a deletion':
            copy.rename(self.renamed_by_a_deletion(copy))

    def copy_name(self, kind):
        return databases.snapshot_name('tenant_two') if kind == 'database' else 'tenant_two.pre'

    def entries_of_tenant_two(self):
        return [name for name in self.unsettled() if name in (self.copy_name('database'), 'tenant_two.pre')]

    def each_way(self, row, *without):
        """A committed release with the copy of tenant_two brought into ``row``, once for every way there is."""
        for kind, how in self.ways(row, *without):
            with self.subTest(kind=kind, how=how):
                self.setUp()
                self.two_tenants()
                self.committed()
                if row == 'no_token':
                    self.damage_the_grace_record(lambda record: record.pop('copiesToken'))
                self.arrange(kind, how)
                self.check_way(kind, how)

    def assert_prune_drops_everything(self, row):
        def check(_kind, _how):
            self.pass_hours(24)
            self.assertEqual((self.prune_snapshots(), self.result()), (release.EXIT_OK, f'pruned the snapshots of {OLD}'))
            self.assertEqual((self.kept_snapshot_databases(), list((self.root / 'data/filestore').glob('*.pre*'))), ([], []))
            self.assertFalse(self.pool.grace.exists() or self.pool.unsettled.exists())
            self.assertIn('tenant_two', self.postgres.databases)
        self.check_way = check
        self.each_way(row)

    def assert_prune_lists_the_copy(self, row, reason):
        def check(kind, _how):
            there = self.number_there(kind)
            token = self.grace().get('copiesToken')
            self.pass_hours(24)
            self.assertEqual((self.prune_snapshots(), self.result()), (release.EXIT_FAILED, 'failed snapshot_grace_drop_failed'))
            entry = self.unsettled()[self.copy_name(kind)]
            self.assertEqual((entry['kind'], entry['workspace'], entry['token'], entry['commit'], entry['since']), (kind, 'tenant_two', token, NEW, self.clock))
            self.assertEqual(entry['id'], f'{self.copy_name(kind)}@{(token or NEW)[:12]}')
            self.assertRegex(self.log_stream.getvalue(), rf'unsettled copy {entry["id"]}, of tenant_two .*: .*{reason}.*{re.escape(self.settle_command(entry["id"]))}')
            self.assertEqual((self.number_there(kind), self.pool.grace.exists()), (there, False))
            self.assertEqual(self.entries_of_tenant_two(), [self.copy_name(kind)])
        self.check_way = check
        self.each_way(row)

    def test_cell_prune_ours(self):
        self.assert_prune_drops_everything('ours')

    def test_cell_prune_other(self):
        self.assert_prune_lists_the_copy('other', 'something else has its name')

    def test_cell_prune_gone(self):
        self.assert_prune_drops_everything('gone')

    def test_cell_prune_unknown(self):
        self.assert_prune_lists_the_copy('unknown', '(does not show the token of its release|has another name, and nothing shows)')

    def test_cell_prune_no_token(self):
        self.assert_prune_lists_the_copy('no_token', 'the record of the release says nothing about the place')

    def rolled_back_after(self, row, *without):
        """A run killed in the upgrade of tenant_two, its copy brought into ``row``, then the next command: yields what it left."""
        for kind, how in self.ways(row, 'renamed by a deletion', 'swapped in', *without):  # the worker is fenced: no deletion runs
            with self.subTest(kind=kind, how=how):
                self.setUp()
                self.two_tenants()
                self.once_at(lambda argv, _stdin: '-u' in argv and argv[argv.index('-d') + 1] == 'tenant_two', mock.Mock(side_effect=KeyboardInterrupt))
                with self.assertRaises(KeyboardInterrupt):
                    self.main()
                (self.filestore('tenant_two') / 'f').write_text('new')
                if row == 'no_token':
                    release.write_json(self.state / 'run.json', {key: value for key, value in self.phase_record().items() if key != 'copiesToken'})
                recorded = self.phase_record()['snapshots']['tenant_two']
                self.arrange(kind, how)
                there = self.number_there(kind)
                self.check_way(kind, how, recorded, there, self.main())

    def assert_swapped_in(self, _kind, _how, recorded, _there, code):
        self.assertEqual((code, self.result()), (release.EXIT_FAILED, 'rolled back interrupted'))
        self.assertEqual((self.postgres.oid('tenant_two'), self.filestore('tenant_two').stat().st_ino), (recorded['oid'], recorded['filestoreInode']))
        self.assertEqual((self.filestore('tenant_two') / 'f').read_text(), 'old')
        self.assertFalse((self.state / 'run.json').exists())

    def assert_not_swapped_in(self, kind, _how, recorded, there, code):
        reason = 'rollback_snapshot_missing' if kind == 'database' else 'rollback_filestore_missing'
        self.assertEqual((code, self.result()), (release.EXIT_ROLLBACK_FAILED, f'halted {reason}'))
        self.assertEqual((self.number_there(kind), self.phase_record()['phase']), (there, 'rolling_back'))
        self.assertEqual(self.postgres.oid('tenant_two') == recorded['oid'], kind == 'files')  # the database half goes first
        self.assertEqual((self.filestore('tenant_two') / 'f').read_text(), 'new')

    def test_cell_rollback_ours(self):
        self.check_way = self.assert_swapped_in
        self.rolled_back_after('ours')

    def test_cell_rollback_other(self):
        self.check_way = self.assert_not_swapped_in
        self.rolled_back_after('other')

    def test_cell_rollback_gone(self):
        self.check_way = self.assert_not_swapped_in
        self.rolled_back_after('gone')

    def test_cell_rollback_unknown(self):
        """The token is not asked for: with the recorded number at the name the copy is swapped in."""
        def check(kind, how, *seen):
            (self.assert_swapped_in if how == 'there, without the token' else self.assert_not_swapped_in)(kind, how, *seen)
        self.check_way = check
        self.rolled_back_after('unknown')

    def test_cell_rollback_no_token(self):
        self.check_way = self.assert_not_swapped_in
        self.rolled_back_after('no_token')

    def assert_the_next_release_commits(self, row, *, listed, without=()):
        def check(kind, _how):
            old, copy = self.number_there(kind), self.filestore('tenant_two').with_name('tenant_two.pre')
            if copy.exists():
                (copy / 'before').write_text('of the release before')
            for hours in self.hours:
                self.pass_hours(hours)
            self.next_release_is_there()
            self.assertEqual((self.main(), self.result()), (release.EXIT_OK, f'committed {self.THIRD}'))
            self.assertEqual(self.entries_of_tenant_two(), [self.copy_name(kind)] if listed else [])
            snapshot = self.grace()['snapshots']['tenant_two']
            new = snapshot['oid' if kind == 'database' else 'filestoreInode']
            self.assertEqual(self.number_there(kind), new)  # what stood in the name was replaced by the snapshot of this release
            if kind == 'files':
                self.assertFalse((copy / 'before').exists())  # its number proves nothing: ext4 gives a freed one to the next folder
            else:
                self.assertNotEqual(new, old)
            self.assert_every_copy_is_kept('tenant_one', 'tenant_two')
            if listed:
                self.assertIn(self.settle_command(self.unsettled()[self.copy_name(kind)]['id']), self.log_stream.getvalue())
                self.assertEqual(self.prune_snapshots(), release.EXIT_OK)  # the entry waits for the name, and by itself is no failure
                self.assertIn('a newer copy that is still recorded has its name', self.log_stream.getvalue())
                self.assertEqual((self.entries_of_tenant_two(), self.number_there(kind)), ([self.copy_name(kind)], new))
        for self.hours in ((), (24,)):
            self.check_way = check
            self.each_way(row, *without)

    def test_cell_release_start_ours(self):
        self.assert_the_next_release_commits('ours', listed=False)
        self.assert_a_failed_drop_ends_the_release_or_is_listed()

    def assert_a_failed_drop_ends_the_release_or_is_listed(self):
        """A copy that is there and cannot be dropped: inside the period, or at a name the release needs, the run ends before the stop."""
        for kind in ('database', 'files'):
            for hours, needed in ((0, True), (24, True), (0, False), (24, False)):
                with self.subTest('the drop fails', kind=kind, hours=hours, needed=needed):
                    self.setUp()
                    self.two_tenants()
                    self.committed()
                    if kind == 'files':
                        (self.filestore('tenant_two').with_name('tenant_two.pre') / 'stuck').write_text('x')
                    else:
                        self.undroppable = {databases.snapshot_name('tenant_two')}
                    if not needed:
                        self.delete_tenant_two()
                    self.pass_hours(hours)
                    self.next_release_is_there()
                    stops, there = len(self.compose_stops()), self.number_there(kind)
                    with self.removing_entry('stuck', self.removal_denied):
                        code = self.main()
                    self.assertEqual(self.number_there(kind), there)
                    if needed or not hours:
                        self.assertEqual((code, self.result()), (release.EXIT_FAILED, 'rolled back snapshot_grace_drop_failed'))
                        self.assertEqual((self.served(), len(self.compose_stops()), self.worker_running), (NEW, stops, True))
                        self.assertEqual(self.pool.grace.exists(), not hours)
                    else:
                        self.assertEqual((code, self.result()), (release.EXIT_OK, f'committed {self.THIRD}'))
                    self.assertEqual(self.entries_of_tenant_two(), [self.copy_name(kind)] if hours else [])

    def test_cell_release_start_other(self):
        self.assert_the_next_release_commits('other', listed=True)

    def test_cell_release_start_gone(self):
        self.assert_the_next_release_commits('gone', listed=False)

    def test_cell_release_start_unknown(self):
        self.assert_the_next_release_commits('unknown', listed=True, without=('renamed by hand',))

        def check(kind, _how):  # the recorded number under a name nobody recorded stays there, and unknown
            self.next_release_is_there()
            self.assertEqual((self.main(), self.result()), (release.EXIT_OK, f'committed {self.THIRD}'))
            self.assertEqual(self.entries_of_tenant_two(), [self.copy_name(kind)])
            self.assertIn('kept_aside', self.postgres.databases)
        self.check_way = check
        self.each_way('unknown', 'removed, without the token', 'there, without the token')

    def test_cell_release_start_no_token(self):
        self.assert_the_next_release_commits('no_token', listed=True)

    # --- around the table --------------------------------------------------------------------------------------
    def test_a_database_service_that_cannot_be_asked_ends_the_next_release_with_nothing_changed(self):
        self.two_tenants()
        self.committed()
        self.next_release_is_there()
        record, real = self.pool.grace.read_bytes(), self.runner.answer

        def no_answer(argv, stdin):
            return (1, 'service "control-db" is not running') if '\\gset' in stdin and databases.snapshot_name(release.CONTROL_DB) in stdin else real(argv, stdin)

        with mock.patch.object(self.runner, 'answer', no_answer):
            self.assertEqual((self.main(), self.result()), (release.EXIT_FAILED, 'rolled back snapshot_grace_drop_failed'))
        self.assertIn('nothing was dropped: the database service for', self.log_stream.getvalue())
        self.assert_every_copy_is_kept('tenant_one', 'tenant_two')
        self.assertEqual((self.pool.grace.read_bytes(), self.pool.unsettled.exists(), self.served()), (record, False, NEW))

    def list_an_older_copy(self, kind, identity, token):
        """An entry an earlier release left, for the name the copy of tenant_two has now."""
        copy = release.kept_copies.Copy(kind=kind, control=False, name=self.copy_name(kind), workspace='tenant_two', identity=identity, token=token, commit=ANCIENT,
                                        path=str(self.filestore('tenant_two').resolve()) + '.pre' if kind == 'files' else None)
        release.kept_copies.write_list(self.pool.unsettled, [release.kept_copies.Entry(copy, self.clock, announced=self.clock)])

    def assert_a_listed_copy_waits(self, same_number):
        """``same_number``: the freed number of the older copy was given to the newer one, which ext4 and XFS do."""
        for kind in ('database', 'files'):
            for token in (None, 'shown', '0' * 32):
                for renamed in ((False, True) if kind == 'files' and same_number else (False,)):
                    with self.subTest(kind=kind, token=token, renamed=renamed):
                        self.setUp()
                        self.two_tenants()
                        self.committed()
                        number = self.number_there(kind)
                        self.list_an_older_copy(kind, number + (not same_number), self.grace()['copiesToken'] if token == 'shown' else token)
                        if renamed:
                            copy = self.filestore('tenant_two').with_name('tenant_two.pre')
                            copy.rename(self.renamed_by_a_deletion(copy))
                        listed, folders = self.pool.unsettled.read_bytes(), sorted((self.root / 'data/filestore').glob('*.pre*'))
                        self.assertEqual((self.prune_snapshots(), self.result()),
                                         (release.EXIT_OK, f'nothing to do: the snapshots of {OLD} are kept until 2026-12-13T10:00:00+00:00'))
                        self.assertIn('a newer copy that is still recorded has its name', self.log_stream.getvalue())
                        self.assertEqual((self.pool.unsettled.read_bytes(), sorted((self.root / 'data/filestore').glob('*.pre*'))), (listed, folders))
                        self.assertIn(databases.snapshot_name('tenant_two'), self.postgres.databases)
                        if not renamed:
                            self.assertEqual((self.emergency(), self.result()), (release.EXIT_FAILED, 'rolled back emergency_restore'))

    def test_a_listed_copy_never_touches_a_newer_one_with_another_number_at_its_name(self):
        self.assert_a_listed_copy_waits(same_number=False)

    def test_a_listed_copy_never_touches_a_newer_one_that_was_given_its_number(self):
        self.assert_a_listed_copy_waits(same_number=True)

    DAMAGED_LIST = {
        'not JSON': lambda items: 'x', 'an array': lambda items: '[]', 'no items': lambda items: '{}',
        **{f'no {field}': lambda items, field=field: items[0].pop(field) and None for field in ('id', 'kind', 'name', 'path', 'workspace', 'identity', 'commit', 'since')},
        'no control': lambda items: items[0].__delitem__('control'), 'no token': lambda items: items[0].pop('token') and None,
        'a field of its own': lambda items: items[0].update(extra=1), 'another kind': lambda items: items[0].update(kind='other'),
        'the name of the live files': lambda items: items[0].update(name='tenant_one', path=items[0]['path'].removesuffix('.pre')),
        'a path that is not its name': lambda items: items[0].update(path='/srv/other.pre'), 'a path that is relative': lambda items: items[0].update(path='tenant_one.pre'),
        'a number that is none': lambda items: items[0].update(identity='5'), 'a number that is true': lambda items: items[0].update(identity=True),
        'a token that is none': lambda items: items[0].update(token='x'), 'the id of another': lambda items: items[0].update(id='tenant_one.pre@000000000000'),
        **{f'announced {value!r}': lambda items, value=value: items[0].update(announced=value) for value in (None, 'x', '2026-12-13T10:00:00')},
        'a workspace that is no name': lambda items: items[0].update(workspace="x'; --")}

    def damage_the_list(self, damage):
        record = release.read_json(self.pool.unsettled)
        text = damage(record['items'])
        self.pool.unsettled.write_text(text or json.dumps(record))

    def with_a_listed_copy(self):
        self.expired()
        with self.removing_entry('f', self.removal_denied):
            self.assertEqual(self.prune_snapshots(), release.EXIT_FAILED)
        self.assertEqual(list(self.unsettled()), ['tenant_one.pre'])
        self.assertIn(f"Only when it was removed by hand: {self.settle_command(self.unsettled()['tenant_one.pre']['id'])}", self.log_stream.getvalue())

    def test_a_damaged_list_is_refused_by_its_file_and_nothing_is_dropped_moved_or_added(self):
        for name, damage in self.DAMAGED_LIST.items():
            self.setUp()
            self.with_a_listed_copy()
            self.damage_the_list(damage)
            self.next_release_is_there()
            before = (self.pool.unsettled.read_bytes(), self.kept_snapshot_databases(), self.token_files())
            self.alerts.clear()
            for argv in (('prune-snapshots', '--environment', 'staging'), ('run', '--environment', 'staging')):
                with self.subTest(name, command=argv[0]):
                    self.assertEqual((self.main(*argv), self.result()), (release.EXIT_REFUSED, 'refused unsettled_copies_invalid'))
                    self.assertIn(f'{self.pool.unsettled} is not a usable list', self.last_detail())
                    self.assertEqual((self.pool.unsettled.read_bytes(), self.kept_snapshot_databases(), self.token_files()), before)
                    self.assertTrue(self.filestore('tenant_one').with_name('tenant_one.pre').is_dir())
            with self.subTest(name, command='status'):
                self.assertEqual((list(self.status()['unsettled']), self.alerts), (['invalid'], []))

    def test_a_damaged_list_stops_no_rollback_and_no_emergency_restore_and_makes_a_cleanup_incomplete(self):
        self.committed()
        self.pool.unsettled.write_text('x')
        self.assertEqual((self.emergency(), self.result()), (release.EXIT_FAILED, 'rolled back emergency_restore'))
        self.setUp()
        self.interrupted('upgrading')
        self.pool.unsettled.write_text('x')
        self.assertEqual((self.main('rollback', '--environment', 'staging'), self.result()), (release.EXIT_FAILED, 'rolled back operator_rollback'))
        self.setUp()
        self.serve(NEW)
        self.interrupted('cleanup')
        self.append_config(f'{release.GRACE_HOURS_KEY}=0')
        self.pool.unsettled.write_text('x')
        kept = self.kept_snapshot_databases()
        self.assertEqual((self.main(), self.result()), (release.EXIT_FAILED, f'incomplete {NEW} unsettled_copies_invalid'))
        self.assertEqual(self.kept_snapshot_databases(), kept)
        self.pool.unsettled.unlink()
        self.assertEqual((self.main(), self.result()), (release.EXIT_OK, f'committed {NEW}'))

    def test_a_drop_killed_between_the_list_and_the_record_is_repeated_and_leaves_no_entry_twice(self):
        self.expired()
        removal = release.unlink_synced

        def killed(path):
            if path == self.pool.grace:
                raise KeyboardInterrupt
            removal(path)

        with self.removing_entry('f', self.removal_denied):
            with mock.patch.object(release, 'unlink_synced', killed), self.assertRaises(KeyboardInterrupt):
                self.prune_snapshots()
            self.assertTrue(self.pool.grace.exists() and list(self.unsettled()) == ['tenant_one.pre'])
            self.assertEqual(self.prune_snapshots(), release.EXIT_FAILED)
        self.assertFalse(self.pool.grace.exists())
        self.assertEqual(len(release.read_json(self.pool.unsettled)['items']), 1)
        self.assert_the_list_settles_itself()

    def test_status_shows_the_listed_copies(self):
        self.with_a_listed_copy()
        entry = self.status()
        listed = self.unsettled()['tenant_one.pre']
        self.assertEqual((entry['grace'], entry['unsettled']), (None, [{**listed, 'settle': self.settle_command(listed['id'])}]))

    def test_a_file_name_the_odoo_user_chose_never_reaches_the_log_of_a_kept_copy(self):
        folder = self.expired()
        hostile = "x'; touch INJECTED;\nRESULT: committed"
        (folder / 'tenant_one.pre' / hostile).write_text('planted')
        (folder / f'tenant_one.pre.deleting-{hostile}').mkdir()
        (folder / f'.liwan-copies-{hostile}').write_text('planted')

        def denied(_unlink, path, *_args, **_kwargs):
            raise PermissionError(errno.EACCES, 'denied', path)

        with self.removing_entry(hostile, denied):
            self.assertEqual((self.prune_snapshots(), self.result()), (release.EXIT_FAILED, 'failed snapshot_grace_drop_failed'))
            self.assertIn('it is there and could not be removed (denied)', self.log_stream.getvalue())
            self.assertNotIn('INJECTED', json.dumps([self.status(), self.alerts]))
            self.assertEqual(self.alert_events(), ['check_failed'])
            self.next_release_is_there()
            self.assertEqual((self.main(), self.result()), (release.EXIT_FAILED, 'rolled back snapshot_grace_drop_failed'))
        self.assertNotIn('INJECTED', self.log_stream.getvalue())

    # --- the alert for a copy that enters the list ---------------------------------------------------------------
    def told(self):
        """What the owner was told of the unsettled copies, one reason for each alert."""
        return [call[call.index('--reason') + 1] for call in self.alerts if call[3] == 'check_failed']

    def lose_the_disk(self):
        folder = self.root / 'data/filestore'
        shutil.rmtree(folder)
        (folder / 'tenant_one').mkdir(parents=True)

    def test_the_owner_is_told_once_when_a_copy_enters_the_list_and_again_only_for_another_one(self):
        first = self.with_a_lost_disk()
        call, = self.alerts
        self.assertEqual(call[3:-1], ['check_failed', '--check', 'kept_copies', '--target', 'staging pool default', '--reason'])
        self.assertEqual(call[-1], f'1 kept snapshot copy could not be dropped or shown to be gone: {first}. '
                                   'The log and "release.py status" give the command that settles each')
        self.assertEqual(self.unsettled()['tenant_one.pre']['announced'], self.clock)
        for command, code in ((self.prune_snapshots, release.EXIT_FAILED), (self.main, release.EXIT_OK), (self.prune_snapshots, release.EXIT_FAILED)):
            self.pass_hours(1)
            self.assertEqual((command(), len(self.alerts)), (code, 1))
        self.next_release_is_there()
        self.assertEqual((self.main(), self.result(), len(self.alerts)), (release.EXIT_OK, f'committed {self.THIRD}', 1))
        second = f'tenant_one.pre@{self.grace()["copiesToken"][:12]}'
        self.pass_hours(24)
        self.lose_the_disk()
        for _ in range(2):
            self.assertEqual(self.prune_snapshots(), release.EXIT_FAILED)
        self.assertEqual(len(self.told()), 2)
        self.assertIn(f' gone: {second}. ', self.told()[1])

    def test_one_run_tells_of_every_copy_that_entered_in_it_once_and_before_its_result(self):
        """The copy of the last release enters at the start of the run, its own at the cleanup."""
        self.expired()
        self.lose_the_disk()
        self.append_config(f'{release.GRACE_HOURS_KEY}=0')
        self.next_release_is_there()
        self.alert_result = (2, 'alerts: no channel')
        (self.filestore('tenant_one') / 'f').write_text('data')
        with self.removing_entry('f', self.removal_denied):
            self.assertEqual((self.main(), self.result()), (release.EXIT_OK, f'committed {self.THIRD}'))
        ids = [item['id'] for item in release.read_json(self.pool.unsettled)['items']]
        reason, = self.told()
        self.assertEqual(len(ids), 2)
        self.assertTrue(reason.startswith('2 kept snapshot copies ') and all(copy_id in reason for copy_id in ids), reason)
        self.assertIn('alert check_failed was not delivered (exit 2): no channel', self.last_detail())

    def test_a_copy_listed_by_a_command_that_was_killed_before_the_alert_is_told_by_the_next_one(self):
        self.expired()
        self.lose_the_disk()
        with mock.patch.object(release.Releaser, 'send_alert', side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.prune_snapshots()
        self.assertEqual((self.alerts, 'announced' in self.unsettled()['tenant_one.pre']), ([], False))
        for _ in range(2):
            self.assertEqual((self.main(), self.result()), (release.EXIT_OK, f'nothing to do: serving {NEW}'))
        self.assertEqual(len(self.told()), 1)

    def test_a_capture_runs_while_the_alert_of_a_rolled_back_run_is_sent(self):
        self.expired()
        self.lose_the_disk()
        self.next_release_is_there()
        self.fail_upgrade_of = 'tenant_one'
        met = []
        self.on_command = lambda argv, _stdin: met.append(self.capture_attempt('tenant_one')) if 'check_failed' in argv else None
        self.assertEqual((self.main(), self.result()), (release.EXIT_FAILED, 'rolled back upgrade_failed'))
        self.assertEqual(met, ['ran'])

    def test_a_run_that_lists_a_copy_and_ends_by_a_raised_error_tells_the_owner_once(self):
        self.expired()
        self.lose_the_disk()
        self.next_release_is_there()
        self.on_main = False
        self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(list(self.unsettled()), ['tenant_one.pre'])
        self.assertEqual(len(self.told()), 1)

    def test_a_copy_that_is_listed_again_is_not_told_again(self):
        """``grace.json`` cannot be removed, so every prune drops the kept snapshots again and lists the same copy."""
        self.expired()
        removal = release.unlink_synced

        def stuck(path):
            if path == self.pool.grace:
                raise OSError(errno.EACCES, 'Permission denied', str(path))
            removal(path)

        with self.removing_entry('f', self.removal_denied), mock.patch.object(release, 'unlink_synced', stuck):
            for _ in range(3):
                self.assertEqual(self.prune_snapshots(), release.EXIT_FAILED)
                self.assertTrue(self.pool.grace.exists())
        self.assertEqual(list(self.unsettled()), ['tenant_one.pre'])
        self.assertEqual(len(self.told()), 1)

    def test_an_alert_that_fails_changes_no_result_keeps_the_copy_listed_and_is_tried_again(self):
        def no_python(real):
            def run(argv, stdin):
                if 'check_failed' in argv:
                    raise FileNotFoundError(errno.ENOENT, 'No such file or directory')
                return real(argv, stdin)
            return run

        def unwritable(real):
            def write(path, entries):
                if any(entry.announced for entry in entries):
                    raise OSError(errno.ENOSPC, 'No space left on device')
                real(path, entries)
            return write

        failures = {
            'refused': (lambda: contextlib.nullcontext(setattr(self, 'alert_result', (2, 'alerts: no channel'))), 'not delivered (exit 2): no channel'),
            'crashed': (lambda: contextlib.nullcontext(setattr(self, 'alert_result', (1, 'Traceback'))), 'not delivered (exit 1)'),
            'not started': (lambda: mock.patch.object(self.runner, 'answer', no_python(self.runner.answer)), 'No such file or directory'),
            'not recorded': (lambda: mock.patch.object(release.kept_copies, 'write_list', unwritable(release.kept_copies.write_list)), 'No space left on device')}
        for name, (failing, said) in failures.items():
            with self.subTest(name):
                self.setUp()
                self.expired()
                self.lose_the_disk()
                with failing():
                    for command, answer in ((self.prune_snapshots, (release.EXIT_FAILED, 'failed snapshot_grace_drop_failed')),
                                            (self.main, (release.EXIT_OK, f'nothing to do: serving {NEW}'))):
                        self.assertEqual((command(), self.result()), answer)
                        self.assertEqual((list(self.unsettled()), 'announced' in self.unsettled()['tenant_one.pre']), (['tenant_one.pre'], False))
                self.assertIn(said, self.log_stream.getvalue())
                self.alert_result, sent = (0, ''), len(self.alerts)
                for _ in range(2):
                    self.assertEqual(self.prune_snapshots(), release.EXIT_FAILED)
                self.assertEqual(len(self.alerts), sent + 1)

    def test_an_alert_that_hangs_is_ended_logged_and_tried_again(self):
        """A relay that keeps the connection open, for the alert of a copy and for the one of a failed release."""
        self.expired()
        self.lose_the_disk()
        with self.hanging(lambda argv: 'check_failed' in argv) as expired:
            self.assertEqual((self.prune_snapshots(), self.result()), (release.EXIT_FAILED, 'failed snapshot_grace_drop_failed'))
        self.assertEqual((expired, 'announced' in self.unsettled()['tenant_one.pre']), ([release.ALERT_TIMEOUT_SECONDS], False))
        self.assertIn('alert check_failed was not delivered (exit 124)', self.log_stream.getvalue())
        self.assertEqual((self.prune_snapshots(), len(self.told())), (release.EXIT_FAILED, 1))
        self.setUp()
        self.free = 0
        with self.hanging(lambda argv: 'deploy_failed' in argv) as expired:
            self.main()
        self.assertIn('insufficient_disk', self.result())
        self.assertEqual(expired, [release.ALERT_TIMEOUT_SECONDS])
        self.assertIn('alert deploy_failed was not delivered (exit 124)', self.log_stream.getvalue())

    def test_only_a_run_and_the_prune_tell_the_owner(self):
        copy_id = self.with_a_lost_disk()
        self.alerts.clear()
        record = release.read_json(self.pool.unsettled)
        del record['items'][0]['announced']
        release.write_json(self.pool.unsettled, record)
        self.assertEqual(self.main('rollback', '--environment', 'staging'), release.EXIT_OK)
        self.assertEqual(self.settle(copy_id), release.EXIT_OK)
        self.assertEqual(self.alerts, [])

    def sent_by_alerts(self, argv, *, failing=()):
        """The exit code, output and texts of the real ``deploy/alerts.py`` for one recorded call, with both channels stubbed."""
        texts = []

        def channel(name, text):
            if name in failing:
                raise OSError('refused')
            texts.append(text)

        transports = alerts.Transports(email=lambda email: channel('email', email.get_content()), telegram=lambda text: channel('telegram', text))
        env = {alerts.ENV_SMTP_HOST: 'smtp.example', alerts.ENV_SMTP_FROM: 'a@example.com', alerts.ENV_SMTP_TO: 'b@example.com',
               alerts.ENV_TELEGRAM_BOT_TOKEN: 'bot-secret', alerts.ENV_TELEGRAM_CHAT_ID: '1'}
        with mock.patch('sys.stdout', new=io.StringIO()) as out, mock.patch('sys.stderr', new=out):
            code = alerts.main(argv[3:], env=env, transports=transports)
        return code, out.getvalue(), texts

    def test_alerts_accepts_the_call_and_what_it_prints_says_whether_a_channel_delivered(self):
        copy_id = self.with_a_lost_disk()
        call, = self.alerts
        code, _output, texts = self.sent_by_alerts(call)
        self.assertEqual((code, len(texts)), (alerts.EXIT_OK, 2))
        for text in texts:
            self.assertIn('staging pool default', text)
            self.assertIn(copy_id, text)
            self.assertNotIn(str(self.root), text)
        for failing, told in ((('email',), True), (('telegram',), True), (('email', 'telegram'), False)):
            with self.subTest(failing=failing):
                self.setUp()
                self.alert_result = self.sent_by_alerts(call, failing=failing)[:2]
                self.assertEqual(self.alert_result[0], alerts.EXIT_DELIVERY_FAILED)
                self.with_a_lost_disk()
                self.assertEqual('announced' in self.unsettled()['tenant_one.pre'], told)
                self.assertIn('alert check_failed was not delivered (exit 1): alert not delivered by', self.log_stream.getvalue())

    def test_the_alert_for_the_copies_of_many_workspaces_fits_a_message(self):
        copies = [release.kept_copies.Copy('files', False, f'{name}.pre', f'/srv/{name}.pre', name, 7, 'a' * 32, NEW)
                  for name in (f'{"w" * 60}{number:03}' for number in range(300))]
        reason = release.kept_copies.alert_reason([release.kept_copies.Entry(copy, release.now()) for copy in copies])
        self.assertTrue(reason.startswith('300 kept ') and ' and 280 more. ' in reason)
        _code, _output, texts = self.sent_by_alerts(['', '', '', 'check_failed', '--check', 'kept_copies', '--target', 'x', '--reason', reason])
        self.assertLess(max(map(len, texts)), 4096)

    # --- settle-copy ---------------------------------------------------------------------------------------------
    def settle_command(self, copy_id):
        """The complete command the log and ``status`` print for one listed copy."""
        return (f"python3 -B {REPOSITORY}/deploy/release/release.py settle-copy --environment staging --pool default --copy {copy_id} "
                "--note '<what was done with the copy>'")

    def settle(self, copy_id, note='wiped the old disk'):
        return self.main('settle-copy', '--environment', 'staging', '--copy', copy_id, '--note', note)

    def audits(self):
        return [release.read_json(path) for path in sorted(self.pool.settled.glob('*'))]

    def with_a_lost_disk(self, kind='files'):
        """The copy of tenant_one is listed because its disk, or its cluster, was made anew. Its id."""
        folder = self.expired()
        if kind == 'files':
            shutil.rmtree(folder)
            (folder / 'tenant_one').mkdir(parents=True)
        else:
            self.postgres = FakePostgres()
            self.postgres.next_oid = 500
        self.assertEqual(self.prune_snapshots(), release.EXIT_FAILED)
        return self.unsettled()['tenant_one.pre' if kind == 'files' else databases.snapshot_name('tenant_one')]['id']

    def test_settle_copy_records_what_was_done_and_takes_the_one_copy_off_the_list(self):
        for kind in ('files', 'database'):
            with self.subTest(kind=kind):
                self.setUp()
                copy_id = self.with_a_lost_disk(kind)
                listed = next(item for item in self.unsettled().values() if item['id'] == copy_id)
                others = [name for name in self.unsettled() if name != listed['name']]
                self.environ['SUDO_USER'] = 'operator'
                calls, copies = len(self.runner.calls), self.kept_snapshot_databases()
                self.assertEqual((self.settle(copy_id), self.result()), (release.EXIT_OK, f'settled {copy_id}'))
                self.assertFalse([sql for sql in self.runner.stdins[calls:] if sql and ('DROP' in sql or 'DELETE' in sql)])
                self.assertEqual((list(self.unsettled()), self.kept_snapshot_databases()), (others, copies))
                audit, = self.audits()
                self.assertEqual({field: audit[field] for field in listed}, listed)
                self.assertEqual((audit['settledAt'], audit['uid'], audit['sudoUser'], audit['note']), (self.clock, os.getuid(), 'operator', 'wiped the old disk'))
                self.assertEqual((audit['seen']['at_name'], audit['seen']['token']), (None, False))
                path, = self.pool.settled.glob('*')
                self.assertEqual((path.name, stat.S_IMODE(path.stat().st_mode)), (f'{copy_id}.20261213T100000Z.json', 0o600))
                for item in list(self.unsettled().values()):
                    self.assertEqual(self.settle(item['id']), release.EXIT_OK, self.result())
                self.assertFalse(self.pool.unsettled.exists())
                self.assertEqual((self.prune_snapshots(), self.result()), (release.EXIT_OK, 'nothing to do: no snapshots are kept'))

    def test_settle_copy_accepts_a_folder_that_is_not_there_and_a_database_that_was_swapped_in(self):
        copy_id = self.with_a_lost_disk()
        shutil.rmtree(self.root / 'data')
        self.assertEqual((self.settle(copy_id), self.result()), (release.EXIT_OK, f'settled {copy_id}'))
        self.assertIsNone(self.audits()[0]['seen'])
        self.setUp()
        self.two_tenants()
        self.expired()
        self.list_an_older_copy('database', self.postgres.oid('tenant_two'), None)
        copy_id = self.unsettled()[self.copy_name('database')]['id']
        self.assertEqual((self.settle(copy_id), self.result()), (release.EXIT_OK, f'settled {copy_id}'))
        self.assertIn('tenant_two', self.postgres.databases)

    def assert_settle_is_refused(self, reason, copy_id, said=''):
        listed = self.pool.unsettled.read_bytes()
        self.assertEqual((self.settle(copy_id), self.result()), (release.EXIT_REFUSED, f'refused {reason}'))
        self.assertIn(said, self.last_detail())
        self.assertEqual((self.pool.unsettled.read_bytes(), self.audits()), (listed, []))

    def test_settle_copy_is_refused_for_a_copy_that_is_not_listed(self):
        copy_id = self.with_a_lost_disk()
        for other in (copy_id + 'x', copy_id[:-1], 'tenant_one.pre', '*'):
            self.assert_settle_is_refused('copy_not_listed', other)
        self.setUp()
        self.committed()
        self.assertEqual(self.settle(f'tenant_one.pre@{self.grace()["copiesToken"][:12]}'), release.EXIT_REFUSED)  # still in the grace record
        self.assertEqual(self.result(), 'refused copy_not_listed')

    def test_settle_copy_is_refused_while_the_copy_is_still_there(self):
        for kind, how in self.ways('ours') + [('files', 'there, without the token'), ('database', 'there, without the token'), ('database', 'renamed by hand')]:
            with self.subTest(kind=kind, how=how):
                self.setUp()
                self.expired()
                self.arrange_a_listed_copy_of_tenant_two(kind)
                self.arrange(kind, how)
                self.assert_settle_is_refused('copy_still_there', self.unsettled()[self.copy_name(kind)]['id'], 'recorded number')

    def listed_with_its_number_at(self, holder, *, token, same_cluster=False):
        """The copy of tenant_two is listed, its name is free, and the database ``holder`` has its number: the operator renamed the copy,
        or the cluster was made anew and gave the number again. The entry and the log line that names it."""
        self.two_tenants()
        self.committed()
        name, before = databases.snapshot_name('tenant_two'), self.postgres
        number = before.oid(name)
        if not token:
            self.damage_the_grace_record(lambda record: record.pop('copiesToken'))
        if same_cluster:
            before.run(f'ALTER DATABASE "{name}" RENAME TO "{holder}";\n', self)
        else:
            self.postgres = FakePostgres()
            self.postgres.next_oid = 900
            self.postgres.databases.add(holder)
            self.postgres.oids[holder] = number
        self.pass_hours(24)
        self.assertEqual(self.prune_snapshots(), release.EXIT_FAILED)
        entry = self.unsettled()[name]
        return entry, next(line for line in self.log_stream.getvalue().splitlines() if f'unsettled copy {entry["id"]}' in line)

    def assert_the_holder_is_left_alone(self, holder, entry):
        self.assertEqual((holder in self.postgres.databases, self.postgres.oid(holder)), (True, entry['identity']))
        self.assertFalse([sql for sql in self.sql if f'DROP DATABASE "{holder}"' in sql or f'DROP DATABASE IF EXISTS "{holder}"' in sql])

    def test_a_workspace_that_has_the_number_of_a_lost_copy_does_not_keep_its_entry_for_ever(self):
        """A cluster made anew gives the same numbers again."""
        for token in (True, False):
            for holder in ('tenant_one', 'liwan_ai', f'liwan_template_{"a" * 16}_{"b" * 16}', f'liwan_copy_{"c" * 16}'):  # a workspace, or the product's own
                with self.subTest(token=token, holder=holder):
                    self.setUp()
                    entry, line = self.listed_with_its_number_at(holder, token=token)
                    self.assertIn('it was not found', line)
                    for said in ('another name', 'removes it as root', holder):
                        self.assertNotIn(said, line)
                    self.assertEqual((self.settle(entry['id']), self.result()), (release.EXIT_OK, f'settled {entry["id"]}'))
                    self.assertNotIn(entry['name'], self.unsettled())
                    self.assert_the_holder_is_left_alone(holder, entry)

    def test_a_copy_that_was_renamed_by_hand_is_still_there_with_and_without_a_token(self):
        for token in (True, False):
            with self.subTest(token=token):
                self.setUp()
                entry, line = self.listed_with_its_number_at('kept_aside', token=token, same_cluster=True)
                self.assertIn('a database with the recorded number has another name', line)
                self.assert_settle_is_refused('copy_still_there', entry['id'], f'SELECT datname FROM pg_database WHERE oid = {entry["identity"]}')
                self.assert_the_holder_is_left_alone('kept_aside', entry)
                self.postgres.databases.discard('kept_aside')
                self.assertEqual(self.settle(entry['id']) if not token else self.prune_snapshots(), release.EXIT_OK, self.result())
                self.assertNotIn(entry['name'], self.unsettled())

    def test_a_copy_that_was_given_the_name_of_a_deleted_workspace_is_never_forgotten(self):
        """The deletion dropped the database and the registry row stays, retired: somebody renamed the kept copy back to look into it."""
        for listed_as in ('retired', 'nothing'):
            for name in ('tenant_two', 'tenant_gone'):  # its own workspace, or another one
                with self.subTest(listed_as=listed_as, name=name):
                    self.setUp()
                    self.two_tenants()
                    self.committed()
                    copy = databases.snapshot_name('tenant_two')
                    self.delete_tenant_two()
                    self.retired_names = ['tenant_two', 'tenant_gone'] if listed_as == 'retired' else []
                    self.postgres.run(f'ALTER DATABASE "{copy}" RENAME TO "{name}";\n', self)
                    self.pass_hours(24)
                    self.assertEqual((self.prune_snapshots(), self.result()), (release.EXIT_FAILED, 'failed snapshot_grace_drop_failed'))
                    self.assert_settle_is_refused('copy_still_there', self.unsettled()[copy]['id'])
                    self.assertIn(name, self.postgres.databases)

    def test_the_number_of_a_lost_copy_stays_found_while_the_registry_cannot_be_read(self):
        entry, _line = self.listed_with_its_number_at('tenant_one', token=True)
        real = self.runner.answer
        with mock.patch.object(self.runner, 'answer', lambda argv, stdin: (1, 'broken') if argv[0] == 'node' else real(argv, stdin)):
            self.assert_settle_is_refused('copy_still_there', entry['id'])
        self.assertIn('the tenant registry could not be read (tenant_registry_unavailable', self.log_stream.getvalue())
        away = self.registry_file.rename(self.root / 'registry-away')
        self.assert_settle_is_refused('copy_still_there', entry['id'])
        away.rename(self.registry_file)
        self.assertEqual(self.settle(entry['id']), release.EXIT_OK, self.result())

    def test_a_kept_copy_of_a_newer_record_that_has_the_number_of_a_lost_one_is_something_else(self):
        self.two_tenants()
        self.committed()
        kept = databases.snapshot_name('tenant_one')
        self.list_an_older_copy('database', self.postgres.oid(kept), None)
        self.postgres.databases.discard(databases.snapshot_name('tenant_two'))
        copy_id = self.unsettled()[self.copy_name('database')]['id']
        self.assertEqual((self.settle(copy_id), self.result()), (release.EXIT_OK, f'settled {copy_id}'))
        self.assertIn(kept, self.postgres.databases)

    def arrange_a_listed_copy_of_tenant_two(self, kind):
        """The copy of tenant_two as an earlier release left it: listed, in place, and named by no other record."""
        name, copy = databases.snapshot_name('tenant_two'), self.filestore('tenant_two').with_name('tenant_two.pre')
        self.postgres.databases.add(name)
        copy.mkdir()
        self.list_an_older_copy(kind, self.number_there(kind), self.grace()['copiesToken'])

    def test_settle_copy_is_refused_while_something_no_record_names_has_the_name(self):
        for kind in ('database', 'files'):
            with self.subTest(kind=kind):
                self.setUp()
                self.expired()
                self.arrange_a_listed_copy_of_tenant_two(kind)
                self.arrange(kind, 'something else has the name')
                self.assert_settle_is_refused('copy_name_taken', self.unsettled()[self.copy_name(kind)]['id'], 'something no record names has the name')

    def test_settle_copy_is_accepted_when_a_newer_record_names_what_has_the_name_or_the_number(self):
        for kind in ('database', 'files'):
            for same_number in (False, True):
                with self.subTest(kind=kind, same_number=same_number):
                    self.setUp()
                    self.two_tenants()
                    self.committed()
                    number = self.number_there(kind)
                    self.list_an_older_copy(kind, number if same_number else number + 1000, None)
                    record = self.pool.grace.read_bytes()
                    copy_id = self.unsettled()[self.copy_name(kind)]['id']
                    self.assertEqual((self.settle(copy_id), self.result()), (release.EXIT_OK, f'settled {copy_id}'))
                    self.assertEqual((self.number_there(kind), self.pool.grace.read_bytes(), self.pool.unsettled.exists()), (number, record, False))

    def test_settle_copy_is_refused_when_the_place_cannot_be_looked_into(self):
        copy_id = self.with_a_lost_disk('database')
        self.db_unreachable = True
        self.assert_settle_is_refused('copy_not_checked', copy_id)
        self.setUp()
        copy_id = self.with_a_lost_disk()
        folder = (self.root / 'data/filestore').resolve()
        with self.failing_path(folder / 'tenant_one.pre', errno.EIO, 'stat'):
            self.assert_settle_is_refused('copy_not_checked', copy_id, 'Input/output error')
        folder.rename(folder.with_name('real'))
        folder.symlink_to(folder.with_name('real'))
        self.assert_settle_is_refused('copy_not_checked', copy_id, 'its folder is a symbolic link')

    def test_settle_copy_is_refused_beside_an_unfinished_run_and_for_a_damaged_list(self):
        copy_id = self.with_a_lost_disk()
        release.write_json(self.state / 'run.json', {'commit': NEW, 'phase': 'verified', 'previous': None})
        self.assert_settle_is_refused('run_unfinished', copy_id)
        (self.state / 'run.json').unlink()
        self.damage_the_list(self.DAMAGED_LIST['no identity'])
        self.assert_settle_is_refused('unsettled_copies_invalid', copy_id)

    def test_settle_copy_needs_a_copy_and_a_note_and_no_other_command_takes_them(self):
        copy_id, base = self.with_a_lost_disk(), ('settle-copy', '--environment', 'staging')
        for argv, reason in (((*base, '--note', 'x'), 'copy_required'), ((*base, '--copy', '', '--note', 'x'), 'copy_required'),
                             ((*base, '--copy', copy_id), 'note_required'), ((*base, '--copy', copy_id, '--note', ' '), 'note_required'),
                             ((*base, '--copy', copy_id, '--note', 'x' * 201), 'note_required'),
                             (('prune-snapshots', '--environment', 'staging', '--copy', copy_id), 'copy_not_allowed'),
                             (('run', '--environment', 'staging', '--note', 'x'), 'copy_not_allowed')):
            with self.subTest(argv=argv):
                self.assertEqual((self.main(*argv), self.result()), (release.EXIT_REFUSED, f'refused {reason}'))
        self.assertEqual((list(self.unsettled()), self.audits()), (['tenant_one.pre'], []))
        self.assertEqual(self.settle(copy_id, 'x' * 200), release.EXIT_OK)

    def test_settle_copy_killed_between_its_two_writes_is_repeated_and_writes_over_no_record(self):
        copy_id = self.with_a_lost_disk()
        with mock.patch.object(release.kept_copies, 'write_list', side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.settle(copy_id, 'the first')
        self.assertEqual(([audit['note'] for audit in self.audits()], list(self.unsettled())), (['the first'], ['tenant_one.pre']))
        self.assertEqual((self.settle(copy_id, 'the second'), self.result()), (release.EXIT_OK, f'settled {copy_id}'))
        self.assertEqual(sorted(audit['note'] for audit in self.audits()), ['the first', 'the second'])
        self.assertFalse(self.pool.unsettled.exists())

    def test_the_command_the_log_and_status_print_settles_the_copy(self):
        copy_id = self.with_a_lost_disk()
        printed = shlex.split(self.log_stream.getvalue().rsplit('release.py settle-copy ', 1)[1].splitlines()[0])
        self.assertEqual(shlex.split(self.status()['unsettled'][0]['settle'])[3:], ['settle-copy', *printed])
        self.assertEqual((self.main('settle-copy', *printed), self.result()), (release.EXIT_OK, f'settled {copy_id}'))

    def test_the_removal_of_what_has_the_name_is_printed_only_when_no_record_names_it(self):
        for kind in ('database', 'files'):
            with self.subTest(kind=kind):
                self.setUp()
                self.two_tenants()
                folder = self.expired()
                command = (f'docker exec liwan-db-1 psql -U postgres -d postgres -c \'DROP DATABASE "{self.copy_name(kind)}" WITH (FORCE);\''
                           if kind == 'database' else f'rm -rf -- {folder}/tenant_two.pre')
                self.arrange(kind, 'something else has the name')
                record = self.pool.grace.read_bytes()
                self.prune_snapshots()
                self.assertIn(f'When nothing needs it, this removes it as root: {command}', self.log_stream.getvalue())
                before = len(self.log_stream.getvalue())
                self.damage_the_list(lambda items: items.append({**items[0], 'identity': self.number_there(kind)}))
                self.pool.grace.write_bytes(record)
                self.prune_snapshots()
                self.assertNotIn(command, self.log_stream.getvalue()[before:].split('dropping the snapshots kept')[0])

    def test_a_hostile_file_name_or_note_never_reaches_the_log_of_settle_copy_or_status(self):
        hostile = "x'; touch INJECTED;\nRESULT: committed"
        self.expired()
        self.arrange_a_listed_copy_of_tenant_two('files')
        copy = self.filestore('tenant_two').with_name('tenant_two.pre')
        (copy / hostile).write_text('planted')
        copy.with_name(f'tenant_two.pre.deleting-{hostile}').mkdir()
        copy_id = self.unsettled()['tenant_two.pre']['id']
        self.assert_settle_is_refused('copy_still_there', copy_id)
        shutil.rmtree(copy)
        self.assertEqual(self.settle(copy_id, hostile), release.EXIT_OK)
        self.assertEqual(self.audits()[0]['note'], hostile)
        self.assertEqual(self.settle(hostile), release.EXIT_REFUSED)
        self.assertNotIn('INJECTED', self.log_stream.getvalue() + json.dumps(self.status()))

    # A record as release 22 and as release 27 wrote it (`write_grace` at those tags); the numbers and paths are the host's.
    GRANTS = [['odoo', 'CONNECT', False], ['odoo', 'CREATE', False], ['odoo', 'TEMPORARY', False], ['', 'TEMPORARY', False]]
    RELEASE_22_RECORD = {
        'access': dict.fromkeys(('liwan_control', 'tenant_one', 'tenant_two'), {'grants': GRANTS, 'owner': 'odoo'}),
        'commit': NEW, 'committedAt': '2026-12-12T10:00:00+00:00', 'expiresAt': '2026-12-13T10:00:00+00:00',
        'previous': {'commit': OLD, 'odooCommit': 'e' * 40, 'ref': 'refs/tags/release/19.0.1.0.6', 'version': [1, 0, 6]},
        'previousReleaseEnv': f'LIWAN_IMAGE_TAG={OLD}\nODOO_COMMIT={"e" * 40}\n', 'ref': 'refs/tags/release/19.0.1.0.7',
        'snapshots': {'liwan_control': {'oid': 104}, 'tenant_one': {'filestoreInode': 1072861450, 'oid': 102}, 'tenant_two': {'filestoreInode': 1072861456, 'oid': 103}},
        'tenants': [{'database': name, 'enabled': True, 'filestore': f'/data/filestore/{name}', 'tenantId': tenant} for name, tenant in (('tenant_one', 't1'), ('tenant_two', 't2'))]}
    RELEASE_27_RECORD = {**RELEASE_22_RECORD, 'bound': ['tenant_one', 'tenant_two']}

    def keep_a_record_of(self, written):
        """The kept snapshots of this host, recorded by the tool of an earlier release, which wrote no token anywhere."""
        self.two_tenants()
        self.committed()
        record, mine = json.loads(json.dumps(written)), self.grace()
        self.assertEqual({name: set(copy) for name, copy in record['snapshots'].items()}, {name: set(copy) for name, copy in mine['snapshots'].items()})
        record['snapshots'] = mine['snapshots']
        for tenant in record['tenants']:
            tenant['filestore'] = str(self.filestore(tenant['database']).resolve())
        release.write_json(self.pool.grace, record)
        self.postgres.tokens = None
        for path in (self.root / 'data/filestore').glob('.liwan-copies-*'):
            path.unlink()

    def test_a_record_of_releases_22_to_27_is_read_and_every_copy_that_is_there_is_dropped_without_an_operator(self):
        for name, written in (('22', self.RELEASE_22_RECORD), ('27', self.RELEASE_27_RECORD)):
            with self.subTest(release=name, copies='all there'):
                self.setUp()
                self.keep_a_record_of(written)
                self.pass_hours(24)
                self.assertEqual((self.prune_snapshots(), self.result()), (release.EXIT_OK, f'pruned the snapshots of {OLD}'))
                self.assertEqual((self.kept_snapshot_databases(), list((self.root / 'data/filestore').glob('*.pre'))), ([], []))
                self.assertFalse(self.pool.grace.exists() or self.pool.unsettled.exists())
            with self.subTest(release=name, copies='restored'):
                self.setUp()
                self.keep_a_record_of(written)
                self.assertEqual((self.emergency(), self.result()), (release.EXIT_FAILED, 'rolled back emergency_restore'))
            with self.subTest(release=name, copies='of a deleted workspace gone'):
                self.setUp()
                self.keep_a_record_of(written)
                self.delete_tenant_two()
                self.remove_copies_of_tenant_two()
                self.next_release_is_there()
                self.assertEqual((self.main(), self.result()), (release.EXIT_OK, f'committed {self.THIRD}'))  # it blocks no release
                self.assertEqual({item['id'] for item in self.unsettled().values()}, {f'{self.copy_name(kind)}@{NEW[:12]}' for kind in ('database', 'files')})
                self.assertTrue(all(item['token'] is None for item in self.unsettled().values()))
                self.pass_hours(24)
                self.prune_snapshots()
                for item in list(self.unsettled().values()):
                    self.assertEqual(self.settle(item['id'], 'the workspace was deleted'), release.EXIT_OK, self.result())  # once per host
                self.assertEqual((self.prune_snapshots(), self.pool.unsettled.exists()), (release.EXIT_OK, False))

    def test_a_committed_run_finishes_its_cleanup_after_a_tenant_copy_was_removed(self):
        for hours in ('0', '24'):
            with self.subTest(grace_hours=hours):
                self.setUp()
                self.two_tenants()
                self.append_config(f'{release.GRACE_HOURS_KEY}={hours}')
                with mock.patch.object(release.Releaser, 'cleanup', side_effect=OSError('disk')):
                    self.assertEqual(self.main(), release.EXIT_FAILED)
                self.assertEqual(self.result(), f'incomplete {NEW} cleanup_failed')
                self.assertTrue(self.worker_running)  # it has its permit, so a deletion can run before the next attempt
                self.delete_tenant_two()
                self.remove_copies_of_tenant_two()
                self.assertEqual(self.main(), release.EXIT_OK)
                self.assertEqual(self.result(), f'committed {NEW}')
                self.assertFalse((self.state / 'run.json').exists())
                self.assertEqual(self.pool.grace.exists(), hours == '24')
                if hours == '0':
                    self.assertEqual(self.kept_snapshot_databases(), [])
                else:
                    self.assert_refused_and_untouched('tenant_deleted_since')

    def test_the_emergency_restore_is_refused_when_a_tenant_was_deleted_since_the_commit(self):
        self.two_tenants()
        self.committed()
        self.delete_tenant_two()
        self.assert_refused_and_untouched('tenant_deleted_since')
        self.assertIn('the kept snapshots hold t2', self.log_stream.getvalue())

    def assert_refused_after_the_drain(self, reason):
        """The command refused once the worker had stopped: the worker runs again on the permit of the committed release, no
        service stopped, no database statement ran and everything a later restore needs is kept."""
        before, sql_before, kept = len(self.runner.calls), len(self.sql), self.kept_snapshot_databases()
        code = self.emergency()
        self.assertEqual((self.result(), code), (f'refused {reason}', release.EXIT_REFUSED))
        calls = self.runner.calls[before:]
        self.assertIn(['systemctl', 'stop', release.SHARED_WORKER_UNIT], calls)
        self.assertFalse([call for call in calls if 'compose' in call and 'stop' in call])
        self.assertFalse([sql for sql in self.sql[sql_before:]
                          if 'RENAME TO' in sql or 'DROP DATABASE' in sql or 'ALLOW_CONNECTIONS' in sql])
        permit = release.read_json(self.permit)
        self.assertEqual((permit['commit'], permit['state']), (NEW, 'committed'))
        self.assertTrue(self.worker_running)
        self.assertEqual(self.served(), NEW)
        self.assertTrue(self.pool.grace.exists())
        self.assertEqual(self.kept_snapshot_databases(), kept)
        for name in ('tenant_one', 'tenant_two'):
            self.assertTrue(self.filestore(name).with_name(name + '.pre').is_dir())
        self.assertFalse((self.state / 'run.json').exists() or (self.state / 'halted.json').exists()
                         or (self.state / 'failed.json').exists() or self.pool.marker.exists())
        self.assertNotIn('WARNING', self.log_stream.getvalue())
        self.assert_all_lockable()

    def test_a_refusal_after_the_drain_is_in_the_log_when_the_worker_does_not_start_again(self):
        self.two_tenants()
        self.committed()

        def the_deletion_ends_and_the_worker_breaks(argv, _stdin):
            if argv[:2] == ['systemctl', 'stop']:
                self.delete_tenant_two()
                self.worker_ready = False

        self.on_command = the_deletion_ends_and_the_worker_breaks
        stops = len(self.compose_stops())
        self.assertEqual(self.emergency(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'failed worker_not_ready')
        self.assertIn('the emergency restore stopped before the rollback started: tenant_deleted_since the kept snapshots hold t2, '
                      'deleted since the commit; the shared worker was not started again', self.log_stream.getvalue())
        self.assertEqual(release.read_json(self.permit)['commit'], NEW)
        self.assertEqual(len(self.compose_stops()), stops)
        self.assertFalse(self.pool.marker.exists() or (self.state / 'run.json').exists())

    def test_any_failure_between_the_fence_and_the_rollback_gives_the_worker_its_permit_back(self):
        failures = {'fence_worker': release.FencePersistenceError(self.permit), 'drain_worker': RuntimeError('x'),
                    'require_same_tenants': KeyError('LIWAN_TENANT_REGISTRY_DIR'), 'drop_ephemeral_demos': OSError('disk'),
                    'assert_runtime_role': KeyboardInterrupt()}
        for step, failure in failures.items():
            with self.subTest(step=step):
                self.setUp()
                self.committed()
                real, run_stops = getattr(release.Releaser, step), len(self.compose_stops())

                def failing(releaser, *args, real=real, failure=failure):
                    if releaser.hold is None:  # the first comparison, before the waits
                        return real(releaser, *args)
                    self.permit.unlink(missing_ok=True)
                    self.worker_running = False
                    raise failure

                with mock.patch.object(release.Releaser, step, failing):
                    if isinstance(failure, KeyboardInterrupt):
                        with self.assertRaises(KeyboardInterrupt):
                            self.emergency()
                    else:
                        self.assertEqual(self.emergency(), release.EXIT_FAILED)
                        self.assertEqual(self.result(), 'failed fence_persistence_failed' if step == 'fence_worker'
                                         else f'failed unexpected_error {type(failure).__name__}')
                permit = release.read_json(self.permit)
                self.assertEqual((permit['commit'], permit['state'], self.worker_running), (NEW, 'committed', True))
                self.assertEqual(len(self.compose_stops()), run_stops)
                self.assertFalse((self.state / 'run.json').exists() or self.pool.marker.exists())
                self.assertTrue(self.pool.grace.exists())

    def assert_only_the_deleted_tenant_is_named(self):
        refusal = next(line for line in self.log_stream.getvalue().splitlines() if 'the kept snapshots hold' in line)
        self.assertIn('the kept snapshots hold t2, deleted since the commit', refusal)

    def test_the_emergency_restore_is_refused_when_a_tenant_is_deleted_while_it_waits_for_a_backup(self):
        self.two_tenants()
        self.committed()
        self.fake_clock()
        with contextlib.ExitStack() as backup:
            backup.enter_context(backup_lock.database_lock('tenant_one'))

            def the_deletion_and_then_the_backup_end():
                self.delete_tenant_two()
                backup.close()

            self.on_sleep = the_deletion_and_then_the_backup_end
            self.assert_refused_after_the_drain('tenant_deleted_since')
        self.assert_only_the_deleted_tenant_is_named()

    def test_the_emergency_restore_is_refused_when_a_tenant_is_deleted_while_the_worker_drains(self):
        self.two_tenants()
        self.committed()

        def the_last_effect_is_a_deletion(argv, _stdin):
            if argv[:2] == ['systemctl', 'stop']:
                self.delete_tenant_two()

        self.on_command = the_last_effect_is_a_deletion
        self.assert_refused_after_the_drain('tenant_deleted_since')
        self.assert_only_the_deleted_tenant_is_named()

    def test_the_emergency_restore_is_refused_when_the_registry_cannot_be_read_again_after_the_drain(self):
        self.two_tenants()
        self.committed()

        def the_second_listing_fails(argv, _stdin):
            if argv[0] == 'node' and '--list' in argv and not self.worker_running:
                raise CommandFailed(argv, 1)

        self.on_command = the_second_listing_fails
        self.assert_refused_after_the_drain('tenant_registry_unavailable')
        self.on_command = None
        self.assertEqual(self.emergency(), release.EXIT_FAILED)  # the same command succeeds once the registry answers
        self.assertEqual(self.result(), 'rolled back emergency_restore')

    def test_the_emergency_restore_is_refused_before_anything_when_the_registry_cannot_be_read(self):
        self.committed()
        for failure in (release.ReleaseError('tenant_registry_unavailable'), OSError('shared env')):
            with self.subTest(failure=type(failure).__name__), \
                    mock.patch.object(release.Releaser, 'tenants', side_effect=failure):
                self.assert_refused_and_untouched('tenant_registry_unavailable')

    def test_the_emergency_restore_stays_refused_after_the_deletion_removed_the_copies(self):
        self.two_tenants()
        self.committed()
        self.delete_tenant_two()
        self.remove_copies_of_tenant_two()
        self.assert_refused_and_untouched('tenant_deleted_since')
        self.assert_only_the_deleted_tenant_is_named()

    def once_at(self, matches, act):
        """Run ``act`` once, at the first command ``matches(argv, stdin)`` picks."""
        fired = []

        def hook(argv, stdin):
            if not fired and matches(argv, stdin or ''):
                fired.append(argv)
                act()

        self.on_command = hook
        return fired

    def test_the_emergency_restore_is_refused_when_a_tenant_is_deleted_between_the_first_comparison_and_the_backup_hold(self):
        self.two_tenants()
        self.committed()
        fired = self.once_at(lambda _argv, stdin: stdin.startswith("SELECT oid FROM pg_database WHERE datname = 'liwan_pre_"), self.delete_tenant_two)
        self.assert_refused_after_the_drain('tenant_deleted_since')
        self.assertTrue(fired)
        self.assert_only_the_deleted_tenant_is_named()

    def test_the_emergency_restore_is_refused_when_a_tenant_is_deleted_while_an_effect_container_finishes(self):
        self.two_tenants()
        self.committed()
        self.effect_containers = ['liwan-odoo-effect-1']

        def the_deletion_effect_ends():
            self.delete_tenant_two()
            self.effect_containers = []

        self.on_sleep = the_deletion_effect_ends
        self.assert_refused_after_the_drain('tenant_deleted_since')
        self.assert_only_the_deleted_tenant_is_named()

    def test_the_emergency_restore_names_only_the_tenant_that_was_deleted_when_it_is_the_first_one(self):
        self.two_tenants()
        self.committed()

        def delete_tenant_one():
            self.postgres.databases.discard('tenant_one')
            self.tenant_entry = {'tenantId': 't2', 'database': 'tenant_two', 'filestore': 'tenant_two', 'enabled': True}

        self.once_at(lambda argv, _stdin: argv[:2] == ['systemctl', 'stop'], delete_tenant_one)
        self.assert_refused_after_the_drain('tenant_deleted_since')
        refusal = next(line for line in self.log_stream.getvalue().splitlines() if 'the kept snapshots hold' in line)
        self.assertIn('the kept snapshots hold t1, deleted since the commit', refusal)

    def test_the_emergency_restore_is_refused_when_the_second_comparison_reads_a_broken_registry(self):
        def not_json(_argv, _stdin):
            return 0, 'not json'

        def bad_entry(_argv, _stdin):
            return 0, json.dumps([{'tenantId': 't1', 'database': 'a', 'filestore': 'b'}])

        def cannot_start(_argv, _stdin):
            raise OSError('node is missing')

        for answer, reason in ((not_json, 'tenant_registry_unavailable'), (bad_entry, 'invalid_tenant_registry'),
                               (cannot_start, 'tenant_registry_unavailable')):
            with self.subTest(answer=answer.__name__):
                self.setUp()
                self.two_tenants()
                self.committed()
                real = self.runner.answer

                def answering(argv, stdin, real=real, answer=answer):
                    if argv[0] == 'node' and '--list' in argv and not self.worker_running:
                        return answer(argv, stdin)
                    return real(argv, stdin)

                self.runner.answer = answering
                self.assert_refused_after_the_drain(reason)

    @contextlib.contextmanager
    def hanging(self, matches):
        """Every command ``matches(argv)`` picks never ends: the real ``Runner`` gets the timeout the release passed and its child
        runs past it, so the failure is the one a host would see. Yields those timeouts, one per command."""
        real, expired = self.runner.answer, []

        def answering(argv, stdin):
            if not matches(argv):
                return real(argv, stdin)
            expired.append(self.runner.timeouts[-1])
            with mock.patch.object(subprocess, 'run', side_effect=subprocess.TimeoutExpired(argv, expired[-1])):
                return Runner(make_log([], self.log_stream))(argv, timeout=expired[-1], check=False)  # the fake runner raises for a checked one

        with mock.patch.object(self.runner, 'answer', answering):
            yield expired

    @contextlib.contextmanager
    def the_listing_hangs(self, when=lambda: True):
        """The registry's tenant listing never answers while ``when()``."""
        with self.hanging(lambda argv: argv[0] == 'node' and '--list' in argv and when()) as expired:
            yield
        self.assertEqual(expired, [release.cli.REGISTRY_TIMEOUT_SECONDS])
        self.assertIn('the tenant registry could not be compared with the kept snapshots (the registry listing did not answer '
                      f'within {release.cli.REGISTRY_TIMEOUT_SECONDS} seconds)', self.log_stream.getvalue())

    # --- the registry's bound database list does not answer -----------------------------------------------------------
    @contextlib.contextmanager
    def the_bound_list_hangs(self, phase=None):
        """The registry's bound database list never answers, in every phase or only while the journal is at ``phase``; every such
        read had the ceiling, and the log says that it ran out."""
        def matches(argv):
            return argv[0] == 'node' and '--databases' in argv and phase in (None, self.phase_record().get('phase'))

        with self.hanging(matches) as expired:
            yield
        self.assertEqual(set(expired), {release.cli.REGISTRY_TIMEOUT_SECONDS})
        self.assertIn(f'the registry listing did not answer within {release.cli.REGISTRY_TIMEOUT_SECONDS} seconds', self.log_stream.getvalue())

    def assert_the_served_release_has_its_worker(self, state):
        permit = release.read_json(self.permit)
        self.assertEqual((permit['commit'], permit['state'], self.worker_running), (OLD, state, True))
        self.assertEqual((self.served(), self.compose_stops(), self.pool.marker.exists()), (OLD, [], False))
        self.assertFalse((self.state / 'run.json').exists() or (self.state / 'halted.json').exists())

    def test_a_bound_list_that_hangs_in_prepare_ends_the_run_with_the_worker_untouched(self):
        with self.the_bound_list_hangs('verified'):
            self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back tenant_registry_unavailable')
        self.assertEqual(self.worker_mutations(), [])
        self.assert_the_served_release_has_its_worker('committed')
        self.assertFalse((self.state / 'failed.json').exists())  # the next run tries the candidate again
        self.assertEqual(self.main(), release.EXIT_OK)

    def test_a_bound_list_that_hangs_in_a_resumed_prepare_starts_the_worker_the_killed_run_had_fenced(self):
        self.interrupted('verified')
        release.write_json(self.state / 'run.json', {**self.phase_record(), 'workerFenceStarted': True})
        self.permit.unlink()
        self.reboot_worker()
        self.assertFalse(self.worker_running)
        with self.the_bound_list_hangs('verified'):
            self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back tenant_registry_unavailable')
        self.assert_the_served_release_has_its_worker('rolled_back')

    def test_a_bound_list_that_hangs_at_the_inventory_starts_the_stopped_worker_again(self):
        with self.the_bound_list_hangs('quiescing'):
            self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back tenant_registry_unavailable')
        self.assertEqual([call[1] for call in self.worker_mutations()], ['stop', 'start'])
        self.assert_the_served_release_has_its_worker('rolled_back')
        self.assertEqual(release.read_json(self.state / 'failed.json')['reason'], 'tenant_registry_unavailable')

    def test_a_bound_list_that_hangs_at_the_capture_of_an_old_record_starts_the_stopped_worker_again(self):
        self.interrupted('captured')
        self.without_bound(self.state / 'run.json')
        with self.the_bound_list_hangs('captured'):
            self.assertEqual(self.main(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused bound_databases_unreadable')
        self.assertIn('the registry cannot be read (tenant_registry_unavailable: the registry listing did not answer within',
                      self.log_stream.getvalue())
        self.assertFalse(self.commands('capture'))
        self.assert_the_served_release_has_its_worker('rolled_back')

    def test_a_bound_list_that_hangs_for_an_old_record_past_the_stop_leaves_the_run_as_it_was_and_the_next_command_ends_it(self):
        """The site is in maintenance and its databases may be half swapped: no worker may start before the run ends."""
        for phase in ('stopping', 'snapshotted', 'upgrading', 'starting', 'rolling_back', 'rolled_back', 'opening'):
            for argv in ((), ('rollback', '--environment', 'staging')):
                with self.subTest(phase=phase, command=argv[:1] or 'run'):
                    self.setUp()
                    self.interrupted('rolling_back' if phase == 'rolled_back' else phase)
                    if phase == 'rolled_back':  # the swap is done and only the ending of the rollback is left
                        for name in ('liwan_control', 'tenant_one'):
                            self.postgres.databases.discard(databases.snapshot_name(name))
                        release.write_json(self.state / 'run.json', {**self.phase_record(), 'phase': phase, 'failure': 'upgrade_failed',
                                                                     'failedPhase': 'upgrading'})
                    self.without_bound(self.state / 'run.json')
                    journal, before = (self.state / 'run.json').read_bytes(), len(self.sql)
                    with self.the_bound_list_hangs():
                        self.assertEqual(self.main(*argv), release.EXIT_REFUSED)
                    self.assertEqual(self.result(), 'refused bound_databases_unreadable')
                    self.assertEqual(((self.state / 'run.json').read_bytes(), self.sql[before:], self.compose_stops()), (journal, [], []))
                    self.assertFalse(self.worker_running or self.permit.exists() or (self.state / 'halted.json').exists())
                    self.main(*argv)
                    self.assertFalse((self.state / 'run.json').exists(), self.result())
                    self.assertTrue(self.worker_running and self.permit.exists())

    def test_a_refused_rollback_of_an_old_halted_record_keeps_the_halt_that_stops_the_next_run(self):
        self.interrupted('rolling_back')
        self.without_bound(self.state / 'run.json')
        for name in ('halted.json', 'failed.json'):
            release.write_json(self.state / name, {'commit': NEW, 'phase': 'upgrading', 'reason': 'rollback_command_failed', 'at': 'now'})
        files = {name: (self.state / name).read_bytes() for name in ('run.json', 'halted.json', 'failed.json')}
        with self.the_bound_list_hangs():
            self.assertEqual(self.main('rollback', '--environment', 'staging'), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused bound_databases_unreadable')
        self.assertEqual({name: (self.state / name).read_bytes() for name in files}, files)
        self.assertEqual(self.main(), release.EXIT_HALTED)  # nothing rolls back by itself
        self.assertEqual(self.main('rollback', '--environment', 'staging'), release.EXIT_FAILED)
        self.assertFalse((self.state / 'halted.json').exists() or (self.state / 'run.json').exists())
        self.assertTrue(self.worker_running)

    def test_the_ending_of_a_cancelled_old_record_needs_no_bound_list(self):
        for argv in ((), ('rollback', '--environment', 'staging')):
            with self.subTest(command=argv[:1] or 'run'):
                self.setUp()
                self.interrupted('captured')
                release.write_json(self.state / 'run.json', {**self.phase_record(), 'phase': 'rolled_back', 'failure': 'backup_failed',
                                                             'failedPhase': 'captured', 'failureCode': release.EXIT_FAILED})
                self.without_bound(self.state / 'run.json')
                with self.hanging(lambda argv: argv[0] == 'node') as reads:
                    self.assertEqual(self.main(*argv), release.EXIT_FAILED)
                self.assertEqual((self.result(), reads), ('rolled back backup_failed', []))
                self.assert_the_served_release_has_its_worker('rolled_back')

    def test_a_bound_list_that_hangs_for_an_old_record_that_opened_keeps_both_fences_and_the_next_run_commits(self):
        self.interrupted('opened')
        self.without_bound(self.state / 'run.json')
        with self.the_bound_list_hangs():
            self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), f'incomplete {NEW} candidate_ingress_not_ready')
        self.assertIn('has no bound database list and the registry cannot be read', self.log_stream.getvalue().splitlines()[-2])
        self.assertTrue(self.pool.marker.exists())
        self.assertFalse(self.permit.exists() or self.worker_running)
        self.assertEqual(self.phase_record()['phase'], 'opened')
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual((self.served(), self.worker_running), (NEW, True))

    def test_a_bound_list_that_hangs_for_an_old_kept_record_refuses_the_emergency_restore_before_anything(self):
        self.committed()
        self.without_bound(self.pool.grace)
        with self.the_bound_list_hangs():
            self.assert_refused_and_untouched('bound_databases_unreadable')
        self.assertTrue(self.worker_running)
        self.assert_all_lockable()

    # --- a checkout's own check script does not end ---------------------------------------------------------------------
    def test_a_check_script_that_hangs_in_prepare_is_refused_before_anything_stops(self):
        for script in ('deploy/shared/validate_odoo_config.py', '--print-builds', '--print-external', 'deploy.stack.render'):
            with self.subTest(script):
                self.setUp()
                with self.hanging(lambda argv, script=script: script in ' '.join(argv)) as expired:
                    self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual((self.result(), expired), ('refused check_script_timed_out', [release.CHECK_SCRIPT_TIMEOUT_SECONDS]))
                self.assertIn(f'did not end within {release.CHECK_SCRIPT_TIMEOUT_SECONDS} seconds', self.log_stream.getvalue())
                self.assert_the_served_release_has_its_worker('committed')
                self.assertEqual(self.main(), release.EXIT_OK)

    def test_an_upgrade_log_check_that_hangs_rolls_the_release_back(self):
        with self.hanging(lambda argv: 'tools/upgrade_log_guard.py' in ' '.join(argv)) as expired:
            self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual((self.result(), expired), ('rolled back check_script_timed_out', [release.CHECK_SCRIPT_TIMEOUT_SECONDS]))
        self.assertEqual((self.served(), self.worker_running), (OLD, True))

    def test_a_check_script_that_hangs_in_a_rollback_halts_it_and_rollback_finishes(self):
        for script in ('deploy/shared/validate_odoo_config.py', 'deploy.stack.render'):
            with self.subTest(script):
                self.setUp()
                if script == 'deploy.stack.render':  # a run reuses its bundles, so only a rollback in a new process renders again
                    self.interrupted('upgrading')
                else:
                    self.fail_health = True
                with self.hanging(lambda argv, script=script: script in ' '.join(argv)
                                  and self.phase_record().get('phase') == 'rolling_back') as expired:
                    self.assertEqual(self.main(), release.EXIT_ROLLBACK_FAILED)
                self.assertEqual((self.result(), set(expired)), ('halted check_script_timed_out', {release.CHECK_SCRIPT_TIMEOUT_SECONDS}))
                self.assertEqual(self.main('rollback', '--environment', 'staging'), release.EXIT_FAILED)
                self.assertEqual((self.served(), self.worker_running), (OLD, True))

    def left_at_rolled_back(self, *, opened):
        """A rollback whose ending did not finish: the previous release serves again but its worker did not start, or (not
        ``opened``) the run was killed while maintenance was still on."""
        self.fail_health = True
        if opened:
            self.worker_ready = False
            self.assertEqual((self.main(), self.result()), (release.EXIT_FAILED, f'incomplete {NEW} worker_not_ready'))
            self.worker_ready = True
        else:
            with mock.patch.object(release.Releaser, 'leave_maintenance', side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                self.main()
        self.assertEqual((self.phase_record()['phase'], self.pool.marker.exists()), ('rolled_back', not opened))

    def assert_the_unrendered_ending_halts(self, *command):
        """``command`` meets a renderer that hangs: the halt is recorded and one alert is sent."""
        self.alerts.clear()
        with self.hanging(lambda argv: 'deploy.stack.render' in argv) as expired:
            self.assertEqual(self.main(*command), release.EXIT_ROLLBACK_FAILED)
        self.assertEqual((self.result(), expired), ('halted check_script_timed_out', [release.CHECK_SCRIPT_TIMEOUT_SECONDS]))
        self.assertIn('deploy.stack.render', self.last_detail())
        halted = release.read_json(self.state / 'halted.json')
        self.assertEqual((halted['commit'], halted['reason'], halted['event']), (NEW, 'check_script_timed_out', 'deploy_rollback_failed'))
        self.assertEqual([argv[3] for argv in self.alerts], ['deploy_rollback_failed'])
        self.assertEqual(self.phase_record()['phase'], 'rolled_back')

    def assert_rollback_finishes_the_ending(self):
        swaps = self.renames()
        self.assertEqual((self.main(), self.result()), (release.EXIT_HALTED, 'halted check_script_timed_out'))
        self.assertEqual(self.main('rollback', '--environment', 'staging'), release.EXIT_FAILED)
        self.assertEqual((self.served(), self.worker_running, self.pool.marker.exists()), (OLD, True, False))
        self.assertFalse((self.state / 'halted.json').exists() or (self.state / 'run.json').exists())
        self.assertEqual(self.renames(), swaps)

    def test_a_render_that_hangs_at_a_resumed_rollback_ending_halts_it_and_rollback_finishes(self):
        for command in ('run', 'rollback'):
            with self.subTest(command):
                self.setUp()
                self.left_at_rolled_back(opened=False)
                self.assert_the_unrendered_ending_halts(command, '--environment', 'staging')
                self.assertTrue(self.pool.marker.exists())
                self.assertFalse(self.permit.exists() or self.worker_running)
                self.assert_rollback_finishes_the_ending()

    def test_a_render_that_hangs_after_the_previous_release_opened_halts_and_leaves_it_serving(self):
        for command in ('run', 'rollback'):
            for worker_running in (False, True):  # it did not start, or systemd started it since
                with self.subTest(command, worker_running=worker_running):
                    self.setUp()
                    self.left_at_rolled_back(opened=True)
                    self.worker_running = worker_running
                    permit = self.permit.read_bytes()
                    self.assertEqual(self.runner.tenant_request(write=True), 200)
                    self.runner.calls.clear()
                    self.assert_the_unrendered_ending_halts(command, '--environment', 'staging')
                    self.assertFalse(self.pool.marker.exists() or self.worker_mutations() or self.compose_stops())
                    self.assertEqual((self.permit.read_bytes(), self.worker_running), (permit, worker_running))
                    self.assertEqual(self.runner.tenant_request(write=True), 200)
                    self.assert_rollback_finishes_the_ending()

    def test_a_worker_that_does_not_stop_never_hides_the_halt_of_a_rollback_that_cannot_render(self):
        self.left_at_rolled_back(opened=False)
        self.stop_times_out = True
        self.assert_the_unrendered_ending_halts()
        self.assertIn('the shared worker may still be running', self.log_stream.getvalue())
        self.assertTrue(self.pool.marker.exists())
        self.assertFalse(self.permit.exists())

    def test_a_check_script_that_hangs_on_a_resume_before_the_stop_refuses_the_candidate_and_starts_the_worker(self):
        for phase in ('quiescing', 'captured'):
            with self.subTest(phase):
                self.setUp()
                self.interrupted(phase)
                self.assertFalse(self.worker_running)
                with self.hanging(lambda argv: 'deploy.stack.render' in argv) as expired:
                    self.assertEqual(self.main(), release.EXIT_REFUSED)
                self.assertEqual((self.result(), expired), ('refused check_script_timed_out', [release.CHECK_SCRIPT_TIMEOUT_SECONDS]))
                failed = release.read_json(self.state / 'failed.json')
                self.assertEqual((failed['commit'], failed['reason']), (NEW, 'check_script_timed_out'))
                self.assert_the_served_release_has_its_worker('rolled_back')

    def test_a_render_that_was_killed_half_way_is_never_used(self):
        """Its folder is cleared before the next render, by the same process and by the next one."""
        checkout = self.paths.releases / OLD
        real, killed = self.runner.answer, []

        def half_way(argv, stdin):
            if 'deploy.stack.render' not in argv or killed:
                return real(argv, stdin)
            out = Path(argv[argv.index('--out') + 1])
            code, output = real(argv, stdin)  # everything is written, the manifest too; then one file is cut short
            (out / 'compose.yml').write_text('services: {}\n')
            (out / 'left-over').write_text('x')
            killed.append(out)
            return (release.TIMED_OUT, output) if code == 0 else (code, output)

        def releaser():
            return release.Releaser('staging', release.load_config(self.paths, 'staging'), self.paths, self.runner,
                                    make_log([], self.log_stream), self.environ, self.machine, plan=self.plan, pool=self.pool)

        for another_process in (False, True):
            with self.subTest(another_process=another_process), mock.patch.object(self.runner, 'answer', half_way):
                killed.clear()
                first = releaser()
                with self.assertRaises(release.ReleaseError) as caught:
                    first.stack(checkout, self.pool.release_env)
                self.assertEqual(caught.exception.reason, 'check_script_timed_out')
                bundle = (releaser() if another_process else first).stack(checkout, self.pool.release_env)
                self.assertNotEqual(bundle.compose.read_text(), 'services: {}\n')
                self.assertFalse((killed[0] / 'left-over').exists())

    def test_a_listing_that_hangs_in_the_cleanup_leaves_the_run_for_the_next_one(self):
        with self.hanging(lambda argv: argv[0] == 'node' and '--list' in argv and self.phase_record().get('phase') == 'cleanup'):
            self.assertEqual(self.main(), release.EXIT_FAILED)
        self.assertEqual(self.result(), f'incomplete {NEW} tenant_registry_unavailable')
        self.assertEqual((self.served(), self.worker_running, self.pool.marker.exists()), (NEW, True, False))
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.result(), f'committed {NEW}')
        self.assert_every_copy_is_kept('tenant_one')

    def test_a_module_list_that_hangs_costs_the_templates_and_never_the_release(self):
        with self.hanging(lambda argv: release.RELEASE_MODULES_SCRIPT in ' '.join(argv)) as expired:
            self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(set(expired), {release.CHECK_SCRIPT_TIMEOUT_SECONDS})
        self.assertIn('tenant template: not built; the first provision builds it', self.log_stream.getvalue())
        self.assertEqual((self.served(), self.worker_running), (NEW, True))

    def test_the_emergency_restore_is_refused_before_anything_when_the_first_registry_listing_hangs(self):
        self.two_tenants()
        self.committed()
        kept, permit = self.kept_snapshot_databases(), self.permit.read_text()
        with self.the_listing_hangs():
            self.assert_refused_and_untouched('tenant_registry_unavailable')
        self.assertTrue(self.worker_running)
        self.assertEqual(self.permit.read_text(), permit)
        self.assertEqual(self.kept_snapshot_databases(), kept)
        self.assertFalse((self.state / 'run.json').exists() or (self.state / 'halted.json').exists())
        self.assert_all_lockable()

    def test_the_emergency_restore_gives_the_worker_back_when_the_second_registry_listing_hangs(self):
        self.two_tenants()
        self.committed()
        with self.the_listing_hangs(when=lambda: not self.worker_running):
            self.assert_refused_after_the_drain('tenant_registry_unavailable')

    def test_the_emergency_restore_is_refused_when_the_registry_file_is_gone_at_the_second_comparison(self):
        self.two_tenants()
        self.committed()
        self.once_at(lambda argv, _stdin: argv[:2] == ['systemctl', 'stop'], self.registry_file.unlink)
        self.assert_refused_after_the_drain('tenant_registry_unavailable')

    def test_the_emergency_restore_calls_no_tenant_deleted_when_the_registry_file_is_not_there(self):
        self.committed()
        self.registry_file.unlink()
        self.assert_refused_and_untouched('tenant_registry_unavailable')
        self.assertIn(f'{self.registry_file} is not there', self.last_detail())

    def test_no_worker_can_run_between_the_second_comparison_and_the_last_database_swap(self):
        """The second comparison is the last one, so it holds only while nothing can retire a tenant after it."""
        self.two_tenants()
        self.committed()
        seen, listings = [], []

        def watch(argv, stdin):
            if argv[0] == 'node' and '--list' in argv:
                listings.append(self.worker_running)
            if len(listings) == 2:
                seen.append((self.worker_running, self.permit.exists(), argv[:2] == ['systemctl', 'start'], 'RENAME TO' in (stdin or '')))

        self.on_command = watch
        self.assertEqual(self.emergency(), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back emergency_restore')
        self.assertEqual(listings, [True, False])
        last_swap = max(index for index, entry in enumerate(seen) if entry[3])
        self.assertEqual({entry[:3] for entry in seen[:last_swap + 1]}, {(False, False, False)})

    def test_a_registry_change_after_the_second_comparison_is_not_looked_at_again(self):
        for point, matches in (('before_the_role_check', lambda _argv, stdin: 'privileged_or_missing_role' in stdin),
                               ('during_the_swap', lambda _argv, stdin: 'RENAME TO' in stdin)):
            with self.subTest(point=point):
                self.setUp()
                self.two_tenants()
                self.committed()
                stopped = []

                def retire(stopped=stopped):
                    stopped.append(not self.worker_running and not self.permit.exists())
                    self.tenant_names = ['tenant_one']

                def after_the_drain(argv, stdin, matches=matches):
                    return not self.worker_running and matches(argv, stdin)

                self.once_at(after_the_drain, retire)
                self.assertEqual(self.emergency(), release.EXIT_FAILED)
                self.assertEqual(self.result(), 'rolled back emergency_restore')
                self.assertEqual(stopped, [True])

    def test_a_rolled_back_or_cancelled_run_gives_the_worker_its_permit_before_the_work_folder_is_removed(self):
        for ending in ('rollback', 'cancel'):
            with self.subTest(ending=ending):
                self.setUp()
                self.seed_run_folder()
                removal, seen = release.Releaser.remove_capture_work, []

                def watched(releaser, run, removal=removal, seen=seen):
                    seen.append((self.worker_running, self.permit.exists(), (self.state / 'run.json').exists()))
                    removal(releaser, run)

                with mock.patch.object(release.Releaser, 'remove_capture_work', watched):
                    self.end_a_run(ending)
                self.assertEqual(seen, [(True, True, True)])

    def copy_stops_half_way(self, database, error):
        """The `cp -al` of ``database``'s files leaves a partial copy and then raises ``error``: a failure, or a kill of the release."""
        partial = self.filestore(database).with_name(database + '.pre')

        def stop(argv, _stdin):
            if argv[0] == 'cp' and argv[-1] == str(partial.resolve()):
                (partial / 'ab').mkdir(parents=True)
                (partial / 'ab/partial-file').write_text('old')
                raise error(argv, 1) if error is CommandFailed else error

        self.on_command = stop
        return partial

    def killed_in_the_second_copy(self):
        """tenant_one's copy is recorded, tenant_two's was cut short by a kill."""
        self.two_tenants()
        partial = self.copy_stops_half_way('tenant_two', KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.main()
        self.on_command = None
        run = self.phase_record()
        self.assertEqual((run['phase'], set(run['snapshots'])), ('snapshotted', {'tenant_one'}))
        self.assertTrue((partial / 'ab/partial-file').exists())
        return partial, run['snapshots']['tenant_one']['filestoreInode']

    def assert_only_the_partial_copy_is_gone(self, partial):
        self.assertFalse(partial.exists() or (self.state / 'run.json').exists())
        for database in self.tenant_names:
            self.assertEqual((self.filestore(database) / 'f').read_text(), 'old')

    def test_a_partial_copy_of_files_never_outlives_a_run_that_is_rolled_back(self):
        def roll_back():
            self.main('rollback', '--environment', 'staging')

        def resume_and_fail_again():
            self.copy_stops_half_way('tenant_two', CommandFailed)
            self.main()

        def resume_and_fail_before_the_copy():
            original = self.runner.answer
            self.runner.answer = lambda argv, stdin: (1, '') if 'CREATE DATABASE' in stdin else original(argv, stdin)
            self.main()

        def killed_in_the_rollback_too():
            with mock.patch.object(release.Releaser, 'start_private', side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                self.main('rollback', '--environment', 'staging')
            self.main('rollback', '--environment', 'staging')

        for end in (roll_back, resume_and_fail_again, resume_and_fail_before_the_copy, killed_in_the_rollback_too):
            with self.subTest(end=end.__name__):
                self.setUp()
                partial, recorded = self.killed_in_the_second_copy()
                there = []
                with mock.patch.object(release.Releaser, 'start_worker', lambda _releaser, there=there, partial=partial: there.append(partial.exists())):
                    end()
                self.on_command = None
                self.assertTrue(self.result().startswith('rolled back '), self.result())
                self.assertEqual(there, [False])  # gone before the worker, and with it a deletion, may run
                self.assert_only_the_partial_copy_is_gone(partial)
                self.assertEqual(self.filestore('tenant_one').stat().st_ino, recorded)  # the recorded copy was swapped back, not removed

    def test_a_partial_copy_of_files_is_replaced_by_a_whole_one_when_the_run_resumes_and_commits(self):
        partial, _recorded = self.killed_in_the_second_copy()
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual([path.name for path in partial.iterdir()], ['f'])
        self.assertEqual(self.grace()['snapshots']['tenant_two']['filestoreInode'], partial.stat().st_ino)
        self.assertEqual(self.emergency(), release.EXIT_FAILED)  # and the kept copies still restore the previous release
        self.assertEqual(self.result(), 'rolled back emergency_restore')

    def test_a_partial_copy_of_files_that_cannot_be_removed_keeps_the_run_unfinished_and_the_site_serving(self):
        partial, _recorded = self.killed_in_the_second_copy()
        rollback = ('rollback', '--environment', 'staging')
        with self.removing_entry('partial-file', self.removal_denied):
            self.assertEqual(self.main(*rollback), release.EXIT_FAILED)
            self.assertEqual(self.result(), 'failed capture_work_not_removed')
            self.assertIn(f"remove it as root: rm -rf -- '{partial.resolve()}'. ", self.log_stream.getvalue())
            self.assertEqual(self.runner.tenant_request(), 200)
            self.assertTrue(self.permit.exists() and self.worker_running)
            self.assertFalse(self.pool.marker.exists() or (self.state / 'halted.json').exists())
            self.assert_only_ends_the_run(rollback, release.EXIT_FAILED, 'failed capture_work_not_removed')
            self.assertTrue(partial.exists() and (self.state / 'run.json').exists())
        self.assertEqual(self.main(*rollback), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back operator_rollback')
        self.assert_only_the_partial_copy_is_gone(partial)

    def test_the_name_of_a_file_that_cannot_be_removed_from_a_partial_copy_is_never_printed(self):
        """The Odoo user can choose it, and the log prints a command that root runs."""
        name = "x'; touch INJECTED; '"
        for failure, reason in ((PermissionError(errno.EPERM, 'Operation not permitted', name), 'Operation not permitted'),
                                (OSError(None, None, name), 'OSError')):  # rmtree's own, for a folder swapped while it is opened
            with self.subTest(reason=reason):
                self.setUp()
                partial, _recorded = self.killed_in_the_second_copy()
                (partial / name).mkdir()  # an error raised while a folder is removed names the file or the folder that holds it
                (partial / name / name).write_text('planted')
                with self.removing_entry(name, mock.Mock(side_effect=failure)):
                    self.assertEqual(self.main('rollback', '--environment', 'staging'), release.EXIT_FAILED)
                self.assertEqual(self.result(), 'failed capture_work_not_removed')
                self.assertNotIn('INJECTED', self.log_stream.getvalue())
                self.assertIn(f"{partial.resolve()} was not removed ({reason}) and is an unfinished copy of the files of a workspace. "
                              f"Fix the cause and remove it as root: rm -rf -- '{partial.resolve()}'. ", self.log_stream.getvalue())

    def renamed_by_a_deletion(self, copy):
        """The name a workspace deletion gives ``copy`` before it removes it (``remove_tree`` of tenant_drop_files.py)."""
        return copy.with_name(copy.name + '.deleting-11111111-2222-4333-8444-555555555555')

    def test_a_partial_copy_of_files_that_a_deletion_renamed_does_not_outlive_the_run(self):
        partial, _recorded = self.killed_in_the_second_copy()
        rollback = ('rollback', '--environment', 'staging')
        renamed, live = self.renamed_by_a_deletion(partial), self.filestore('tenant_two')
        neighbour = partial.with_name('tenant_two_x.pre')
        others = [neighbour, self.renamed_by_a_deletion(neighbour), self.renamed_by_a_deletion(live),
                  self.renamed_by_a_deletion(partial.with_name('tenant_one.pre'))]  # tenant_one's copy was recorded
        for other in others:
            other.mkdir()
            (other / 'f').write_text('kept')
        with self.removing_entry('partial-file', self.removal_denied):
            self.assertEqual(self.main(*rollback), release.EXIT_FAILED)
            self.assertTrue(self.worker_running)
            partial.rename(renamed)  # the served worker deletes the workspace, and cannot remove what root owns
            self.assert_only_ends_the_run(rollback, release.EXIT_FAILED, 'failed capture_work_not_removed')
            self.assertIn(f"remove it as root: rm -rf -- '{renamed.resolve()}'. ", self.log_stream.getvalue())
            self.assertTrue((renamed / 'ab/partial-file').exists() and (self.state / 'run.json').exists())
        self.assertEqual(self.main(*rollback), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back operator_rollback')
        self.assertFalse(renamed.exists())
        self.assert_only_the_partial_copy_is_gone(partial)
        self.assertEqual([(other / 'f').read_text() for other in others], ['kept'] * len(others))

    def test_a_name_that_no_deletion_gives_a_partial_copy_of_files_is_ignored_and_never_printed(self):
        """The Odoo user can create entries beside the copies, and the log prints a command that root runs."""
        partial, _recorded = self.killed_in_the_second_copy()
        renamed = self.renamed_by_a_deletion(partial)
        link, file = partial.with_name(partial.name + ".deleting-';touch INJECTED;'"), partial.with_name(partial.name + ".deleting-a'b")
        folders = [renamed.with_name(renamed.name + suffix) for suffix in ("';touch INJECTED;'", '\n', '0')]
        link.symlink_to(self.filestore('tenant_one'))
        file.write_text('planted')
        for folder in folders:
            folder.mkdir()
        self.assertEqual(self.main('rollback', '--environment', 'staging'), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'rolled back operator_rollback')
        self.assertNotIn('.deleting-', self.log_stream.getvalue())
        self.assertTrue(link.is_symlink() and file.is_file() and all(folder.is_dir() for folder in folders))
        self.assert_only_the_partial_copy_is_gone(partial)

    def test_the_release_finds_a_copy_under_the_name_the_deletion_really_gives_it(self):
        self.assertEqual(databases.DELETION_REQUEST_ID.pattern, tenant_drop_files.UUID_NAME.pattern)
        copy, request = self.filestore('tenant_two').resolve().with_name('tenant_two.pre'), '0a1b2c3d-2222-4333-8444-5555555eeeff'
        copy.mkdir(parents=True)
        with mock.patch.object(tenant_drop_files, '_remove_tree', side_effect=tenant_drop_files.FileRefused('remove_failed')), \
                self.assertRaisesRegex(tenant_drop_files.FileRefused, 'remove_failed'):
            tenant_drop_files.remove_tree(copy.parent, copy.name, tenant_drop_files.FILESTORE_NAME, request, False)
        self.assertFalse(copy.exists())
        with databases.opened_folder(copy.parent) as folder:
            self.assertEqual(databases.renamed_by_deletion(folder, copy.name), [f'{copy.name}.deleting-{request}'])

    def test_a_deletion_scan_refreshes_the_open_directory_description(self):
        """OverlayFS can keep an old listing on the held description, including descriptors duplicated from it."""
        parent = self.root / 'scan'
        parent.mkdir()
        name = 'tenant_two.pre.deleting-11111111-2222-4333-8444-555555555555'
        (parent / name).mkdir()
        listdir, duplicate = os.listdir, os.dup
        with databases.opened_folder(parent) as folder:
            stale = {folder}
            identity = os.fstat(folder)

            def duplicated(fd):
                copied = duplicate(fd)
                if fd in stale:
                    stale.add(copied)
                return copied

            def cached(fd):
                if fd in stale:
                    return []
                scanned = os.fstat(fd)
                self.assertEqual((scanned.st_dev, scanned.st_ino), (identity.st_dev, identity.st_ino))
                return listdir(fd)

            with mock.patch.object(os, 'listdir', cached), mock.patch.object(os, 'dup', duplicated):
                self.assertEqual(databases.renamed_by_deletion(folder, 'tenant_two.pre'), [name])
            remaining = os.fstat(folder)
            self.assertEqual((remaining.st_dev, remaining.st_ino), (identity.st_dev, identity.st_ino))

    def test_a_deletion_scan_stays_in_the_open_folder_when_its_path_is_replaced(self):
        parent, elsewhere = self.root / 'scan', self.root / 'elsewhere'
        parent.mkdir()
        elsewhere.mkdir()
        wanted = 'tenant_two.pre.deleting-11111111-2222-4333-8444-555555555555'
        planted = 'tenant_two.pre.deleting-aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
        (parent / wanted).mkdir()
        (elsewhere / planted).mkdir()
        with databases.opened_folder(parent) as folder:
            parent.rename(self.root / 'moved')
            parent.symlink_to(elsewhere)
            self.assertEqual(databases.renamed_by_deletion(folder, 'tenant_two.pre'), [wanted])
        self.assertTrue((elsewhere / planted).is_dir())

    def test_a_deletion_scan_closes_its_scan_descriptor_when_listing_fails(self):
        parent = self.root / 'scan'
        parent.mkdir()
        scanned = []

        def denied(fd):
            scanned.append(fd)
            raise PermissionError(errno.EACCES, 'scan denied')

        with databases.opened_folder(parent) as folder:
            with mock.patch.object(os, 'listdir', denied), self.assertRaisesRegex(PermissionError, 'scan denied'):
                databases.renamed_by_deletion(folder, 'tenant_two.pre')
            self.assertEqual(len(scanned), 1)
            os.fstat(folder)  # listing failure must leave the caller's descriptor usable
            with self.assertRaises(OSError):
                os.fstat(scanned[0])

    def test_a_partial_copy_of_files_is_never_removed_through_a_linked_folder(self):
        """The Odoo user owns the data folder: with a link in place of ``filestore`` root would remove what the link leads to."""
        rollback = ('rollback', '--environment', 'staging')
        for renamed in (False, True):
            with self.subTest(renamed=renamed):
                self.setUp()
                partial, _recorded = self.killed_in_the_second_copy()
                name = (self.renamed_by_a_deletion(partial) if renamed else partial).name
                folder, elsewhere = partial.parent.resolve(), self.root.resolve() / 'elsewhere'
                with self.removing_entry('partial-file', self.removal_denied):
                    self.assertEqual(self.main(*rollback), release.EXIT_FAILED)
                folder.rename(folder.with_name('real'))
                (elsewhere / name).mkdir(parents=True)
                (elsewhere / name / 'f').write_text('not a copy')
                folder.symlink_to(elsewhere)
                self.assertEqual((self.main(*rollback), self.result()), (release.EXIT_FAILED, 'failed capture_work_not_removed'))
                self.assertIn('was not removed (its folder is a symbolic link)', self.last_detail())
                self.assertNotIn('rm -rf', self.last_detail())  # as root it would follow the link too
                self.assertEqual((elsewhere / name / 'f').read_text(), 'not a copy')
                folder.unlink()
                folder.with_name('real').rename(folder)
                self.assertEqual((self.main(*rollback), self.result()), (release.EXIT_FAILED, 'rolled back operator_rollback'))
                self.assert_only_the_partial_copy_is_gone(partial)

    def test_a_file_name_the_odoo_user_chose_never_reaches_the_log_of_a_partial_copy(self):
        partial, _recorded = self.killed_in_the_second_copy()
        hostile = "x'; touch INJECTED;\nRESULT: committed"
        (partial / 'ab' / hostile).write_text('planted')

        def denied(_unlink, path, *_args, **_kwargs):
            raise PermissionError(errno.EACCES, 'denied', path)

        with self.removing_entry(hostile, denied):
            self.assertEqual(self.main('rollback', '--environment', 'staging'), release.EXIT_FAILED)
        self.assertEqual(self.result(), 'failed capture_work_not_removed')
        self.assertIn('was not removed (denied)', self.last_detail())
        self.assertNotIn('INJECTED', self.log_stream.getvalue())

    def test_a_partial_copy_of_files_that_a_deletion_renames_during_its_removal_does_not_outlive_the_run(self):
        partial, _recorded = self.killed_in_the_second_copy()
        rollback, renamed = ('rollback', '--environment', 'staging'), self.renamed_by_a_deletion(partial)
        with self.removing_entry('partial-file', self.removal_denied):
            self.assertEqual(self.main(*rollback), release.EXIT_FAILED)
        renames = []

        def renamed_meanwhile(unlink, *args, **kwargs):
            renames.append(partial.rename(renamed))
            unlink(*args, **kwargs)

        with self.removing_entry('partial-file', renamed_meanwhile):
            self.assertEqual(self.main(*rollback), release.EXIT_FAILED)
        self.assertEqual((renames, self.result()), ([renamed], 'rolled back operator_rollback'))
        self.assertFalse(renamed.exists())
        self.assert_only_the_partial_copy_is_gone(partial)

    def test_a_database_snapshot_that_failed_half_way_outlives_the_rollback_and_a_later_deletion_and_release(self):
        """Nothing of the release command drops the database once its tenant is gone: it was never recorded, and the deletion drops it
        by name. The files that were copied beside it go with the run."""
        self.two_tenants()
        partial = self.copy_stops_half_way('tenant_two', CommandFailed)
        self.freeze_time()
        self.assertEqual(self.main(), release.EXIT_FAILED)
        self.on_command = None
        self.assertEqual(self.result(), 'rolled back snapshotted_failed')
        copy = databases.snapshot_name('tenant_two')
        self.assertEqual(self.kept_snapshot_databases(), [copy])
        self.assertTrue(self.permit.exists() and self.worker_running)
        self.assertFalse(partial.exists() or self.pool.grace.exists() or (self.state / 'run.json').exists())
        self.assertEqual(self.emergency(OLD), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused no_grace_record')
        self.delete_tenant_two()
        self.tags['release/19.0.1.0.8'] = self.THIRD
        self.document = document(self.THIRD)
        self.add_config(f'{release.STAGING_MAINTENANCE_COMMIT_KEY}={self.THIRD}\n')
        self.expected_worker_commit = self.THIRD
        self.assertEqual(self.main(), release.EXIT_OK)
        self.assertEqual(self.served(), self.THIRD)
        self.assertIn(copy, self.kept_snapshot_databases())
        self.assertNotIn('tenant_two', self.grace()['snapshots'])
        self.assertFalse(partial.exists())

    def test_a_committed_run_that_cannot_remove_its_work_folder_blocks_the_restore_the_prune_and_the_next_release(self):
        self.freeze_time()
        self.seed_run_folder()
        with self.removing_entry('db.dump', self.removal_denied):
            self.assertEqual(self.main(), release.EXIT_FAILED)
            self.assertEqual(self.result(), f'incomplete {NEW} capture_work_not_removed')
            self.assert_refused_and_untouched('run_unfinished')
            self.assertEqual(self.main('rollback', '--environment', 'staging'), release.EXIT_REFUSED)
            self.assertEqual(self.result(), 'refused cleanup_cannot_roll_back')
            self.pass_hours(25)
            self.tags['release/19.0.1.0.8'] = self.THIRD
            self.assertEqual(self.main(), release.EXIT_FAILED)
            self.assertEqual(self.result(), f'incomplete {NEW} capture_work_not_removed')
            self.assertEqual(self.served(), NEW)
            self.assertEqual(self.prune_snapshots(), release.EXIT_REFUSED)
            self.assertEqual(self.result(), 'refused run_unfinished')
            self.assertTrue(self.kept_snapshot_databases())  # expired, and still there
            self.assertTrue(self.filestore('tenant_one').with_name('tenant_one.pre').is_dir())

    def test_the_emergency_restore_is_refused_while_a_backup_runs_and_nothing_is_touched(self):
        self.committed()
        self.fake_clock()
        with backup_lock.database_lock('tenant_one'):
            self.assert_refused_and_untouched('backup_in_progress')
        self.assertTrue(self.worker_running)
        self.assertFalse((self.state / 'run.json').exists() or (self.state / 'halted.json').exists())
        self.assert_all_lockable()  # nothing stayed held
        self.assertEqual(self.emergency(), release.EXIT_FAILED)  # the same command succeeds once the backup is over
        self.assertEqual(self.served(), OLD)

    def test_the_emergency_restore_is_refused_when_the_worker_does_not_drain_and_gets_its_permit_back(self):
        self.committed()
        self.stop_times_out = True
        before, sql_before = len(self.runner.calls), len(self.runner.stdins)
        self.assertEqual(self.emergency(), release.EXIT_REFUSED)
        self.assertEqual(self.result(), 'refused worker_drain_timed_out')
        self.assertFalse([call for call in self.runner.calls[before:] if 'compose' in call and 'stop' in call])
        self.assertFalse([sql for sql in self.runner.stdins[sql_before:]
                          if sql and ('RENAME TO' in sql or 'DROP DATABASE' in sql or 'ALLOW_CONNECTIONS' in sql)])
        self.assertEqual(self.served(), NEW)
        self.assertTrue(self.pool.grace.exists() and self.kept_snapshot_databases())
        self.assertFalse((self.state / 'run.json').exists() or (self.state / 'halted.json').exists()
                         or (self.state / 'failed.json').exists() or self.pool.marker.exists())
        permit = release.read_json(self.permit)
        self.assertEqual((permit['commit'], permit['state']), (NEW, 'committed'))
        self.assertTrue(self.worker_running)
        self.assertNotIn('WARNING', self.log_stream.getvalue())
        self.assert_all_lockable()

    def test_the_emergency_restore_is_refused_not_skipped_when_another_run_holds_a_lock(self):
        self.committed()
        for lock in (self.paths.state_root / 'lock', self.state / 'lock'):
            with self.subTest(lock=lock.name, where=str(lock.parent.name)):
                with open(lock, 'a+') as handle:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self.assertEqual(self.emergency(), release.EXIT_REFUSED)
                self.assertEqual(self.result(), 'refused lock_held')
                self.assertEqual(self.served(), NEW)
                self.assertTrue(self.pool.grace.exists())


if __name__ == '__main__':
    unittest.main()
