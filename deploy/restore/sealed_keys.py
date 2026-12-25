# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The Odoo keys that the stored secrets of a backup, or of the copy made from it, are sealed under.

Odoo seals a secret as ``key_id.token`` (``odoo-addons/liwan_core/models/secret_box.py``) under the key ring of the deployment
(``LIWAN_SECRET_KEYS``). A backup from before a rotation may name a key that has left the ring since. Its upgrade would run every migration
and then fail its smoke check, so ``prepare`` asks before a database exists and ``upgrade`` before its first change.

No Odoo is started for it: a sealed value is one of a text column whose name ends in ``_enc``, in whichever table, so the columns a later
migration empties or moves are read too. Only key ids are kept or shown, never a value.
"""
from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

from deploy.backup.artifact import DATABASE_MEMBER
from deploy.backup.dump import copy_rows
from deploy.backup.snapshot import MODULE_TABLE
from deploy.backup.tenant_restore import dump_table
from deploy.release.tenant_postgres import ODOO_RUNTIME_ROLE
from deploy.restore.stack import CodedRefusalError, RestoreStageError

if TYPE_CHECKING:
    from collections.abc import Collection
    from pathlib import Path

    from deploy.restore.stack import Stack

# The word of the refusal.
SEALED_KEY_MISSING = 'sealed_key_missing'
SEALED_SUFFIX = '_enc'
KEY_ID_RE = re.compile(r'[a-z0-9_-]{1,32}')
# How every Fernet token begins: its version and the zeros of a 64-bit time.
TOKEN_START = 'gAAAAA'
SEALED_RE = re.compile(rf'(?:({KEY_ID_RE.pattern})\.)?{TOKEN_START}')
# The key of a token from before the tokens named theirs, as the migration that labels them says (``label_legacy_secrets``).
UNLABELLED_KEY_ID = 'k1'

DUMP_COLUMNS_STAGE, DUMP_KEYS_STAGE, COPY_STAGE = 'inspect-columns', 'inspect-keys', 'copy-keys'
# Says on its own last line that the listing is whole: one without sealed columns looks like one that was cut short.
LISTED = 'LIWAN_COLUMNS_LISTED'
COLUMNS_SCRIPT = f'set -eu\npg_restore --schema-only --section=pre-data --schema=public -f -\necho {LISTED}'
DUMPED_TABLE_RE = re.compile(r'^CREATE TABLE public\.(\w+) \(\n(.*?)^\)', re.MULTILINE | re.DOTALL)
DUMPED_COLUMN_RE = re.compile(rf'^    (\w+{SEALED_SUFFIX}) (?:text|character varying)\b', re.MULTILINE)
# Every sealed column is asked in one statement, through text; a database without one answers an empty list.
COPY_SQL = f"""SELECT coalesce(json_agg(DISTINCT found.key_id::text), '[]') FROM pg_class c
JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
AND a.atttypid IN ('text'::regtype, 'varchar'::regtype) AND right(a.attname, {len(SEALED_SUFFIX)}) = '{SEALED_SUFFIX}'
CROSS JOIN LATERAL unnest(xpath('/table/row/key_id/text()', query_to_xml(format(
'SELECT DISTINCT coalesce(substring(%1$I from ''^({KEY_ID_RE.pattern})[.]{TOKEN_START}''), ''{UNLABELLED_KEY_ID}'') AS key_id FROM public.%2$I
WHERE %1$I ~ ''^({KEY_ID_RE.pattern}[.])?{TOKEN_START}''', a.attname, c.relname), true, false, ''))) AS found(key_id)
WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r'"""


def require_keys(stored: Collection[str], ring: Collection[str], subject: str) -> None:
    """Refuse ``subject`` when a secret of it is sealed under a key the ``ring`` of the stack does not have."""
    missing = sorted(set(stored) - set(ring))
    if missing:
        raise CodedRefusalError(SEALED_KEY_MISSING, f'stored secrets of the {subject} are sealed under key(s) that left the Odoo key ring: {", ".join(missing)}')


def artifact_key_ids(stack: Stack, artifact_dir: Path, work: Path) -> set[str]:
    """The keys of the artifact's secrets, read from its dump without a database; its rows are read in the private directory ``work``."""
    with (artifact_dir / DATABASE_MEMBER).open('rb') as dump:
        listing = stack.db_script(DUMP_COLUMNS_STAGE, COLUMNS_SCRIPT, MODULE_TABLE, stdin=dump)
    tables = {table: DUMPED_COLUMN_RE.findall(columns) for table, columns in DUMPED_TABLE_RE.findall(listing)}
    if listing.splitlines()[-1:] != [LISTED] or MODULE_TABLE not in tables:
        raise RestoreStageError(DUMP_COLUMNS_STAGE, 'unreadable_answer')
    found = set()
    for table, columns in tables.items():
        if columns:
            with dump_table(stack, artifact_dir, work, table, stage=DUMP_KEYS_STAGE) as script:
                for row in copy_rows(script, table, columns, shortened=True):
                    found.update(sealed[1] or UNLABELLED_KEY_ID for sealed in map(SEALED_RE.match, filter(None, row)) if sealed)
    return found


def copy_key_ids(stack: Stack, database: str) -> set[str]:
    """The keys of the secrets of the copy ``database``."""
    try:
        found = json.loads(stack.psql(COPY_STAGE, ODOO_RUNTIME_ROLE, database, COPY_SQL))
        readable = isinstance(found, list) and all(isinstance(key_id, str) and KEY_ID_RE.fullmatch(key_id) for key_id in found)
    except ValueError:
        readable = False
    if not readable:
        raise RestoreStageError(COPY_STAGE, 'unreadable_answer')
    return set(found)
