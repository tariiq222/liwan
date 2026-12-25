# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What a backup, or the copy made from it, needs to be at the release this host serves: the one place that decides it.

:func:`decide` is given the facts of both sides and starts nothing. ``prepare`` asks it about the artifact before a database exists,
``upgrade`` about the copy, before its first change and again as its last proof. What it does not know by name it refuses, with a
code of its own, and never counts as older, newer or missing.

A copy is upgraded once by the release that serves, also when every version is the same: data files (access rules, views, crons)
change without a version, and a backup does not say which release it came from. So only a copy whose state file says that this
release upgraded it is accepted as it is.

The facts of a backup come from its own dump and those of the copy from SQL: no Odoo and no AI service is started on either. Those of
the release are read in ``release_state.py``.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from deploy.backup.artifact import DATABASE_MEMBER
from deploy.backup.dump import COPY_HEADER_END, COPY_NULL, COPY_TERMINATOR, copy_rows
from deploy.backup.errors import require
from deploy.backup.snapshot import MODULE_TABLE, MODULE_TRANSITION_STATES
from deploy.backup.tenant_restore import dump_table
from deploy.release.tenant_postgres import ODOO_RUNTIME_ROLE
from deploy.restore.stack import AI_ROLE, CodedRefusalError, RestoreStageError

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping, Sequence
    from pathlib import Path

    from deploy.restore.stack import Stack

# What is decided on, as the refusal codes begin.
ARTIFACT, COPY = 'artifact', 'copy'
ACCEPT, UPGRADE = 'accept', 'upgrade'
# What becomes of the AI state of the copy. A host without the AI service leaves whatever the copy holds as it is.
AI_NONE, AI_CREATE, AI_UPGRADE, AI_NOT_SERVED = 'none', 'create', 'upgrade', 'not_served'
AI_STEPS = (AI_CREATE, AI_UPGRADE)
# The refusals. The first group follows the word for what is decided on: `copy_newer`, `artifact_newer`.
NEWER, UNSETTLED, STATE_UNKNOWN, MODULE_UNKNOWN = 'newer', 'unsettled', 'state_unknown', 'module_unknown'
REMOVED_NOT_FORGETTABLE, VERSION_UNREADABLE = 'removed_not_forgettable', 'version_unreadable'
NOT_A_WORKSPACE, NO_TENANT_PROFILE = 'not_a_workspace', 'no_tenant_profile'
RELEASE_INCONSISTENT = 'release_modules_inconsistent'
AI_STATE_PARTIAL, AI_STATE_NEWER, AI_STATE_UNSUPPORTED = 'ai_state_partial', 'ai_state_newer', 'ai_state_unsupported'

INSTALLED = 'installed'
ABSENT_STATES = ('uninstalled', 'uninstallable')
# Without these two no database is a workspace; the first one also says which series of Odoo the release is.
BASE, PLATFORM = 'base', 'liwan_platform'
WORKSPACE_MODULES = (BASE, PLATFORM)
# The addon whose end migrations forget the addons a release removed.
FORGETTING_MODULE = 'liwan_api'
VERSION_RE = re.compile(r'\d+(?:\.\d+){1,4}', re.ASCII)
# How many modules a refusal names; all of them can be hundreds.
NAMED_MODULES = 5


@dataclass(frozen=True)
class AiVersions:
    """The versions of an AI state (``ai_tenant_schema``); ``schema`` is None for one from before the schema had a version."""

    state: str
    checkpoint: int
    schema: int | None


# The AI states that have no versions: none of its tables is there, or not all of what a finished one has.
AI_ABSENT, AI_PARTIAL = 'absent', 'partial'
# The tables of version 1 of the AI schema, which every later version has too; the marker of the versions is written last.
AI_MARKER_TABLE, AI_CHECKPOINT_TABLE = 'ai_tenant_schema', 'checkpoint_migrations'
AI_TABLES = ('ai_runs', 'checkpoints', 'checkpoint_blobs', 'checkpoint_writes', AI_CHECKPOINT_TABLE, 'ai_tenant_config', 'ai_memory', 'ai_outbox',
             'ai_leavers', 'ai_knowledge_queue', 'ai_knowledge_chunk', AI_MARKER_TABLE)
FIRST_AI_SCHEMA = 1


@dataclass(frozen=True)
class AiState:
    """An AI state: its versions, or ``absent`` or ``partial``. ``catalog`` stands for every relation of a schema in a database."""

    found: AiVersions | str
    catalog: str = ''


@dataclass(frozen=True)
class CopyFacts:
    """An artifact or a copy: state and version of every module it knows, the release ``(commit, odoo commit)`` that upgraded it,
    its AI state (None where the host serves none, so nobody looked), and whether it has its tenant profile.
    """

    modules: Mapping[str, tuple[str | None, str | None]]
    loaded_by: tuple[str, str] | None
    ai: AiState | None
    profile: bool

    @property
    def installed(self) -> dict[str, str | None]:
        return {name: version for name, (state, version) in self.modules.items() if state == INSTALLED}

    @property
    def in_use(self) -> set[str]:
        """Every module the code of the release has to know: all but those that are not installed."""
        return {name for name, (state, _version) in self.modules.items() if state not in ABSENT_STATES}


@dataclass(frozen=True)
class ReleaseFacts:
    """The served release. ``shipped`` holds ``(version, installable)`` of a module, None for one without a manifest, for every module
    that was asked about; ``required`` the modules every workspace has; ``removed`` the version of ``liwan_api`` whose migration
    forgets a removed addon, None when that list cannot be read; ``ai`` is None on a host without the AI service.
    """

    commit: str
    odoo_commit: str
    shipped: Mapping[str, tuple[str, bool] | None]
    required: Collection[str]
    removed: Mapping[str, str] | None
    ai: AiVersions | None

    def ships(self, name: str) -> bool:
        """Whether this release can run the module: Odoo skips one whose manifest says it is not installable."""
        manifest = self.shipped.get(name)
        return manifest is not None and manifest[1]


@dataclass(frozen=True)
class Decision:
    """What the upgrade has to do: raise ``older``, install ``missing``, see ``forgotten`` go, load the data files again (``reload``)
    and bring the AI state forward; or, for ``accept``, nothing.
    """

    action: str
    older: list[str]
    missing: list[str]
    forgotten: list[str]
    reload: bool
    ai: str

    def __post_init__(self) -> None:
        names = (self.older, self.missing, self.forgotten)
        require(self.action in (ACCEPT, UPGRADE) and self.ai in (AI_NONE, AI_NOT_SERVED, *AI_STEPS) and type(self.reload) is bool
                and all(isinstance(listed, list) and all(isinstance(name, str) for name in listed) for listed in names),
                'the plan of the upgrade is malformed')

    @property
    def crosses_versions(self) -> bool:
        """Whether migrations run, so that the chain from the release of the backup to this one matters."""
        return bool(self.older or self.missing or self.forgotten or self.ai == AI_UPGRADE)


def decide(copy: CopyFacts, release: ReleaseFacts, subject: str) -> Decision:
    """What ``subject`` (``artifact`` or ``copy``) needs to be at ``release``, or a :class:`CodedRefusalError`."""
    series = _consistent_series(copy, release)
    _require_settled(copy, subject)
    installed = copy.installed
    absent = [name for name in WORKSPACE_MODULES if name not in installed]
    if absent:
        raise CodedRefusalError(f'{subject}_{NOT_A_WORKSPACE}', f'the {subject} is no LiwanOS workspace: {", ".join(absent)} not installed')
    if not copy.profile:
        raise CodedRefusalError(f'{subject}_{NO_TENANT_PROFILE}', f'the {subject} has no tenant profile, and an upgrade cannot make one')

    versions = {name: _stored(version, series) for name, version in installed.items()}
    shipped = {name: _released(release.shipped[name][0], series) for name in installed if release.ships(name)}
    gone = [name for name in installed if name not in shipped]
    forgetting = versions.get(FORGETTING_MODULE)
    forgotten = [name for name in gone if name in release.removed and forgetting is not None and forgetting < _released(release.removed[name], series)]
    refused = {
        VERSION_UNREADABLE: [name for name, version in versions.items() if version is None],
        MODULE_UNKNOWN: [name for name in gone if name not in release.removed],
        REMOVED_NOT_FORGETTABLE: [name for name in gone if name in release.removed and name not in forgotten],
        NEWER: [name for name, version in shipped.items() if versions[name] is not None and versions[name] > version],
    }
    for reason, names in refused.items():
        if names:
            raise CodedRefusalError(f'{subject}_{reason}', f'{REFUSALS[reason].format(count=len(names), subject=subject)}: {_named(names, installed, release)}')

    older = [name for name, version in shipped.items() if versions[name] < version]
    missing = set(release.required) - set(installed)
    reload = copy.loaded_by != (release.commit, release.odoo_commit)
    ai = _ai_step(copy.ai, release.ai, subject)
    action = UPGRADE if older or missing or forgotten or reload or ai in AI_STEPS else ACCEPT
    return Decision(action, sorted(older), sorted(missing), sorted(forgotten), reload, ai)


REFUSALS = {
    VERSION_UNREADABLE: '{count} installed module(s) of the {subject} have a version that cannot be read',
    MODULE_UNKNOWN: '{count} installed module(s) of the {subject} are unknown to the code this host runs',
    REMOVED_NOT_FORGETTABLE: '{count} module(s) of the {subject} were removed from the product, and no migration that forgets them will run again',
    NEWER: '{count} module(s) of the {subject} are newer than the code this host runs',
}


def _named(names: Iterable[str], installed: Mapping[str, str | None], release: ReleaseFacts) -> str:
    def running(name: str) -> str:
        return release.shipped[name][0] if release.ships(name) else 'none'

    return ', '.join(f'{name} {installed[name] or "none"} (running {running(name)})' for name in sorted(names)[:NAMED_MODULES])


def _full(version: str | None, series: tuple[int, ...]) -> str | None:
    """The full form of a version, as Odoo's manifest reader writes it (``adapt_version``), or None for no version of this series."""
    if not isinstance(version, str) or not VERSION_RE.fullmatch(version):
        return None
    serie = '.'.join(map(str, series))
    if version.count('.') <= 2 and not version.startswith(serie):
        version = f'{serie}.{version}'
    return version if tuple(int(part) for part in version.split('.')[:2]) == series else None


def _order(version: str) -> tuple[str, ...]:
    """What Odoo's ``parse_version`` compares of a version of digits and dots: parts padded to sort as numbers, no trailing zeros."""
    parts = [part.zfill(8) for part in version.split('.')]
    while parts and parts[-1] == '00000000':
        parts.pop()
    return tuple(parts)


def _stored(version: str | None, series: tuple[int, ...]) -> tuple[str, ...] | None:
    """A version a database holds, compared as Odoo compares it: as it is written there."""
    return None if _full(version, series) is None else _order(version)


def _released(version: str | None, series: tuple[int, ...]) -> tuple[str, ...] | None:
    """A version the release names, compared in its full form."""
    full = _full(version, series)
    return None if full is None else _order(full)


def _consistent_series(copy: CopyFacts, release: ReleaseFacts) -> tuple[int, ...]:
    """The Odoo series of the release, once what it ships, requires and removed do not contradict each other."""
    def refuse(message: str) -> None:
        raise CodedRefusalError(RELEASE_INCONSISTENT, f'the served release contradicts itself: {message}')

    if release.removed is None:
        refuse('its list of removed addons cannot be read')
    unread = {*WORKSPACE_MODULES, *copy.in_use, *release.required, *release.removed} - set(release.shipped)
    unusable = [name for name in {*WORKSPACE_MODULES, *release.required} if not release.ships(name)]
    for what, names in (('nobody asked whether it ships', unread), ('it requires and does not ship', unusable),
                        ('it removed and still ships', [name for name in release.removed if release.ships(name)])):
        if names:
            refuse(f'{what} {", ".join(sorted(names)[:NAMED_MODULES])}')
    base = release.shipped[BASE][0]
    if not isinstance(base, str) or not VERSION_RE.fullmatch(base):
        refuse(f'{BASE} has no version')
    series = tuple(int(part) for part in base.split('.')[:2])
    unreadable = [name for name in release.shipped if release.ships(name) and _released(release.shipped[name][0], series) is None]
    if unreadable:
        refuse(f'no version can be read of {", ".join(sorted(unreadable)[:NAMED_MODULES])}')
    if release.removed:
        reached = _released(release.shipped[FORGETTING_MODULE][0], series) if release.ships(FORGETTING_MODULE) else None
        forgets = {name: _released(version, series) for name, version in release.removed.items()}
        never = [name for name, version in forgets.items() if reached is None or version is None or version > reached]
        if never:
            refuse(f'no migration of its {FORGETTING_MODULE} forgets {", ".join(sorted(never)[:NAMED_MODULES])}')
    return series


def _require_settled(copy: CopyFacts, subject: str) -> None:
    """Refuse a module Odoo has begun to change, which a run that ended half way leaves, and a state nobody knows."""
    known = (INSTALLED, *ABSENT_STATES, *MODULE_TRANSITION_STATES)
    unknown = sorted(name for name, (state, _version) in copy.modules.items() if state not in known)
    if unknown:
        raise CodedRefusalError(f'{subject}_{STATE_UNKNOWN}', f'{len(unknown)} module(s) of the {subject} are in a state nobody knows: {", ".join(unknown[:NAMED_MODULES])}')
    unsettled = sorted(name for name, (state, _version) in copy.modules.items() if state in MODULE_TRANSITION_STATES)
    if unsettled:
        raise CodedRefusalError(f'{subject}_{UNSETTLED}', f'{len(unsettled)} module(s) of the {subject} are half changed: {", ".join(unsettled[:NAMED_MODULES])}')


def _ai_step(state: AiState | None, running: AiVersions | None, subject: str) -> str:
    """What the AI service's own ``--initialize-tenant`` has to do; it raises the schema version alone, no other version."""
    if running is None:
        return AI_NOT_SERVED
    found = state and state.found
    if found == AI_ABSENT:
        return AI_CREATE
    if found == AI_PARTIAL:
        raise CodedRefusalError(AI_STATE_PARTIAL, f'the AI state of the {subject} is incomplete')
    if isinstance(found, AiVersions):
        said = f'the AI state of the {subject} is at {found} and this host runs {running}'
        schema = FIRST_AI_SCHEMA if found.schema is None else found.schema
        both_numbers = found.state.isdecimal() and running.state.isdecimal()
        if schema > running.schema or found.checkpoint > running.checkpoint or (both_numbers and int(found.state) > int(running.state)):
            raise CodedRefusalError(AI_STATE_NEWER, said)
        if found.state != running.state or found.checkpoint < running.checkpoint or schema < FIRST_AI_SCHEMA:
            raise CodedRefusalError(AI_STATE_UNSUPPORTED, f'{said}: nothing brings it forward')
        return AI_NONE if found.schema == running.schema else AI_UPGRADE
    raise CodedRefusalError(f'{subject}_{STATE_UNKNOWN}', f'the AI state of the {subject} was not read')


# ---------------------------------------------------------------------------------------------------------------------
# The facts of an artifact, read from its dump without a database.
# ---------------------------------------------------------------------------------------------------------------------

VERSION_COLUMNS = ('name', 'state', 'latest_version')
DUMP_MODULES_STAGE = 'inspect-modules'
PROFILE_TABLE = 'liwan_tenant_profile'
AI_DUMP_LISTING = 'inspect-ai'
AI_DUMP_VERSIONS = 'inspect-ai-versions'
# Says on its own last line that the listing is whole: one without AI tables looks like one that was cut short.
LISTED = 'LIWAN_AI_LISTED'
AI_LISTING_SCRIPT = f'set -eu\npg_restore -l -n {AI_ROLE}\necho {LISTED}'
AI_DUMPED_TABLE_RE = re.compile(rf'^\d+; \d+ \d+ TABLE {AI_ROLE} (\w+) ', re.MULTILINE)
AI_VERSIONS_SCRIPT = f'exec pg_restore --data-only --schema={AI_ROLE} --table={AI_MARKER_TABLE} --table={AI_CHECKPOINT_TABLE} -f -'


def _module_rows(rows: Iterable[Sequence[object]], stage: str) -> dict[str, tuple[str, str | None]]:
    """The module table of an artifact or of a copy by name; a name or a state that is no string, or a name twice, is unreadable."""
    rows = list(rows)
    modules = {name: (state, version) for name, state, version in rows}
    if len(modules) != len(rows) or not all(
            isinstance(name, str) and isinstance(state, str) and isinstance(version, str | None) for name, (state, version) in modules.items()):
        raise RestoreStageError(stage, 'unreadable_answer')
    return modules


def artifact_facts(stack: Stack, artifact_dir: Path, work: Path, *, ai_served: bool) -> CopyFacts:
    """The facts of the artifact at ``artifact_dir``; its rows are read in the private directory ``work``."""
    with dump_table(stack, artifact_dir, work, MODULE_TABLE, stage=DUMP_MODULES_STAGE) as script:
        modules = _module_rows(copy_rows(script, MODULE_TABLE, VERSION_COLUMNS), DUMP_MODULES_STAGE)
    with dump_table(stack, artifact_dir, work, PROFILE_TABLE, stage='inspect-profile') as script:
        profile = any(True for _row in copy_rows(script, PROFILE_TABLE, ('id',), allow_absent=True))
    ai = _dumped_ai_state(stack, artifact_dir) if ai_served else None
    return CopyFacts(modules, None, ai, profile)


def _dumped_ai_state(stack: Stack, artifact_dir: Path) -> AiState:
    def answer(stage: str, script: str) -> str:
        with (artifact_dir / DATABASE_MEMBER).open('rb') as dump:
            return stack.db_script(stage, script, AI_ROLE, stdin=dump)

    listing = answer(AI_DUMP_LISTING, AI_LISTING_SCRIPT)
    if listing.splitlines()[-1:] != [LISTED]:
        raise RestoreStageError(AI_DUMP_LISTING, 'unreadable_answer')
    tables = set(AI_DUMPED_TABLE_RE.findall(listing)) & set(AI_TABLES)
    if tables != set(AI_TABLES):
        return AiState(AI_PARTIAL if tables else AI_ABSENT)
    text = answer(AI_DUMP_VERSIONS, AI_VERSIONS_SCRIPT)
    try:
        markers = [(row['state_version'], int(row['checkpoint_version']), int(row['schema_version']) if 'schema_version' in row else None)
                   for row in _dumped_rows(text, AI_MARKER_TABLE)]
        migrations = [int(row['v']) for row in _dumped_rows(text, AI_CHECKPOINT_TABLE)]
    except (ValueError, TypeError, KeyError):
        raise RestoreStageError(AI_DUMP_VERSIONS, 'unreadable_answer') from None
    return AiState(_ai_versions(AI_DUMP_VERSIONS, markers, max(migrations, default=None)))


def _dumped_rows(text: str, table: str) -> list[dict[str, str | None]]:
    """The rows of one small table of schema ``liwan_ai`` by column, as ``pg_restore`` prints them; a block without its end is refused."""
    header, lines = f'COPY {AI_ROLE}.{table} (', text.split('\n')
    (start,) = (number for number, line in enumerate(lines) if line.startswith(header) and line.endswith(COPY_HEADER_END))
    names = lines[start][len(header):-len(COPY_HEADER_END)].split(', ')
    rows = (line.split('\t') for line in lines[start + 1:lines.index(COPY_TERMINATOR, start)])
    return [dict(zip(names, (None if value == COPY_NULL else value for value in row), strict=True)) for row in rows]


# ---------------------------------------------------------------------------------------------------------------------
# The facts of the copy, read by SQL.
# ---------------------------------------------------------------------------------------------------------------------

COPY_STAGE, AI_CATALOG_STAGE, AI_VERSIONS_STAGE = 'copy-modules', 'copy-ai', 'copy-ai-versions'
# The profile is counted through text, so a database without its table answers 0 and not an error.
COPY_SQL = f"""SELECT json_build_object(
'modules', (SELECT coalesce(json_agg(json_build_array(name, state, latest_version) ORDER BY name), '[]') FROM ir_module_module),
'profiles', CASE WHEN to_regclass('public.{PROFILE_TABLE}') IS NULL THEN 0
ELSE (xpath('/row/total/text()', query_to_xml('SELECT count(*) AS total FROM public.{PROFILE_TABLE}', false, true, '')))[1]::text::bigint END)"""
# The digest holds the object id, the owner and the grants of every relation, so nothing is dropped, made or changed behind it.
AI_CATALOG_SQL = f"""SELECT json_build_object(
'tables', (SELECT coalesce(json_agg(c.relname), '[]') FROM pg_class c WHERE c.relnamespace = n.oid AND c.relkind = 'r'),
'labelled', EXISTS (SELECT FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid WHERE c.relnamespace = n.oid AND c.relname = '{AI_MARKER_TABLE}'
AND a.attname = 'schema_version' AND NOT a.attisdropped),
'catalog', (SELECT md5(coalesce(string_agg(concat_ws('|', c.oid, c.relname, c.relkind, c.relowner, c.relacl, a.attname,
format_type(a.atttypid, a.atttypmod), a.attnotnull), ',' ORDER BY c.oid, a.attnum), ''))
FROM pg_class c LEFT JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped WHERE c.relnamespace = n.oid))
FROM (SELECT (SELECT oid FROM pg_namespace WHERE nspname = '{AI_ROLE}') AS oid) n"""
AI_VERSIONS_SQL = f"""SELECT json_build_object(
'markers', (SELECT json_agg(json_build_array(state_version, checkpoint_version, {{schema_version}})) FROM {AI_ROLE}.{AI_MARKER_TABLE}),
'checkpoint', (SELECT max(v) FROM {AI_ROLE}.{AI_CHECKPOINT_TABLE}))"""


def copy_facts(stack: Stack, database: str, loaded_by: tuple[str, str] | None, *, ai_served: bool) -> CopyFacts:
    """The facts of the copy ``database``, which the release ``loaded_by`` upgraded."""
    try:
        answer = json.loads(stack.psql(COPY_STAGE, ODOO_RUNTIME_ROLE, database, COPY_SQL))
        modules, profiles = _module_rows(answer['modules'], COPY_STAGE), answer['profiles']
        readable = type(profiles) is int
    except (ValueError, TypeError, KeyError):
        readable = False
    if not readable:
        raise RestoreStageError(COPY_STAGE, 'unreadable_answer')
    return CopyFacts(modules, loaded_by, copy_ai_state(stack, database) if ai_served else None, profiles > 0)


def copy_ai_state(stack: Stack, database: str) -> AiState:
    """The AI state of the copy, asked as the role that owns it: no other one may read its tables."""
    try:
        answer = json.loads(stack.psql(AI_CATALOG_STAGE, AI_ROLE, database, AI_CATALOG_SQL))
        tables, labelled, catalog = set(answer['tables']) & set(AI_TABLES), answer['labelled'], answer['catalog']
        readable = type(labelled) is bool and isinstance(catalog, str)
    except (ValueError, TypeError, KeyError):
        readable = False
    if not readable:
        raise RestoreStageError(AI_CATALOG_STAGE, 'unreadable_answer')
    if tables != set(AI_TABLES):
        return AiState(AI_PARTIAL if tables else AI_ABSENT, catalog)
    sql = AI_VERSIONS_SQL.format(schema_version='schema_version' if labelled else 'NULL')
    try:
        answer = json.loads(stack.psql(AI_VERSIONS_STAGE, AI_ROLE, database, sql))
        markers, migration = [tuple(marker) for marker in answer['markers'] or []], answer['checkpoint']
    except (ValueError, TypeError, KeyError):
        raise RestoreStageError(AI_VERSIONS_STAGE, 'unreadable_answer') from None
    return AiState(_ai_versions(AI_VERSIONS_STAGE, markers, migration), catalog)


def _ai_versions(stage: str, markers: list[tuple[object, ...]], migration: int | None) -> AiVersions | str:
    """The versions of a state that has all its tables; one without its marker, or whose checkpoints are at another version, is partial."""
    if len(markers) != 1 or migration != markers[0][1]:
        return AI_PARTIAL
    state, checkpoint, schema = markers[0]
    if not isinstance(state, str) or type(checkpoint) is not int or (schema is not None and type(schema) is not int):
        raise RestoreStageError(stage, 'unreadable_answer')
    return AiVersions(state, checkpoint, schema)
