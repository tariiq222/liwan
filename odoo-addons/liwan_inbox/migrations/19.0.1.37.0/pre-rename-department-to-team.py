# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The inbox department becomes a team: every database name and stored value of it is renamed in place, before the models load."""
from odoo.exceptions import UserError
from odoo.tools import SQL
from odoo.tools.sql import column_exists, rename_column, table_exists

OLD_TABLE, NEW_TABLE = 'liwan_inbox_department', 'liwan_inbox_team'
OLD_MEMBERS, NEW_MEMBERS = 'liwan_inbox_department_user_rel', 'liwan_inbox_team_user_rel'
LINKED_TABLES = (
    NEW_MEMBERS, 'liwan_inbox_conversation', 'liwan_inbox_conversation_cycle', 'liwan_inbox_channel', 'liwan_inbox_rule',
    'liwan_inbox_hours_range', 'liwan_inbox_hours_holiday', 'liwan_inbox_report_day',
)


def migrate(cr, version):
    if not version:
        return
    if table_exists(cr, OLD_TABLE) and table_exists(cr, NEW_TABLE):
        raise UserError(
            f'This database has both {OLD_TABLE} and {NEW_TABLE}, so the inbox teams cannot be told from the departments. '
            f'Keep the rows of one of the two tables, drop the other, then run the upgrade again.',
        )
    for old, new in ((OLD_TABLE, NEW_TABLE), (OLD_MEMBERS, NEW_MEMBERS)):
        if table_exists(cr, old):
            cr.execute(SQL('ALTER TABLE %s RENAME TO %s', SQL.identifier(old), SQL.identifier(new)))
    for table in LINKED_TABLES:
        if column_exists(cr, table, 'department_id'):
            rename_column(cr, table, 'department_id', 'team_id')
    _rename_constraints(cr)
    _rename_indexes_and_sequence(cr)
    if column_exists(cr, 'liwan_inbox_settings', 'visibility_policy'):
        cr.execute("UPDATE liwan_inbox_settings SET visibility_policy = 'team' WHERE visibility_policy = 'department'")


def _rename_constraints(cr):
    """Under an old name the update would add a second constraint beside it (see README.md)."""
    cr.execute(r"""
        SELECT t.relname, c.conname
          FROM pg_constraint c
          JOIN pg_class t ON t.oid = c.conrelid
         WHERE t.relnamespace = current_schema::regnamespace
           AND t.relname LIKE 'liwan\_inbox\_%'
           AND c.conname LIKE '%department%'
    """)
    for table, name in cr.fetchall():
        cr.execute(SQL(
            'ALTER TABLE %s RENAME CONSTRAINT %s TO %s',
            SQL.identifier(table), SQL.identifier(name), SQL.identifier(_new_name(name)),
        ))


def _rename_indexes_and_sequence(cr):
    """The indexes that back a constraint took its new name already."""
    cr.execute(r"""
        SELECT relname, relkind = 'S'
          FROM pg_class
         WHERE relnamespace = current_schema::regnamespace
           AND relkind IN ('i', 'S')
           AND relname LIKE 'liwan\_inbox\_%department%'
    """)
    for name, is_sequence in cr.fetchall():
        cr.execute(SQL(
            'ALTER SEQUENCE %s RENAME TO %s' if is_sequence else 'ALTER INDEX %s RENAME TO %s',
            SQL.identifier(name), SQL.identifier(_new_name(name)),
        ))


def _new_name(name):
    return name.replace('department', 'team')
