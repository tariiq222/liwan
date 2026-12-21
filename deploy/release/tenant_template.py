"""The prepared tenant template of a release: one sealed database with its filestore, cloned for every new tenant.

Installing every release addon into an empty database takes minutes; ``CREATE DATABASE ... TEMPLATE`` of a database
that already holds them takes seconds. A template is named from the Odoo image it was installed with and the modules
it holds, so a template of another release or another module set is simply another name and is never cloned by
mistake. It is built under a ``_build`` name and renamed only after its modules were read back as installed, so the
final name exists only complete. A sealed template accepts no connection (``ALLOW_CONNECTIONS false``) and grants the
runtime role nothing: Odoo never lists it, serves it or runs its cron, and no session can block a clone.

One implementation, two callers: the provision effect (``tools/shared_saas_lifecycle/odoo_effect.py``) builds the
template when it is missing and clones it; the release command runs this file to build it ahead of the first customer's workspace
and to drop the templates of releases it no longer keeps::

    python3 -B deploy/release/tenant_template.py build --project P --compose-file F --env-file E \\
        --classification-dir D --modules a,b,c
    python3 -B deploy/release/tenant_template.py prune --project P --compose-file F --env-file E --keep-tag <commit> ...

Every admin statement runs in database ``postgres``, except the fixed bootstrap in the still empty build database.
Nothing here reads or writes an Odoo table with SQL: the install, the module read-back and the new identity of a
clone go through Odoo itself.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deploy.release.databases import literal  # noqa: E402 - path set just above
from deploy.release.tenant_postgres import (  # noqa: E402
    ODOO_RUNTIME_ROLE, POSTGRES_ADMIN_ROLE, identifier, tenant_bootstrap_sql, tenant_create_database_sql,
    tenant_isolation_sql,
)

KEY_LENGTH = 16
TEMPLATE_PREFIX = 'liwan_template_'
BUILD_SUFFIX = '_build'
# `liwan_template_<image key>_<modules key>`, with `_build` while it is being installed.
TEMPLATE_DATABASE = re.compile(r'liwan_template_([0-9a-f]{16})_[0-9a-f]{16}(?:_build)?')
IMAGE_ID = re.compile(r'sha256:[0-9a-f]{64}')
MODULE = re.compile(r'[a-z][a-z0-9_]*')
FILESTORE_ROOT = '/var/lib/odoo/filestore'
CLASSIFICATION_MOUNT = '/run/liwan-runtime/classifications'
BUILD_CONTAINER_SUFFIX = '-template-build'
INSTALL_TIMEOUT_SECONDS = 1500
SHELL_TIMEOUT_SECONDS = 180
COMMAND_TIMEOUT_SECONDS = 90
# The longest a build can take: the install, its read-back, the nine short commands around them and the two that remove
# the container of a failed run. Whoever waits for a build (deploy/release/release.py) waits longer than this.
BUILD_WORST_CASE_SECONDS = INSTALL_TIMEOUT_SECONDS + SHELL_TIMEOUT_SECONDS + 11 * COMMAND_TIMEOUT_SECONDS
CLONE_TIMEOUT_SECONDS = 300
# The HTTP password check that verifies a provisioned tenant (tools/shared_saas_lifecycle/odoo_effect.py ``verify``).
PASSWORD_CHECK_TIMEOUT_SECONDS = 45
# The AI service setup that provisioning runs (odoo_effect.py ``run_ai_initialization``).
AI_SETUP_TIMEOUT_SECONDS = 300
TERMINATE_WAIT_MS = 10000  # pg_terminate_backend waits this long for each backend to be gone before the rename
BUILD_MARKER = 'LIWAN_TEMPLATE_BUILD:'
IDENTITY_MARKER = 'LIWAN_TENANT_IDENTITY:'
# What a clone must not share with its template: Odoo's per-database secret and identity, and the random token Odoo
# gives a record it creates during the install (a discuss channel's `uuid` is the secret of its invitation link; a
# calendar attendee's `access_token` is the secret of its invitation response link).
IDENTITY_PARAMETERS = ('database.secret', 'database.uuid')
IDENTITY_RECORD_TOKENS = (
    ('discuss.channel', 'uuid'),
    ('calendar.attendee', 'access_token'),
)
# The rule for every addon, present and future: nothing random that the install writes may reach two tenants. A build
# is sealed only when (a) every stored Char field whose default gives a new value on each call, and that has a value in
# the installed database, is listed in IDENTITY_RECORD_TOKENS (the identity step then regenerates it per tenant), and
# (b) every system parameter whose key matches SECRET_PARAMETER_PATTERN is one of IDENTITY_PARAMETERS (regenerated per
# tenant) or of NON_SECRET_PARAMETERS (a reviewed key that only looks like a secret). An addon that trips the check
# either stops creating the value at install, or its field or key is added to the fitting list in the same change.
SECRET_PARAMETER_PATTERN = 'secret|token|key|uuid'
NON_SECRET_PARAMETERS = ()


class TemplateError(ValueError):
    """A stop with a closed reason code; ``detail`` names what an operator must look at and holds no secret."""

    def __init__(self, code: str, detail: str = ''):
        super().__init__(code)
        self.detail = detail


def _key(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:KEY_LENGTH]


def image_key(image_id: str) -> str:
    if not isinstance(image_id, str) or not IMAGE_ID.fullmatch(image_id):
        raise TemplateError('template_image_invalid')
    return _key(image_id)


def template_name(image_id: str, modules: list[str]) -> str:
    """The one template of an Odoo image and a module set; the order of ``modules`` does not matter."""
    if (not isinstance(modules, list) or not modules or len(set(modules)) != len(modules)
            or not all(isinstance(name, str) and MODULE.fullmatch(name) for name in modules)):
        raise TemplateError('template_modules_invalid')
    return TEMPLATE_PREFIX + image_key(image_id) + '_' + _key(','.join(sorted(modules)))


def drop_sql(database: str) -> str:
    return f'DROP DATABASE IF EXISTS {identifier(database)} WITH (FORCE);\n'


def seal_sql(build: str, name: str) -> str:
    """Close the installed build database for good, then give it its final name.

    Closed to new connections first, so nothing reconnects between the terminate and the rename.
    """
    db = identifier(build)
    return (f'ALTER DATABASE {db} ALLOW_CONNECTIONS false;\n'
            f'SELECT pg_terminate_backend(pid, {TERMINATE_WAIT_MS}) FROM pg_stat_activity '
            f'WHERE datname = {literal(build)} AND pid <> pg_backend_pid();\n'
            f'REVOKE CONNECT ON DATABASE {db} FROM {identifier(ODOO_RUNTIME_ROLE)};\n'
            f'ALTER DATABASE {db} RENAME TO {identifier(name)};\n')


def clone_sql(name: str, database: str) -> str:
    """A tenant database copied from the sealed template, closed to every role but the runtime role.

    The copy carries what lives inside the database (tables, their owner, ``pg_trgm``, the grant on schema public);
    the database's own ACL is not copied, so the isolation runs again on the new database.
    """
    return (f'CREATE DATABASE {identifier(database)} TEMPLATE {identifier(name)} STRATEGY FILE_COPY;\n'
            + tenant_isolation_sql(database, ODOO_RUNTIME_ROLE))


def _filestore_script(body: str, **names: str) -> str:
    lines = ['import shutil', 'from pathlib import Path', f'root = Path({FILESTORE_ROOT!r})']
    lines += [f'{variable} = root / {value!r}' for variable, value in names.items()]
    return '\n'.join(lines) + '\n' + body


def remove_filestore_script(database: str) -> str:
    identifier(database)
    return _filestore_script('if target.exists():\n    shutil.rmtree(target)\n', target=database)


def prune_filestores_script(keep_image_keys: list[str]) -> str:
    """Remove every template filestore, sealed or half built, whose image key is not kept, whether or not its database
    still exists: a prune interrupted after the drop, or a build that died, leaves a directory no database names."""
    if not all(isinstance(key, str) and re.fullmatch(f'[0-9a-f]{{{KEY_LENGTH}}}', key) for key in keep_image_keys):
        raise TemplateError('template_image_invalid')
    return _filestore_script('import re\n'
                             f'template = re.compile({TEMPLATE_DATABASE.pattern!r})\n'
                             f'keep = {sorted(keep_image_keys)!r}\n'
                             'for entry in sorted(root.iterdir()) if root.is_dir() else []:\n'
                             '    match = template.fullmatch(entry.name)\n'
                             '    if match and match.group(1) not in keep and entry.is_dir() and not entry.is_symlink():\n'
                             '        shutil.rmtree(entry)\n')


def seal_filestore_script(build: str, name: str) -> str:
    """The build's filestore takes the template's name; a build that wrote no file leaves no directory."""
    identifier(build), identifier(name)
    return _filestore_script('if final.exists():\n    shutil.rmtree(final)\n'
                             'if source.exists():\n    source.rename(final)\n', source=build, final=name)


def copy_filestore_script(name: str, database: str) -> str:
    """The tenant's filestore starts as a copy of the template's; ``copytree`` refuses a target that exists."""
    identifier(name), identifier(database)
    return _filestore_script('if source.exists():\n    shutil.copytree(source, target)\n', source=name, target=database)


_BUILD_CHECK_SCRIPT = '''
template_build = {"installed": False, "unlisted_tokens": [], "unlisted_parameters": []}
try:
    modules = env["ir.module.module"]
    installed = set(modules.search([("state", "=", "installed")]).mapped("name"))
    pending = modules.search_count([("state", "in", ("to install", "to upgrade", "to remove"))])
    unlisted_tokens = []
    for name in sorted(env.registry):
        model = env[name]
        if model._abstract or model._transient or not model._auto:
            continue
        for field in model._fields.values():
            if (field.type != "char" or not field.store or field.compute or field.related or field.inherited
                    or not callable(field.default) or [name, field.name] in listed_tokens):
                continue
            if (field.default(model) != field.default(model)
                    and model.with_context(active_test=False).search_count([(field.name, "!=", False)], limit=1)):
                unlisted_tokens.append(name + "." + field.name)
    secret = re.compile(secret_pattern, re.IGNORECASE)
    unlisted_parameters = sorted(key for key in env["ir.config_parameter"].search([]).mapped("key")
                                 if secret.search(key) and key not in listed_parameters)
    template_build = {"installed": pending == 0 and set(expected_modules) <= installed,
                      "unlisted_tokens": unlisted_tokens, "unlisted_parameters": unlisted_parameters}
finally:
    env.cr.rollback()
print(build_marker + json.dumps(template_build))
'''


def build_check_script(modules: list[str]) -> str:
    """What must hold before a build is sealed, read through the ORM and rolled back.

    Odoo exits 0 from an install that left a module behind, so every module must read ``installed``. And the installed
    database must hold no random value the identity step would not replace (the rule is stated at
    ``IDENTITY_RECORD_TOKENS``): the script reports each unlisted token field that has a value and each unlisted
    system parameter whose key looks like a secret.
    """
    return ('import json\nimport re\n'
            f'expected_modules = json.loads({json.dumps(sorted(modules))!r})\n'
            f'listed_tokens = json.loads({json.dumps(IDENTITY_RECORD_TOKENS)!r})\n'
            f'listed_parameters = json.loads({json.dumps(IDENTITY_PARAMETERS + NON_SECRET_PARAMETERS)!r})\n'
            f'secret_pattern = {SECRET_PARAMETER_PATTERN!r}\n'
            f'build_marker = {BUILD_MARKER!r}\n' + _BUILD_CHECK_SCRIPT)


def require_build(output: str) -> None:
    """Refuse a build whose modules are not all installed, or that holds a random value no tenant step replaces."""
    report = _marked(output, BUILD_MARKER)
    if (not isinstance(report, dict) or set(report) != {'installed', 'unlisted_tokens', 'unlisted_parameters'}
            or report['installed'] is not True):
        raise TemplateError('template_modules_not_installed')
    unlisted = report['unlisted_tokens'] + report['unlisted_parameters']
    if unlisted:
        raise TemplateError('template_identity_unlisted', ', '.join(map(str, unlisted)))


_IDENTITY_SCRIPT = '''
tenant_identity = {"regenerated": False}
try:
    parameters = env["ir.config_parameter"]
    inherited = [parameters.get_param(key) for key in identity_parameters]
    parameters.init(force=True)
    tokens = []
    for model, field in identity_record_tokens:
        if model not in env:
            continue
        for record in env[model].with_context(active_test=False).search([]):
            inherited.append(record[field])
            record[field] = env[model].default_get([field])[field]
            tokens.append(record[field])
    env.flush_all()
    fresh = [parameters.get_param(key) for key in identity_parameters] + tokens
    assert all(fresh) and all(new != old for new, old in zip(fresh, inherited))
    env.cr.commit()
    tenant_identity = {"regenerated": True}
except Exception:
    env.cr.rollback()
print(identity_marker + json.dumps(tenant_identity))
if not tenant_identity["regenerated"]:
    raise SystemExit(1)
'''


def identity_script() -> str:
    """Give a cloned database its own identity, the way Odoo's own database duplication does.

    ``ir.config_parameter.init(force=True)`` regenerates ``database.secret``, ``database.uuid`` and
    ``database.create_date`` and resets ``web.base.url`` (the administrator step pins it to the routed host). Each
    record token of ``IDENTITY_RECORD_TOKENS`` gets a new value from its field's own default. The script commits only
    when every one of these values differs from what the template carried; otherwise it ends the shell, so nothing
    appended to it runs in a database that still has the template's identity.
    """
    return ('import json\n'
            f'identity_parameters = json.loads({json.dumps(IDENTITY_PARAMETERS)!r})\n'
            f'identity_record_tokens = json.loads({json.dumps(IDENTITY_RECORD_TOKENS)!r})\n'
            f'identity_marker = {IDENTITY_MARKER!r}\n' + _IDENTITY_SCRIPT)


def _marked(output: str, marker: str):
    """The JSON value of the one line that starts with ``marker``; None when there is no such line, or several."""
    rows = [line[len(marker):] for line in output.splitlines() if line.startswith(marker)]
    try:
        return json.loads(rows[0]) if len(rows) == 1 else None
    except ValueError:
        return None


def require_identity(output: str) -> None:
    if _marked(output, IDENTITY_MARKER) != {'regenerated': True}:
        raise TemplateError('tenant_identity_unverified')


def classification(database: str) -> dict:
    """The install creates the tenant profile from this file; every tenant of the shared stack is SaaS."""
    return {'schema_version': 1, 'database': database, 'commercial_mode': 'saas', 'entitlement_source': 'control_plane',
            'expected_valid_until': None, 'valid_until_action': 'preserve'}


class TenantTemplates:
    """The template steps, run through the caller's ``docker compose`` invocation and command runner.

    ``run(argv, stdin=..., timeout=...)`` returns the command's output and raises when it fails.
    """

    def __init__(self, compose: list[str], run):
        self.compose = compose
        self.run = run

    def _psql(self, database: str, sql: str, timeout: int = COMMAND_TIMEOUT_SECONDS) -> None:
        self.run(self.compose + ['exec', '-T', 'db', 'psql', '-U', POSTGRES_ADMIN_ROLE, '-d', database,
                                 '-v', 'ON_ERROR_STOP=1', '-q'], stdin=sql, timeout=timeout)

    def _query(self, sql: str) -> str:
        return self.run(self.compose + ['exec', '-T', 'db', 'psql', '-U', POSTGRES_ADMIN_ROLE, '-d', 'postgres',
                                        '-v', 'ON_ERROR_STOP=1', '-At', '-c', sql], timeout=COMMAND_TIMEOUT_SECONDS).strip()

    def _filestore(self, script: str) -> None:
        self.run(self.compose + ['exec', '-T', 'odoo', '/opt/venv/bin/python', '-c', script],
                 timeout=COMMAND_TIMEOUT_SECONDS)

    def _odoo(self, container: str, database: str, arguments: list[str], *, stdin: str = '', timeout: int) -> str:
        try:
            return self.run(self.compose + [
                'run', '--rm', '--no-deps', '-T', '--name', container,
                '-e', f'LIWAN_COMMERCIAL_CONFIG={CLASSIFICATION_MOUNT}/{database}.json',
                '--entrypoint', '/usr/local/bin/liwan-odoo', 'odoo', *arguments], stdin=stdin, timeout=timeout)
        except Exception:
            self._remove_container(container)
            raise

    def _remove_container(self, container: str) -> None:
        """A Compose client that failed or was killed for its timeout is no proof its container stopped: one left
        running would keep installing into the build database and hold its name against the next build."""
        for action in (['kill'], ['rm', '--force']):
            try:
                self.run(['docker', *action, container], timeout=COMMAND_TIMEOUT_SECONDS)
            except Exception:  # noqa: BLE001, S110 - the container is usually gone already; the failure being reported is the caller's
                pass

    def odoo_image(self) -> str:
        """The image reference of the rendered ``odoo`` service."""
        config = json.loads(self.run(self.compose + ['config', '--format', 'json'], timeout=COMMAND_TIMEOUT_SECONDS))
        image = config.get('services', {}).get('odoo', {}).get('image') if isinstance(config, dict) else None
        if not isinstance(image, str) or not image:
            raise TemplateError('template_image_invalid')
        return image

    def image_id(self, image: str) -> str:
        return self.run(['docker', 'image', 'inspect', '--format', '{{.Id}}', image],
                        timeout=COMMAND_TIMEOUT_SECONDS).strip()

    def name(self, modules: list[str]) -> str:
        return template_name(self.image_id(self.odoo_image()), modules)

    def exists(self, name: str) -> bool:
        result = self._query(f'SELECT count(*) FROM pg_database WHERE datname = {literal(name)} AND NOT datallowconn')
        if result not in ('0', '1'):
            raise TemplateError('template_observation_invalid')
        return result == '1'

    def build(self, name: str, modules: list[str], container: str, classification_dir: Path) -> None:
        """Install ``modules`` into the build database, read them back, then seal it under ``name``.

        ``classification_dir`` is the host directory the Odoo containers mount at ``CLASSIFICATION_MOUNT``. Whatever an
        interrupted build left under the build name is dropped first; the final name is untouched until the rename, so a
        failed build never leaves a template that looks usable. The build database is open to the runtime role while it is
        installed, so a build that fails for any reason drops it again before the error is raised.
        """
        build = name + BUILD_SUFFIX
        try:
            self._drop_build(build)
            self._install_and_seal(build, name, modules, container, classification_dir)
        except Exception as error:
            try:
                self._drop_build(build)  # drops are idempotent: nothing to drop is not an error
            except Exception as cleanup:
                raise TemplateError('template_build_cleanup_failed',
                                    f'{build} was left behind after {error}; drop it as the admin role') from cleanup
            raise

    def _drop_build(self, build: str) -> None:
        self._psql('postgres', drop_sql(build))
        self._filestore(remove_filestore_script(build))

    def _install_and_seal(self, build: str, name: str, modules: list[str], container: str, classification_dir: Path) -> None:
        self._psql('postgres', tenant_create_database_sql(build) + ';\n' + tenant_isolation_sql(build, ODOO_RUNTIME_ROLE))
        self._psql(build, tenant_bootstrap_sql(ODOO_RUNTIME_ROLE))
        classification_file = Path(classification_dir) / (build + '.json')
        temporary = classification_file.with_name(classification_file.name + '.tmp')
        temporary.write_text(json.dumps(classification(build)))
        temporary.chmod(0o644)  # the Odoo container reads it as another user
        os.replace(temporary, classification_file)
        try:
            self._odoo(container, build, ['-c', '/etc/odoo/odoo.conf', '-d', build, '-i', ','.join(sorted(modules)),
                                          '--without-demo=all', '--stop-after-init', '--no-http'],
                       timeout=INSTALL_TIMEOUT_SECONDS)
            output = self._odoo(container, build, ['shell', '-c', '/etc/odoo/odoo.conf', '-d', build, '--no-http'],
                                stdin=build_check_script(modules), timeout=SHELL_TIMEOUT_SECONDS)
        finally:
            classification_file.unlink(missing_ok=True)
        require_build(output)
        self._filestore(seal_filestore_script(build, name))
        self._psql('postgres', seal_sql(build, name))

    def ensure(self, modules: list[str], container: str, classification_dir: Path) -> tuple[str, bool]:
        """The sealed template for ``modules`` and whether this call had to build it."""
        name = self.name(modules)
        if self.exists(name):
            return name, False
        self.build(name, modules, container, classification_dir)
        return name, True

    def clone(self, name: str, database: str) -> None:
        self._psql('postgres', clone_sql(name, database), timeout=CLONE_TIMEOUT_SECONDS)
        self._filestore(copy_filestore_script(name, database))

    def prune(self, keep_image_ids: list[str]) -> list[str]:
        """Drop every template, sealed or half built, whose image is not kept; returns the database names dropped.

        The filestores go by their own names afterwards, so one whose database is already gone is removed too."""
        keep = {image_key(image_id) for image_id in keep_image_ids}
        names = self._query("SELECT datname FROM pg_database WHERE datname LIKE 'liwan\\_template\\_%' ORDER BY 1").split()
        dropped = []
        for name in names:
            match = TEMPLATE_DATABASE.fullmatch(name)
            if not match or match.group(1) in keep:
                continue
            self._psql('postgres', drop_sql(name))
            dropped.append(name)
        self._filestore(prune_filestores_script(sorted(keep)))
        return dropped


def run_command(argv: list[str], *, stdin: str = '', timeout: int = COMMAND_TIMEOUT_SECONDS) -> str:
    """The release command's runner: output is returned, never printed (an install log may name a secret)."""
    try:
        done = subprocess.run(argv, input=stdin, text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              check=False, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise TemplateError('template_command_timeout') from None
    if done.returncode != 0:
        raise TemplateError('template_command_failed')
    return done.stdout


def parse_args(argv):
    parser = argparse.ArgumentParser(prog='tenant_template.py')
    actions = parser.add_subparsers(dest='action', required=True)
    for action in ('build', 'prune'):
        command = actions.add_parser(action)
        command.add_argument('--project', required=True)
        command.add_argument('--compose-file', required=True)
        command.add_argument('--env-file', required=True)
        if action == 'build':
            command.add_argument('--classification-dir', required=True)
            command.add_argument('--modules', required=True)
        else:
            command.add_argument('--keep-tag', action='append', default=[])
    return parser.parse_args(argv)


def main(argv=None, run=run_command) -> int:
    args = parse_args(argv)
    compose = ['docker', 'compose', '--project-name', args.project, '--env-file', args.env_file, '--file', args.compose_file]
    templates = TenantTemplates(compose, run)
    try:
        if args.action == 'build':
            name, built = templates.ensure(args.modules.split(','), args.project + BUILD_CONTAINER_SUFFIX,
                                           Path(args.classification_dir))
            print(f'{name} built' if built else f'{name} exists')
        else:
            repository = templates.odoo_image().rsplit(':', 1)[0]
            kept = [templates.image_id(f'{repository}:{tag}') for tag in args.keep_tag]
            for name in templates.prune(kept):
                print(f'{name} dropped')
    except TemplateError as error:
        print(f'tenant template: {error}' + (f' ({error.detail})' if error.detail else ''), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
