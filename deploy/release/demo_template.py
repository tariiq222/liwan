"""The golden demo template of a release: one pre-seeded sealed database with its filestore, cloned for every 24h demo.

Cloned from the release's base tenant template (``deploy/release/tenant_template.py``), seeded with realistic Saudi
Arabic data via ``deploy/demo/seed_demo.py`` on stdin, verified through ``tenant_template.build_check_script``,
bootstrapped with the ``liwan_ai`` schema, and sealed so neither ``odoo`` nor ``liwan_ai`` can connect until a
disposable demo database is cloned from it.

One implementation, two callers: ``tools/shared_saas_lifecycle/demo_effect.py`` builds the template lazily when
missing (never the base template) and clones it; ``deploy/release/release.py`` runs the command line below to build the
template of the release it applies and to drop the templates of releases it no longer keeps. Both builders take the same
lock (``build_lock``, a ``flock`` on the file ``deploy/control-plane/init-host.sh`` creates), which waits at most
``DEMO_BUILD_WORST_CASE_SECONDS``::

    python3 -B deploy/release/demo_template.py build --project P --compose-file F --env-file E \\
        --classification-dir D --modules a,b,c [--seed-script S]
    python3 -B deploy/release/demo_template.py prune --project P --compose-file F --env-file E --keep-tag <commit> ...
"""
from __future__ import annotations

import argparse
import errno
import fcntl
import json
import os
import re
import stat
import sys
import time
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deploy.release import tenant_template  # noqa: E402 -- path set above so the script runs from any directory
from deploy.release.databases import literal  # noqa: E402 -- path set above
from deploy.release.tenant_postgres import ODOO_RUNTIME_ROLE, POSTGRES_ADMIN_ROLE, identifier  # noqa: E402 -- path set above
from deploy.release.tenant_template import TemplateError, TenantTemplates  # noqa: E402 -- path set above

DEMO_TEMPLATE_PREFIX = 'liwan_demo_template_'
# `liwan_demo_template_<image key>_<modules key>`, with `_build` while it is being seeded (max 59 <= 63 chars).
DEMO_TEMPLATE_DATABASE = re.compile(r'liwan_demo_template_([0-9a-f]{16})_[0-9a-f]{16}(?:_build)?')
# Every container suffix ends with `tenant_template.BUILD_CONTAINER_SUFFIX` (`-template-build`) so
# `odoo_effect.assert_no_effect_containers()` detects running demo template builds automatically.
DEMO_BUILD_CONTAINER_SUFFIX = '-demo-template-build'
AI_CONTROL_CONTAINER_SUFFIX = '-ai-control-demo-template-build'
AI_TENANT_CONTAINER_SUFFIX = '-ai-tenant-demo-template-build'

SEED_SCRIPT_PATH = Path('deploy/demo/seed_demo.py')
SEED_MARKER = 'LIWAN_DEMO_SEED:ok'
AI_TENANT_SCHEMA = Path('deploy/ai/tenant_schema.sql')
AI_ROLE = 'liwan_ai'

SEED_TIMEOUT_SECONDS = 300
# Worst-case runtime when the base template also has to be built + clone + seed + build_check + AI schema/init +
# seal or cleanup. Whoever waits for a demo template build waits longer than this.
DEMO_BUILD_WORST_CASE_SECONDS = (
    tenant_template.BUILD_WORST_CASE_SECONDS
    + tenant_template.CLONE_TIMEOUT_SECONDS
    + SEED_TIMEOUT_SECONDS
    + tenant_template.SHELL_TIMEOUT_SECONDS
    + 2 * tenant_template.AI_SETUP_TIMEOUT_SECONDS
    + 12 * tenant_template.COMMAND_TIMEOUT_SECONDS
)

# One golden template build at a time, across the effect and the command line: both drop ``<name>_build`` first and seal
# it by name, so a second build would drop the first one's database and the first would then seal an unseeded one.
# The lock is an advisory ``flock`` on a file beside the classification directory, in the control state directory. Only
# ``deploy/control-plane/init-host.sh`` creates it (effect account, worker group, 0640), so an account outside that group
# cannot open it and therefore cannot hold it. The kernel drops the lock when its holder dies.
TEMPLATE_LOCK_FILE = 'demo-template.lock'
TEMPLATE_LOCK_POLL_SECONDS = 10
LOCK_UNAVAILABLE = 'template_lock_unavailable'


@contextmanager
def build_lock(classification_dir: Path, progress=lambda: None):
    """Hold the build lock file beside the absolute directory ``classification_dir``; wait for it at most one worst-case
    build, calling ``progress`` on every poll so a waiting caller is never silent. A lock file that is missing, is no
    regular file or is open to other accounts is refused, never created or repaired here."""
    if not Path(classification_dir).is_absolute():
        raise TemplateError(LOCK_UNAVAILABLE)
    path = Path(classification_dir).parent / TEMPLATE_LOCK_FILE
    try:
        # O_NONBLOCK: opening a FIFO that took the file's place must be a refusal, not a wait.
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        raise TemplateError(LOCK_UNAVAILABLE, f'{path} is missing or cannot be opened; run init-host.sh') from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_mode & stat.S_IRWXO:
            raise TemplateError(LOCK_UNAVAILABLE, f'{path} is not a regular file closed to other accounts')
        deadline = time.monotonic() + DEMO_BUILD_WORST_CASE_SECONDS
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as error:
                if error.errno not in (errno.EAGAIN, errno.EACCES):
                    raise TemplateError(LOCK_UNAVAILABLE) from None
            if time.monotonic() >= deadline:
                raise TemplateError('template_lock_timeout')
            progress()
            time.sleep(TEMPLATE_LOCK_POLL_SECONDS)
        yield
    finally:
        os.close(fd)


def demo_template_name(image_id: str, modules: list[str]) -> str:
    """The one golden demo template of an Odoo image and a module set; the order of ``modules`` does not matter."""
    base = tenant_template.template_name(image_id, modules)
    return DEMO_TEMPLATE_PREFIX + base.removeprefix(tenant_template.TEMPLATE_PREFIX)


def demo_seal_sql(build: str, name: str) -> str:
    """Close the seeded demo build database to both ``odoo`` and ``liwan_ai``, then rename it to its sealed name."""
    db = identifier(build)
    return (
        f'ALTER DATABASE {db} ALLOW_CONNECTIONS false;\n'
        f'SELECT pg_terminate_backend(pid, {tenant_template.TERMINATE_WAIT_MS}) FROM pg_stat_activity '
        f'WHERE datname = {literal(build)} AND pid <> pg_backend_pid();\n'
        f'REVOKE CONNECT ON DATABASE {db} FROM {identifier(ODOO_RUNTIME_ROLE)};\n'
        'DO $$\n'
        'BEGIN\n'
        f'    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = {literal(AI_ROLE)}) THEN\n'
        f"        EXECUTE format('REVOKE CONNECT ON DATABASE %I FROM %I', {literal(build)}, {literal(AI_ROLE)});\n"
        '    END IF;\n'
        'END $$;\n'
        f'ALTER DATABASE {db} RENAME TO {identifier(name)};\n'
    )


def demo_clone_sql(name: str, database: str) -> str:
    """Clone a sealed golden demo template into ``database`` with CONNECT grants for both ``odoo`` and ``liwan_ai``.

    ``CREATE DATABASE ... TEMPLATE`` copies the ``liwan_ai`` schema, tables, extensions and schema grants from the
    sealed template, but not database-level ``datacl``; re-granting ``CONNECT`` to ``liwan_ai`` lets every cloned demo
    work with the AI service immediately without spawning a per-demo ``ai`` bootstrap container.
    """
    identifier(name)
    identifier(database)
    return (
        tenant_template.clone_sql(name, database)
        + 'DO $$\n'
        'BEGIN\n'
        f'    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = {literal(AI_ROLE)}) THEN\n'
        f"        EXECUTE format('GRANT CONNECT ON DATABASE %I TO %I', {literal(database)}, {literal(AI_ROLE)});\n"
        '    END IF;\n'
        'END $$;\n'
    )


def prune_demo_filestores_script(keep_image_keys: list[str]) -> str:
    """Remove every demo template filestore, sealed or half built, whose image key is not kept."""
    if not all(isinstance(key, str) and re.fullmatch(f'[0-9a-f]{{{tenant_template.KEY_LENGTH}}}', key)
               for key in keep_image_keys):
        raise TemplateError('template_image_invalid')
    return tenant_template._filestore_script(
        'import re\n'
        f'template = re.compile({DEMO_TEMPLATE_DATABASE.pattern!r})\n'
        f'keep = {sorted(keep_image_keys)!r}\n'
        'for entry in sorted(root.iterdir()) if root.is_dir() else []:\n'
        '    match = template.fullmatch(entry.name)\n'
        '    if match and match.group(1) not in keep and entry.is_dir() and not entry.is_symlink():\n'
        '        shutil.rmtree(entry)\n',
    )


class DemoTemplates:
    """Golden demo template build, clone and prune steps over ``TenantTemplates``."""

    def __init__(self, compose: list[str], run):
        self.compose = compose
        self.run = run
        self.base = TenantTemplates(compose, run)

    def _compose_config(self) -> dict:
        config = json.loads(self.run(self.compose + ['config', '--format', 'json'],
                                     timeout=tenant_template.COMMAND_TIMEOUT_SECONDS))
        if not isinstance(config, dict):
            raise TemplateError('template_image_invalid')
        return config

    def _ai_enabled(self) -> bool:
        config = self._compose_config()
        services = config.get('services')
        if not isinstance(services, dict):
            return False
        ai_service = services.get('ai')
        if not isinstance(ai_service, dict):
            return False
        env = ai_service.get('environment')
        if isinstance(env, dict):
            return bool(env.get('AI_DATABASE_URL'))
        return False

    def _ai(self, container: str, arguments: list[str]) -> None:
        try:
            self.run(
                self.compose + ['run', '--rm', '--no-deps', '-T', '--name', container, 'ai', *arguments],
                timeout=tenant_template.AI_SETUP_TIMEOUT_SECONDS,
            )
        except Exception:
            self.base._remove_container(container)
            raise

    def name(self, modules: list[str]) -> str:
        return demo_template_name(self.base.image_id(self.base.odoo_image()), modules)

    def build(
        self,
        name: str,
        base_name: str,
        modules: list[str],
        *,
        project: str,
        classification_dir: Path,
        seed_text: str,
        container_prefix: str | None = None,
    ) -> None:
        """Clone ``base_name`` into ``<name>_build``, seed via stdin, verify, bootstrap AI schema, and seal."""
        build = name + tenant_template.BUILD_SUFFIX
        prefix = container_prefix or project
        try:
            self.base._drop_build(build)
            self._seed_and_seal(build, name, base_name, modules, prefix, Path(classification_dir), seed_text)
        except Exception as error:
            try:
                self.base._drop_build(build)
            except Exception as cleanup:
                raise TemplateError(
                    'template_build_cleanup_failed',
                    f'{build} was left behind after {error}; drop it as the admin role',
                ) from cleanup
            raise

    def _seed_and_seal(
        self,
        build: str,
        name: str,
        base_name: str,
        modules: list[str],
        container_prefix: str,
        classification_dir: Path,
        seed_text: str,
    ) -> None:
        self.base.clone(base_name, build)
        classification_file = classification_dir / (build + '.json')
        temporary = classification_file.with_name(classification_file.name + '.tmp')
        temporary.write_text(json.dumps(tenant_template.classification(build)))
        temporary.chmod(0o644)
        os.replace(temporary, classification_file)
        container = container_prefix + DEMO_BUILD_CONTAINER_SUFFIX
        try:
            seed_output = self.base._odoo(
                container, build,
                ['shell', '-c', '/etc/odoo/odoo.conf', '-d', build, '--no-http'],
                stdin=seed_text, timeout=SEED_TIMEOUT_SECONDS,
            )
            if SEED_MARKER not in seed_output.splitlines():
                raise TemplateError('demo_seed_unverified')
            check_output = self.base._odoo(
                container, build,
                ['shell', '-c', '/etc/odoo/odoo.conf', '-d', build, '--no-http'],
                stdin=tenant_template.build_check_script(modules),
                timeout=tenant_template.SHELL_TIMEOUT_SECONDS,
            )
        finally:
            classification_file.unlink(missing_ok=True)
        tenant_template.require_build(check_output)
        ai_schema_path = ROOT / AI_TENANT_SCHEMA
        self.run(
            self.compose + [
                'exec', '-T', 'db', 'psql', '-U', POSTGRES_ADMIN_ROLE, '-d', 'postgres',
                '-v', 'ON_ERROR_STOP=1', '-q', '-v', f'tenant_db={build}',
            ],
            stdin=ai_schema_path.read_text(encoding='utf-8'),
            timeout=tenant_template.COMMAND_TIMEOUT_SECONDS,
        )
        if self._ai_enabled():
            self._ai(container_prefix + AI_CONTROL_CONTAINER_SUFFIX, ['python', '-m', 'liwan_ai_service.store', '--initialize-control'])
            self._ai(container_prefix + AI_TENANT_CONTAINER_SUFFIX, ['python', '-m', 'liwan_ai_service.store', '--initialize-tenant', build])
        self.base._filestore(tenant_template.seal_filestore_script(build, name))
        self.base._psql('postgres', demo_seal_sql(build, name))

    def ensure(
        self,
        modules: list[str],
        *,
        project: str,
        classification_dir: Path,
        seed_script: Path | None = None,
        container_prefix: str | None = None,
        build_base: bool = True,
    ) -> tuple[str, bool]:
        """The sealed golden demo template for ``modules`` and whether this call had to build it.

        The release command may build the missing base tenant template first. ``demo_effect`` runs beside the provision
        effect and never builds it (``build_base=False``): a missing base template is a ``template_base_missing`` stop.
        """
        name = self.name(modules)
        if self.base.exists(name):
            return name, False
        seed_file = Path(seed_script) if seed_script is not None else (ROOT / SEED_SCRIPT_PATH)
        if not seed_file.is_file():
            raise TemplateError('demo_seed_script_missing')
        seed_text = seed_file.read_text(encoding='utf-8')
        prefix = container_prefix or project
        if build_base:
            base_name, _ = self.base.ensure(
                modules, prefix + tenant_template.BUILD_CONTAINER_SUFFIX, Path(classification_dir),
            )
        else:
            base_name = self.base.name(modules)
            if not self.base.exists(base_name):
                raise TemplateError('template_base_missing')
        self.build(
            name, base_name, modules,
            project=project, classification_dir=Path(classification_dir), seed_text=seed_text,
            container_prefix=prefix,
        )
        return name, True

    def prune(self, keep_image_ids: list[str]) -> list[str]:
        """Drop every demo template, sealed or half built, whose image is not kept; returns dropped database names."""
        keep = {tenant_template.image_key(image_id) for image_id in keep_image_ids}
        names = self.base._query(
            "SELECT datname FROM pg_database WHERE datname LIKE 'liwan\\_demo\\_template\\_%' ORDER BY 1",
        ).split()
        dropped = []
        for name in names:
            match = DEMO_TEMPLATE_DATABASE.fullmatch(name)
            if not match or match.group(1) in keep:
                continue
            self.base._psql('postgres', tenant_template.drop_sql(name))
            dropped.append(name)
        self.base._filestore(prune_demo_filestores_script(sorted(keep)))
        return dropped


def parse_args(argv):
    parser = argparse.ArgumentParser(prog='demo_template.py')
    actions = parser.add_subparsers(dest='action', required=True)
    for action in ('build', 'prune'):
        command = actions.add_parser(action)
        command.add_argument('--project', required=True)
        command.add_argument('--compose-file', required=True)
        command.add_argument('--env-file', required=True)
        if action == 'build':
            command.add_argument('--classification-dir', required=True)
            command.add_argument('--modules', required=True)
            command.add_argument('--seed-script')
        else:
            command.add_argument('--keep-tag', action='append', default=[])
    return parser.parse_args(argv)


def main(argv=None, run=tenant_template.run_command) -> int:
    args = parse_args(argv)
    compose = ['docker', 'compose', '--project-name', args.project, '--env-file', args.env_file, '--file', args.compose_file]
    templates = DemoTemplates(compose, run)
    try:
        if args.action == 'build':
            with build_lock(Path(args.classification_dir)):
                name, built = templates.ensure(
                    args.modules.split(','),
                    project=args.project,
                    classification_dir=Path(args.classification_dir),
                    seed_script=Path(args.seed_script) if args.seed_script else None,
                )
            print(f'{name} built' if built else f'{name} exists')
        else:
            repository = templates.base.odoo_image().rsplit(':', 1)[0]
            kept = [templates.base.image_id(f'{repository}:{tag}') for tag in args.keep_tag]
            for name in templates.prune(kept):
                print(f'{name} dropped')
    except TemplateError as error:
        print(f'demo template: {error}' + (f' ({error.detail})' if error.detail else ''), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
