# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What a restored copy holds beside its live database: the rows of every table on both sides, and what came since the capture.

Numbers and table names only, read in transactions that can write nothing. The report informs the operator and decides nothing: a
live database that cannot be read is often why a workspace is restored, so a side that gives no answer is named and no
failure of the run. The capture time and the data-loss window are facts of the record the report is a part of.
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING

from deploy.release.tenant_postgres import ODOO_RUNTIME_ROLE
from deploy.restore.stack import RestoreStageError

if TYPE_CHECKING:
    from datetime import datetime

    from deploy.restore.stack import Stack
    from deploy.restore.workspace_copy import CopyNames

LIVE, COPY = 'live', 'copy'
# Odoo stores its times in UTC, without a zone.
ODOO_TIMESTAMP_FORMAT = '%Y-%m-%d %H:%M:%S.%f'
# One statement, so every count of one side is of one moment. A relation table has no `create_date`: its rows have no age.
ROWS_SQL = """SET TRANSACTION READ ONLY;
SELECT coalesce(json_object_agg(name, json_build_array((xpath('/row/total/text()', counted))[1]::text::bigint,
                                                       (xpath('/row/created/text()', counted))[1]::text::bigint)), '{{}}')
FROM (SELECT c.relname AS name, query_to_xml(format(
        CASE WHEN EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid AND a.attname = 'create_date' AND NOT a.attisdropped)
             THEN 'SELECT count(*) AS total, count(*) FILTER (WHERE create_date > ''{since}'') AS created FROM public.%I'
             ELSE 'SELECT count(*) AS total FROM public.%I' END, c.relname), false, true, '') AS counted
      FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r') tables"""


def row_report(stack: Stack, names: CopyNames, captured_at: datetime) -> dict[str, object]:
    """The rows of each table that has any, live and in the copy, and how many of the live ones were created after ``captured_at``.

    A null is a table that side does not have, or a relation table's rows, which carry no time. ``unavailable`` names a side that
    could not be read, with the reason; every number of that side is null then.
    """
    sides: dict[str, dict[str, list[int | None]]] = {}
    unavailable = {}
    for side, database in ((LIVE, names.live), (COPY, names.database)):
        try:
            sides[side] = _rows(stack, f'report-{side}', database, captured_at)
        except RestoreStageError as error:
            sides[side], unavailable[side] = {}, error.reason
    tables = {}
    for table in sorted({*sides[LIVE], *sides[COPY]}):
        live, created = sides[LIVE].get(table, (None, None))
        copied, _created = sides[COPY].get(table, (None, None))
        if live or copied:
            tables[table] = {LIVE: live, COPY: copied, 'created_since_capture': created}
    return {'tables': tables, 'unavailable': unavailable}


def _rows(stack: Stack, stage: str, database: str, captured_at: datetime) -> dict[str, list[int | None]]:
    answer = stack.psql(stage, ODOO_RUNTIME_ROLE, database, ROWS_SQL.format(since=captured_at.strftime(ODOO_TIMESTAMP_FORMAT)))
    try:
        return json.loads(answer.splitlines()[-1])  # the line before it is what psql says about SET
    except (ValueError, IndexError):
        raise RestoreStageError(stage, 'unreadable_answer') from None
