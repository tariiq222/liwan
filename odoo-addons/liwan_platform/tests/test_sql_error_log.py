# Part of Odoo. See LICENSE file for full copyright and licensing details.
import io
import logging

import psycopg2

from odoo import netsvc
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from odoo.addons.liwan_platform.hooks import post_load
from odoo.addons.liwan_platform.sql_error_log import (
    MESSAGE_WITHHELD,
    STATEMENT_WITHHELD,
    SafeLogRecordFactory,
    StatementLogFilter,
    describe_statement,
)

# Invented values. Each is one a log line must never show, whatever table it belongs to.
IBAN = 'SA00FIXTURE0000000000001'
WAGE = '48213.77'
NOTE = 'fixture note\nwith %s and "quotes"'
LEAKS = (IBAN, WAGE, 'fixture note', 'with %s and')

SQL_LOGGER = logging.getLogger('odoo.sql_db')
CALLER = logging.getLogger('odoo.addons.liwan_platform.tests.sql_error_log')
INSERT = 'INSERT INTO "sql_log_probe" ("iban", "wage", "note") VALUES (%s, %s, %s)'
SAFE_INSERT = 'INSERT INTO "sql_log_probe" ("iban", "wage", "note") [values withheld]'


@tagged('post_install', '-at_install', 'liwan')
class TestSqlErrorLog(TransactionCase):
    """A failed statement reaches no logger with the values it carried, and still says what failed."""

    def setUp(self):
        super().setUp()
        self.env.cr.execute('''
            CREATE TEMPORARY TABLE sql_log_probe (
                iban text CONSTRAINT sql_log_probe_iban_unique UNIQUE,
                wage numeric NOT NULL CONSTRAINT sql_log_probe_wage_positive CHECK (wage > 0),
                note text
            ) ON COMMIT DROP
        ''')
        self.env.cr.execute(INSERT, (IBAN, WAGE, NOTE))

    def _failure(self, query, params=None):
        """The exception a failing statement raises, out of its savepoint."""
        try:
            with self.env.cr.savepoint(flush=False):
                self.env.cr.execute(query, params)
        except Exception as error:  # noqa: BLE001 (the test reads whatever the statement raised)
            return error
        return self.fail('the statement did not fail')

    def _failure_unlogged(self, query, params):
        with mute_logger('odoo.sql_db'):
            return self._failure(query, params)

    def _logged(self, action):
        """Everything every logger writes during ``action``, as a handler formats it, tracebacks included."""
        with self.assertLogs(level='INFO') as captured:
            action()
        return '\n'.join(captured.output)

    def _assert_no_value(self, output):
        for leak in LEAKS:
            self.assertNotIn(leak, output)

    def test_a_constraint_violation_logs_its_name_and_no_value(self):
        def fail_and_log(params):
            error = self._failure(INSERT, params)
            try:
                raise error
            except psycopg2.Error:
                CALLER.exception('job %s failed', 7)

        for params, sqlstate, name, constraint in (
            ((IBAN, WAGE, NOTE), '23505', 'UniqueViolation', 'constraint sql_log_probe_iban_unique'),
            ((IBAN + 'X', None, NOTE), '23502', 'NotNullViolation', 'column wage'),
            ((IBAN + 'X', '-' + WAGE, NOTE), '23514', 'CheckViolation', 'constraint sql_log_probe_wage_positive'),
        ):
            with self.subTest(sqlstate=sqlstate):
                output = self._logged(lambda params=params: fail_and_log(params))
                self._assert_no_value(output)
                self.assertIn(f'ERROR:odoo.sql_db:bad query: {SAFE_INSERT}\nERROR: ', output)
                self.assertEqual(output.count(f'SQLSTATE {sqlstate} {name}, table sql_log_probe, {constraint}'), 2)
                # The traceback keeps its frames and the exact class of the error.
                self.assertIn('job 7 failed\nTraceback (most recent call last):', output)
                self.assertIn('self.env.cr.execute(query, params)', output)
                self.assertIn(f'psycopg2.errors.{name}: ', output)

    def test_an_exception_made_from_the_error_is_logged_without_the_value(self):
        """``odoo.service.model.retrying`` puts the DETAIL line in a ``ValidationError``, which ``odoo.http`` logs alone."""
        languages = self.env['res.lang'].with_context(active_test=False).search([], limit=2)
        languages[0].name = IBAN
        self.env.flush_all()
        unique = self._failure_unlogged('UPDATE res_lang SET name = %s WHERE id = %s', (IBAN, languages[1].id))
        check = self._failure_unlogged(INSERT, (IBAN + 'X', '-' + WAGE, NOTE))
        for error, kept in (
            (unique, 'Detail: [values withheld]'),
            # Stock has no message of its own for a CHECK violation and gives the whole text of the driver.
            (check, 'SQLSTATE 23514 CheckViolation, table sql_log_probe, constraint sql_log_probe_wage_positive'),
        ):
            with self.subTest(error=type(error).__name__):
                message = languages._sql_error_to_message_generic(error)
                refusal = ValidationError(f'The operation cannot be completed: {message}')
                refusal.__cause__ = error

                def log(refusal=refusal):
                    CALLER.warning(refusal)
                    CALLER.warning('refused: %s', refusal, exc_info=refusal)

                output = self._logged(log)
                self._assert_no_value(output)
                # The line, the argument and the last line of the traceback.
                self.assertEqual(output.count('The operation cannot be completed: '), 3)
                self.assertGreaterEqual(output.count(kept), 3)
                self.assertIn('The above exception was the direct cause of the following exception:', output)
                # The exception is whole: the user still reads the stock message.
                self.assertTrue(IBAN in str(refusal) and IBAN in str(error))

    def test_a_line_given_only_the_text_of_the_error_loses_the_value(self):
        """The schema logger writes ``*error.args`` and other code ``error.pgerror``, a detail or a list of errors."""
        def fail_and_log():
            error = self._failure(INSERT, (IBAN, WAGE, NOTE))
            try:
                raise error
            except psycopg2.Error as caught:
                CALLER.warning(*caught.args)
                CALLER.info('merge failed: %s', caught.pgerror)
                CALLER.info('merge failed: %(detail)s', {'detail': caught.diag.message_detail})
                CALLER.info('merge failed: %r', caught)
            CALLER.info('merges failed: %s', [error])

        output = self._logged(fail_and_log)
        self._assert_no_value(output)
        self.assertEqual(output.count('duplicate key value violates unique constraint "sql_log_probe_iban_unique"'), 5)

    def test_a_message_that_quotes_a_value_is_withheld(self):
        for query, params, sqlstate in (
            ('SELECT %s::integer', (IBAN,), '22P02'),
            ('SELECT %s::date', (IBAN,), '22007'),
            (f'SELECT 1 {IBAN} {IBAN}', None, '42601'),
            # A RAISE says what its author wrote, whatever SQLSTATE it borrows.
            (f"DO $$ BEGIN RAISE EXCEPTION 'refused {IBAN}' USING ERRCODE = 'unique_violation'; END $$", None, '23505'),
        ):
            with self.subTest(sqlstate=sqlstate):
                output = self._logged(lambda query=query, params=params: self._failure(query, params))
                self._assert_no_value(output)
                self.assertIn(f'ERROR: {MESSAGE_WITHHELD}\nSQLSTATE {sqlstate} ', output)

    def test_an_error_that_is_not_the_servers_is_named_by_its_class(self):
        output = self._logged(lambda: self._failure(INSERT, (IBAN + '\x00', WAGE, NOTE)))
        self._assert_no_value(output)
        self.assertIn(f'bad query: {SAFE_INSERT}\nERROR: ValueError', output)

    def test_a_statement_keeps_only_its_verb_and_names(self):
        for statement, safe in (
            (b'INSERT INTO "t" ("a", b) VALUES (\'x\')', 'INSERT INTO "t" ("a", b) [values withheld]'),
            ("INSERT INTO t SELECT 'x'", 'INSERT INTO t [values withheld]'),
            ("INSERT INTO t (SELECT 'x')", 'INSERT INTO t [values withheld]'),
            ('\n  UPDATE "t" SET "a" = \'UPDATE "x"\'', 'UPDATE "t" [values withheld]'),
            ("DELETE FROM public.t WHERE a = 'x'", 'DELETE FROM public.t [values withheld]'),
            ('SELECT "t"."id" FROM "t" WHERE a = \'x\'', 'SELECT "t"."id" [values withheld]'),
            ("SELECT 'x from y'", 'SELECT [values withheld]'),
            ("WITH a AS (SELECT 'x') SELECT 1", 'WITH [values withheld]'),
            ("/* x */ SELECT 1", STATEMENT_WITHHELD),
            ("x", STATEMENT_WITHHELD),
        ):
            with self.subTest(statement=statement):
                self.assertEqual(describe_statement(statement), safe)

    def test_other_log_lines_are_left_alone(self):
        def log():
            CALLER.warning('kept %s %d %r', IBAN, 7, [WAGE])
            CALLER.error('kept too', exc_info=RuntimeError(NOTE))

        output = self._logged(log)
        self.assertIn(f"kept {IBAN} 7 ['{WAGE}']", output)
        self.assertIn(f'RuntimeError: {NOTE}', output)

    def test_a_logged_object_that_cannot_be_printed_never_raises_into_the_caller(self):
        class Unprintable(Exception):
            def __str__(self):
                raise RuntimeError(IBAN)

        def fail_and_log():
            error = self._failure(INSERT, (IBAN, WAGE, NOTE))
            CALLER.warning('%s %s', error, Unprintable())

        output = self._logged(fail_and_log)
        self._assert_no_value(output)
        self.assertIn('log line withheld: it could not be cleaned (RuntimeError)', output)

    def test_both_parts_are_installed_once(self):
        # A second install (an upgrade) stacks nothing.
        post_load()
        self.assertEqual(len([item for item in SQL_LOGGER.filters if isinstance(item, StatementLogFilter)]), 1)
        factory = logging.getLogRecordFactory()
        self.assertIsInstance(factory, SafeLogRecordFactory)
        self.assertNotIsInstance(factory.factory, SafeLogRecordFactory)

    def test_canary_stock_still_logs_the_values(self):
        """Fails once stock Odoo logs a failed statement without its values: then delete ``sql_error_log.py`` and its entry
        in docs/odoo-update-assessment.md section 9, and keep the tests above that still hold.
        """
        installed = logging.getLogRecordFactory()
        filters = SQL_LOGGER.filters[:]
        handler = logging.StreamHandler(io.StringIO())
        propagate = SQL_LOGGER.propagate
        try:
            logging.setLogRecordFactory(netsvc.LogRecord)
            SQL_LOGGER.filters = [item for item in filters if not isinstance(item, StatementLogFilter)]
            SQL_LOGGER.propagate = False
            SQL_LOGGER.addHandler(handler)
            self._failure(INSERT, (IBAN, WAGE, NOTE))
        finally:
            SQL_LOGGER.removeHandler(handler)
            SQL_LOGGER.propagate = propagate
            SQL_LOGGER.filters = filters
            logging.setLogRecordFactory(installed)
        statement, _separator, error = handler.stream.getvalue().partition('\nERROR: ')
        self.assertIn(WAGE, statement, 'stock no longer logs the values of a failed statement: StatementLogFilter can go')
        self.assertIn(IBAN, error, 'stock no longer logs the DETAIL line of an error: SafeLogRecordFactory can go')
