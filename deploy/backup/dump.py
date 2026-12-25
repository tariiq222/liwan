# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The external processes this package runs, and the two PostgreSQL command lines.

Three rules live here. Which database names may be copied at all: a name that resembles a
live or template database is refused before a process starts. The exact ``pg_dump`` argv:
a custom-format archive of a serializable, deferrable snapshot with no password flag,
because the secret travels through libpq's own environment and never an argument. And how
one table is read back out of that archive: ``pg_restore --data-only`` prints the table's
``COPY`` block without a database, so what a capture knows about the tenant's rows comes
from the dump's own snapshot and never from the live database after it.

:func:`run_checked` is the process seam every module shares; the tests replace it by
injecting a runner.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, TextIO

from deploy.backup.errors import BackupError, require

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence

FORBIDDEN_DB_EXACT = frozenset({
    'odoo19',
    'production',
    'prod',
    'postgres',
    'template0',
    'template1',
})
FORBIDDEN_DB_RE = re.compile(
    r'(?:^|_)(odoo19|production|prod|postgres|template0|template1)(?:_|$)',
    re.IGNORECASE,
)
DB_NAME_RE = re.compile(r'^[A-Za-z][A-Za-z0-9_]*$')
PG_USER_RE = re.compile(r'[A-Za-z0-9_]+')
# A command a database container runs: a bare name on its PATH or an absolute path inside it.
CONTAINER_COMMAND_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]*$')
PG_DUMP_COMMAND = 'pg_dump'
PG_RESTORE_COMMAND = 'pg_restore'
PSQL_COMMAND = 'psql'
# The one database an administrator's statement runs in. No session rule of deploy/OPERATIONS.md ("Database roles") lets a
# superuser read a relation of a tenant database: its owner decides what a name there means.
MAINTENANCE_DATABASE = 'postgres'
TABLE_NAME_RE = re.compile(r'^[a-z][a-z0-9_]*$')
# The script `pg_restore --data-only` prints for one table: a header naming the columns,
# one tab-separated line per row, and the terminator. A NULL is this marker, not a value.
COPY_HEADER = 'COPY public.{table} ('
COPY_HEADER_END = ') FROM stdin;'
COPY_TERMINATOR = '\\.'
COPY_NULL = '\\N'
# A line is read in pieces of this size, and of each field only so much is kept: a file stored in the database is one field of
# up to a gigabyte, and every value a capture reads is shorter than this.
COPY_READ_CHARACTERS = 1024 * 1024
COPY_FIELD_CHARACTERS = 4096


def valid_database_oid(value: object) -> bool:
    """PostgreSQL OIDs are nonzero unsigned 32-bit identifiers."""
    return type(value) is int and 0 < value <= 0xffffffff


def validate_db_name(name: str) -> str:
    """A database name that may be copied: not a live-looking one and a safe identifier."""
    if not name or name != name.strip():
        raise BackupError('database name is required')
    if name.lower() in FORBIDDEN_DB_EXACT or FORBIDDEN_DB_RE.search(name):
        raise BackupError('refusing odoo19/production/postgres database names')
    if not DB_NAME_RE.fullmatch(name):
        raise BackupError('database name must match [A-Za-z][A-Za-z0-9_]*')
    return name


def validate_existing_file(path_str: str | Path, *, what: str) -> Path:
    """An absolute path to an existing file, or a refusal."""
    require(bool(str(path_str)), f'{what} is required')
    path = Path(path_str)
    require(path.is_absolute(), f'{what} must be an absolute path')
    resolved = path.resolve()
    require(resolved.is_file(), f'{what} is not an existing file')
    return resolved


def validate_container_command(name: str | None, *, default: str = PG_DUMP_COMMAND) -> str:
    """The command a database container runs: its own ``default``, or an absolute path inside it."""
    command = default if name is None else name
    require(isinstance(command, str) and bool(command), f'{default} is required')
    if command.startswith('/'):
        require('..' not in command.split('/'), f'{default} container path must not traverse')
        return command
    require(bool(CONTAINER_COMMAND_RE.fullmatch(command)), f'{default} container command must be a bare name')
    return command


def pg_restore_beside(pg_dump: str | Path) -> Path:
    """The ``pg_restore`` of the configured ``pg_dump``: the same directory, so the same version."""
    return validate_existing_file(Path(pg_dump).parent / PG_RESTORE_COMMAND, what=PG_RESTORE_COMMAND)


def psql_beside(pg_dump: str | Path) -> Path:
    """The ``psql`` of the configured ``pg_dump``, from the same directory."""
    return validate_existing_file(Path(pg_dump).parent / PSQL_COMMAND, what=PSQL_COMMAND)


def _connection_flags(pg_host: str | None, pg_port: str | None, pg_user: str | None) -> list[str]:
    flags: list[str] = []
    if pg_host:
        flags.extend(['-h', pg_host])
    if pg_port:
        require(pg_port.isdigit(), 'pg port must be numeric')
        flags.extend(['-p', pg_port])
    if pg_user:
        require(bool(PG_USER_RE.fullmatch(pg_user)), 'pg user contains unsupported characters')
        flags.extend(['-U', pg_user])
    return flags


def build_psql_argv(
    *,
    psql: str | None = None,
    sql: str,
    pg_host: str | None = None,
    pg_port: str | None = None,
    pg_user: str | None = None,
) -> list[str]:
    """The command line that reads one figure before a capture, in :data:`MAINTENANCE_DATABASE` and nowhere else.

    Without ``psql``, the command is a container's own.
    """
    command = PSQL_COMMAND if psql is None else str(validate_existing_file(psql, what=PSQL_COMMAND))
    return [command, '-X', '-At', '--no-password', '-v', 'ON_ERROR_STOP=1', '-d', MAINTENANCE_DATABASE,
            *_connection_flags(pg_host, pg_port, pg_user), '-c', sql]


def build_pg_dump_argv(
    *,
    pg_dump: str | None = None,
    db_name: str,
    output_file: str | None = None,
    pg_host: str | None = None,
    pg_port: str | None = None,
    pg_user: str | None = None,
    container: bool = False,
) -> list[str]:
    """The only ``pg_dump`` command line in this repository.

    ``container=True`` builds the same archive command for a process inside the database
    container: the command is a bare name on that container's ``PATH`` (or an absolute path
    inside it, and it may be omitted), so it need not exist on the machine building the argv.
    It streams the archive to stdout without ``-f`` and refuses any ``output_file``. The host
    form requires an existing local binary and an absolute output file.
    """
    if container:
        dump_command = validate_container_command(pg_dump)
        require(output_file is None, 'container pg_dump streams to stdout; omit output_file')
        out = None
    else:
        require(pg_dump is not None, 'pg_dump is required')
        dump_command = str(validate_existing_file(pg_dump, what='pg_dump'))
        require(bool(output_file), 'pg_dump output file is required')
        out_path = Path(output_file)
        require(out_path.is_absolute(), 'pg_dump output path must be absolute')
        out = str(out_path)
    db = validate_db_name(db_name)
    argv = [dump_command, '-Fc', '--serializable-deferrable', '--no-password', '-d', db]
    if out is not None:
        argv.extend(['-f', out])
    argv.extend(_connection_flags(pg_host, pg_port, pg_user))
    if any(token in {'--password', '-W'} for token in argv):
        raise BackupError('pg_dump argv must not include a password flag')
    return argv


def build_pg_restore_table_argv(
    *,
    pg_restore: str | None = None,
    table: str,
    dump_file: str | None = None,
    output_file: str | None = None,
    container: bool = False,
) -> list[str]:
    """The only command line that reads one table's rows out of a dump, without a database.

    The host form reads ``dump_file`` and writes the script to ``output_file``, both
    absolute. ``container=True`` builds the same command for a process inside the database
    container: it reads the archive from stdin and prints the script to stdout, and refuses
    either file.
    """
    require(isinstance(table, str) and bool(TABLE_NAME_RE.fullmatch(table)),
            'table name must match [a-z][a-z0-9_]*')
    argv = ['--data-only', '--schema=public', f'--table={table}']
    if container:
        require(dump_file is None and output_file is None,
                'container pg_restore reads stdin and prints to stdout; omit both files')
        return [validate_container_command(pg_restore, default=PG_RESTORE_COMMAND), *argv, '-f', '-']
    require(pg_restore is not None, 'pg_restore is required')
    command = str(validate_existing_file(pg_restore, what=PG_RESTORE_COMMAND))
    for path, what in ((dump_file, 'pg_restore dump file'), (output_file, 'pg_restore output file')):
        require(bool(path) and Path(path).is_absolute(), f'{what} must be an absolute path')
    return [command, *argv, '-f', str(output_file), str(dump_file)]


def copy_rows(
    script: Path, table: str, columns: Sequence[str], *, allow_absent: bool = False, shortened: bool = False,
) -> Iterator[tuple[str | None, ...]]:
    """The named columns of every row in the ``COPY`` block of one table's data script.

    A value is the raw ``COPY`` text, never unescaped: a caller accepts only values of a
    fixed shape, and an escape sequence is not one of them. A script without the table's
    block, without one of the columns, or cut short before the terminator is a refusal,
    because a short read would pass as a table with fewer rows. An optional table may
    be absent only if pg_restore completed and printed just the usual metadata. A value longer
    than a capture reads is a refusal too, unless the caller takes it ``shortened`` to its beginning.
    """
    header = COPY_HEADER.format(table=table)
    names: list[str] | None = None
    positions: list[int] = []
    metadata_only = True
    complete = False
    with script.open(encoding='utf-8', errors='surrogateescape', newline='\n') as handle:
        for line in _short_lines(handle):
            if names is None:
                if line.startswith(header) and line.endswith(COPY_HEADER_END):
                    names = [name.strip('"') for name in line[len(header):-len(COPY_HEADER_END)].split(', ')]
                    require(all(column in names for column in columns),
                            f'the dump holds no {table} table with the columns a capture reads')
                    positions = [names.index(column) for column in columns]
                elif allow_absent:
                    metadata_only &= not line or line.startswith(('--', 'SET ', 'SELECT ', '\\'))
                    complete |= line == '-- PostgreSQL database dump complete'
                continue
            if line == COPY_TERMINATOR:
                return
            fields = line.split('\t')
            require(len(fields) == len(names), f'the dump holds a malformed {table} row')
            values = tuple(fields[position] for position in positions)
            require(shortened or all(len(value) <= COPY_FIELD_CHARACTERS for value in values),
                    f'the dump holds an oversized {table} field required for capture')
            yield tuple(None if value == COPY_NULL else value for value in values)
    if allow_absent and names is None and metadata_only and complete:
        return
    raise BackupError(f'the dump holds no complete {table} data: the listing was cut short or the table is absent')


def _short_lines(handle: TextIO) -> Iterator[str]:
    """Bound memory for large fields, retaining one excess character to detect oversize."""
    line = ''
    while piece := handle.readline(COPY_READ_CHARACTERS):
        line = '\t'.join(field[:COPY_FIELD_CHARACTERS + 1] for field in (line + piece.removesuffix('\n')).split('\t'))
        if piece.endswith('\n'):
            yield line
            line = ''
    if line:
        yield line


def run_checked(runner: Callable[..., object], argv: list[str], what: str) -> object:
    """Run one command and refuse a non-zero exit; nothing is trusted before it returns."""
    completed = runner(argv, shell=False, check=False, capture_output=True, text=True)
    returncode = getattr(completed, 'returncode', None)
    if returncode != 0:
        raise BackupError(f'{what} failed with exit code {returncode}')
    return completed
