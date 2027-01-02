"""Read-only control migration inventory for restarting a previous staging build after restore."""
from pathlib import Path
import re

MIGRATION_FILE = re.compile(r'schema_([0-9]{3})\.sql')
# The control migration loader has never had migrations 40 or 41 (apps/control-plane/src/db.ts).
SKIPPED_VERSIONS = frozenset((40, 41))
INVENTORY_SQL = """-- CONTROL_RESTART_SCHEMA
BEGIN READ ONLY;
SET LOCAL statement_timeout = '10s';
SET LOCAL lock_timeout = '5s';
SELECT version FROM public.schema_migrations ORDER BY version LIMIT 1000;
ROLLBACK;
"""


def checkout_versions(checkout: Path) -> set[int]:
    versions = set()
    for path in (checkout / 'apps/control-plane/src/migrations').iterdir():
        if path.name.startswith('.'):
            continue
        match = MIGRATION_FILE.fullmatch(path.name)
        if not match or not path.is_file() or path.is_symlink():
            raise ValueError('invalid migration inventory')
        versions.add(int(match[1]))
    if not versions or 0 in versions or set(range(1, max(versions) + 1)) - versions - SKIPPED_VERSIONS:
        raise ValueError('incomplete migration inventory')
    return versions


def recorded_versions(output: str) -> set[int]:
    rows = output.splitlines()
    if not rows or len(rows) > 999 or any(not re.fullmatch(r'[1-9][0-9]{0,2}', row) for row in rows):
        raise ValueError('invalid database inventory')
    versions = {int(row) for row in rows}
    if len(versions) != len(rows):
        raise ValueError('duplicate database migration')
    return versions
