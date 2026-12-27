# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A failed SQL statement never writes the values it carried to the log.

Stock Odoo writes them twice. ``Cursor.execute`` (``odoo/sql_db.py``) logs ``bad query`` with the statement as it was sent,
every value filled in, and with the driver's text, whose DETAIL line repeats the row (``Key (phone)=(...) already exists``,
``Failing row contains (...)``). The same text then follows the exception into every traceback, into the ``ValidationError``
that ``odoo.service.model.retrying`` builds from it, and into the lines of the schema, cron and http loggers.

Two parts, because the statement has one logger and the driver's text has all of them:

- ``StatementLogFilter`` on ``odoo.sql_db`` replaces the statement with its verb, table and column names;
- ``SafeLogRecordFactory`` builds the records of every logger. When a server error is in the record, in its exception chain
  or being handled while the line is written, the exact texts of that error are replaced. No value is looked for by its shape.

What stays is what an engineer needs: the SQLSTATE and class of the error, its primary message where PostgreSQL only names
schema objects in it, and the table, column and constraint. The exception itself is not touched, so callers and the answer
the user gets do not change.

What stays open:

- the log of an upgrade before this addon is loaded: ``post_load`` installs both parts, so a statement that fails in an addon
  loaded earlier (``base``, stock addons) is logged as stock logs it;
- the standard error of an ``odoo shell`` whose own code raises: Python prints that traceback, no logger does;
- PostgreSQL's own log. ``deploy/`` starts every server with ``log_min_error_statement=panic`` and
  ``log_error_verbosity=terse``, which leave out the statement and the DETAIL and CONTEXT lines but keep the primary message,
  and that message quotes the input of a class 22 error and whatever a RAISE says.

Local workaround over Odoo: entry 7 of docs/odoo-update-assessment.md section 9 says what to check on an update. Delete this
module, its installation in ``hooks.py`` and its tests when stock Odoo stops logging values:
``test_canary_stock_still_logs_the_values`` in ``tests/test_sql_error_log.py`` fails then.
"""
import logging
import re
import sys
import traceback
from collections.abc import Mapping

import psycopg2

VALUES_WITHHELD = '[values withheld]'
MESSAGE_WITHHELD = '[message withheld]'
STATEMENT_WITHHELD = '[statement withheld]'

# The start of a statement, where the grammar allows keywords and names only: a value can stand in none of these places.
_NAME = r'(?:"[^"]+"|[A-Za-z_]\w*)'
_TABLE = rf'{_NAME}(?:\.{_NAME})?'
STATEMENT_HEAD = re.compile(
    rf'\s*(?:INSERT\s+INTO\s+{_TABLE}(?:\s*\(\s*{_NAME}(?:\s*,\s*{_NAME})*\s*\))?'
    rf'|UPDATE\s+(?:ONLY\s+)?{_TABLE}'
    rf'|DELETE\s+FROM\s+(?:ONLY\s+)?{_TABLE}'
    r'|SELECT\s+"[^"]+"\."[^"]+"'
    r'|(?:SELECT|WITH|INSERT|UPDATE|DELETE|MERGE|COPY|LOCK|CREATE|ALTER|DROP|TRUNCATE|COMMENT|SET|SAVEPOINT|ROLLBACK|RELEASE)\b)',
    re.IGNORECASE,
)

# The SQLSTATE classes whose primary message names schema objects, limits or states and never quotes a value. Any other
# message is withheld: class 22 quotes the input it cannot read, and a RAISE says whatever its author wrote.
NAMING_CLASSES = frozenset((
    '08', '0A', '21', '23', '25', '26', '28', '2D', '34', '3B', '3D', '3F', '40', '42', '53', '54', '55', '57', '58',
))
# Class 22 messages without the input: value too long for the column's type, division by zero.
NAMING_CODES = frozenset(('22001', '22012'))
# Class 42 messages that quote a piece of the statement: a syntax error and an invalid name.
QUOTING_CODES = frozenset(('42601', '42602'))
# The PostgreSQL function that reports a PL/pgSQL RAISE, whatever SQLSTATE its author gave it.
RAISE_FUNCTION = 'exec_stmt_raise'


class StatementLogFilter(logging.Filter):
    """Replace the statement of a failed query, and the text of an error that is not the driver's, before any handler.

    Stock logs ``'bad query: %s\\nERROR: %s'`` with the statement and the exception; it is the only ERROR line of the logger.
    """

    def filter(self, record):
        if record.levelno >= logging.ERROR and isinstance(record.args, tuple) and len(record.args) == 2:
            statement, error = record.args
            if isinstance(error, BaseException) and not isinstance(error, psycopg2.Error):
                # Raised while the values were being adapted, so its text may quote one; its caller still gets it whole.
                error = type(error).__name__
            record.args = (describe_statement(statement), error)
        return True


class CleanedMapping(Mapping):
    """The mapping a line was given as its only argument, each value and its own text cleaned when the line reads them."""

    def __init__(self, mapping, cleaned):
        self.mapping, self.cleaned = mapping, cleaned

    def __getitem__(self, key):
        return self.cleaned(self.mapping[key])

    def __iter__(self):
        return iter(self.mapping)

    def __len__(self):
        return len(self.mapping)

    def __bool__(self):
        # ``request.geoip`` has a truth value and no length.
        return bool(self.mapping)

    def __str__(self):
        return self.cleaned(str(self.mapping))

    def __repr__(self):
        return self.cleaned(repr(self.mapping))


class SafeLogRecordFactory:
    """The log record factory in place before it, whose records carry no driver text that may hold a value."""

    def __init__(self, factory):
        self.factory = factory

    def __call__(self, *args, **kwargs):
        record = self.factory(*args, **kwargs)
        try:
            _withhold_driver_text(record)
        except Exception as error:  # noqa: BLE001 (a log call must not raise into its caller, whatever a logged object does)
            record.msg, record.args = 'log line withheld: it could not be cleaned (%s)', (type(error).__name__,)
            record.exc_info = record.exc_text = None
        return record


def install():
    """Install both parts, once per process."""
    logger = logging.getLogger('odoo.sql_db')
    if not any(isinstance(existing, StatementLogFilter) for existing in logger.filters):
        logger.addFilter(StatementLogFilter())
    factory = logging.getLogRecordFactory()
    if not isinstance(factory, SafeLogRecordFactory):
        logging.setLogRecordFactory(SafeLogRecordFactory(factory))


def describe_statement(statement):
    """The verb, table and column names a statement starts with; nothing of it when it starts any other way."""
    text = statement.decode(errors='replace') if isinstance(statement, bytes) else str(statement)
    head = STATEMENT_HEAD.match(text)
    return f'{head.group().strip()} {VALUES_WITHHELD}' if head else STATEMENT_WITHHELD


def describe_error(error):
    """A server error without its values: the primary message, then the SQLSTATE, class and schema objects."""
    diag = error.diag
    facts = [f'SQLSTATE {error.pgcode} {type(error).__name__}']
    for label, name in (('table', diag.table_name), ('column', diag.column_name), ('constraint', diag.constraint_name)):
        if name:
            facts.append(f'{label} {name}')
    message = diag.message_primary if _names_only(error) else MESSAGE_WITHHELD
    return f'{message}\n{", ".join(facts)} {VALUES_WITHHELD}'


def driver_text_cleaner(*sources):
    """A function that replaces, in a text, what the server errors of ``sources`` say; ``None`` when there is no such error."""
    replacements = {}
    for error in _server_errors(sources):
        diag = error.diag
        for part in (diag.message_detail, diag.message_hint, diag.context, diag.internal_query):
            replacements[(part or '').strip()] = VALUES_WITHHELD
        if not _names_only(error):
            replacements[(diag.message_primary or '').strip()] = MESSAGE_WITHHELD
        for whole in (str(error), error.pgerror or ''):
            replacements[whole.strip()] = describe_error(error)
    replacements.pop('', None)
    if not replacements:
        return None
    replacements = {written: safe for text, safe in replacements.items() for written in _as_written(text)}
    longest_first = sorted(replacements.items(), key=lambda replacement: len(replacement[0]), reverse=True)
    return lambda text: _replace(text, longest_first)


def _as_written(text):
    """A text as it is, and as ``%r`` or a printed list or dict writes it, alone or in a text that holds both quotes."""
    return repr(text)[1:-1], repr(f'{text}"\'')[1:-4], text


def _replace(text, replacements):
    """``text`` with every part replaced, in the given order. What replaced a part is not searched for the next one."""
    pieces = [(text, True)]
    for part, safe in replacements:
        if part in text:
            pieces = list(_replace_in_pieces(pieces, part, safe))
    return ''.join(piece for piece, _searched in pieces)


def _replace_in_pieces(pieces, part, safe):
    for piece, searched in pieces:
        if not searched:
            yield piece, False
            continue
        first, *others = piece.split(part)
        yield first, True
        for other in others:
            yield safe, False
            yield other, True


def _names_only(error):
    """Whether the primary message of a server error can hold no value of the statement."""
    code = error.pgcode
    if error.diag.source_function == RAISE_FUNCTION or code in QUOTING_CODES:
        return False
    return code in NAMING_CODES or code[:2] in NAMING_CLASSES


def _server_errors(sources):
    """Every error the database server reported among ``sources``, what they contain and the chains of their exceptions.

    An error of the driver itself has no SQLSTATE: it describes a connection or a type, not a row. Every line of every logger
    comes here, so an object that cannot be read (``request.geoip`` lists no keys) is not searched and raises nothing.
    """
    errors, seen, pending = [], set(), list(sources)
    while pending:
        item = pending.pop()
        if not isinstance(item, (BaseException, list, tuple, set, Mapping)) or id(item) in seen:
            continue
        seen.add(id(item))
        if isinstance(item, psycopg2.Error) and item.pgcode:
            errors.append(item)
        try:
            pending.extend(_contents(item))
        except Exception:  # noqa: BLE001, S112 (a line without a server error is logged as stock logs it, whatever its arguments do)
            continue
    return errors


def _contents(item):
    if isinstance(item, Mapping):
        return item.values()
    if isinstance(item, BaseException):
        return (item.__cause__, item.__context__, *item.args)
    return item


def _withhold_driver_text(record):
    exc_info = record.exc_info if isinstance(record.exc_info, tuple) else (None, None, None)
    # The error being handled covers a line that was given its text alone: ``_schema.warning(*error.args)``.
    clean = driver_text_cleaner(exc_info[1], record.msg, record.args, sys.exc_info()[1])
    if clean is None:
        return

    def cleaned(value):
        if not isinstance(value, (str, BaseException, list, tuple, set, Mapping)):
            return value
        text = str(value)
        safe = clean(text)
        return value if safe == text else safe

    # The template stays a template: ``error_reporting`` sends it, and never the arguments.
    record.msg = cleaned(record.msg)
    if isinstance(record.args, Mapping):
        if _holds_driver_text(record.args, cleaned):
            record.args = CleanedMapping(record.args, cleaned)
    elif record.args:
        record.args = tuple(cleaned(value) for value in record.args)
    # A line that cannot be formatted raises here and is withheld: ``logging`` would print the error itself to stderr.
    record.getMessage()
    if exc_info[1] is not None:
        # A formatter writes ``exc_text`` when it is set, and the exception is left whole for whoever reads ``exc_info``.
        record.exc_text = _traceback_text(exc_info, clean)


def _holds_driver_text(mapping, cleaned):
    """Whether cleaning changes the mapping's own text or a value of it; one whose values cannot be listed is taken to."""
    try:
        return any(cleaned(value) is not value for value in (str(mapping), *mapping.values()))
    except Exception:  # noqa: BLE001 (the line then reads the mapping through the cleaner)
        return True


def _traceback_text(exc_info, clean):
    """The traceback the standard formatter prints, with the text of every exception of the chain cleaned."""
    report = traceback.TracebackException(*exc_info, compact=True)
    pending = [report]
    while pending:
        node = pending.pop()
        lines = [clean(line) for line in node.format_exception_only()]
        node.format_exception_only = lambda lines=lines, **_options: lines
        pending.extend(child for child in (node.__cause__, node.__context__, *(node.exceptions or ())) if child)
    return ''.join(report.format()).rstrip('\n')
