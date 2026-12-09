# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Pipe into `odoo-bin shell` once per tenant; LIWAN_RESEAL_CHECK=1 leaves sealed values unchanged.

Odoo shell startup can write unrelated registry defaults before this script runs.
"""
import json
import logging
import os
import sys
from collections import Counter

from psycopg2 import Error as PostgresError

from odoo.exceptions import UserError
from odoo.fields import Domain

from odoo.addons.liwan_core.models import secret_box

PG_LOG_PREREQUISITE = (
    'Unsupported PostgreSQL statement logging. Require log_statement not mod/all and '
    'GRANT SET ON PARAMETER log_min_error_statement, log_min_duration_statement, '
    'log_statement_sample_rate, log_transaction_sample_rate TO <role>.'
)


def protect_statement_logs(cr):
    try:
        # PostgreSQL samples at transaction start. The shell has rolled back its startup transaction.
        connection = cr.connection
        if connection.autocommit:
            return False
        connection.autocommit = True
        try:
            cr.execute('SET log_transaction_sample_rate = 0', log_exceptions=False)
            cr.execute("SELECT current_setting('log_transaction_sample_rate')::numeric = 0", log_exceptions=False)
            if cr.fetchone() != (True,):
                return False
        finally:
            connection.autocommit = False

        cr.execute("""
            SET LOCAL log_min_error_statement = 'panic';
            SET LOCAL log_min_duration_statement = -1;
            SET LOCAL log_statement_sample_rate = 0;
        """, log_exceptions=False)
        cr.execute("""
            SELECT current_setting('log_statement') NOT IN ('mod', 'all')
               AND current_setting('log_min_error_statement') = 'panic'
               AND current_setting('log_min_duration_statement') = '-1'
               AND current_setting('log_statement_sample_rate')::numeric = 0
               AND current_setting('log_transaction_sample_rate')::numeric = 0
        """, log_exceptions=False)
        return cr.fetchone() == (True,)
    except PostgresError:
        return False


def scan(env, current, census, *, check):
    malformed = 0
    for name in sorted(env):
        model = env[name]
        fields = getattr(model, '_liwan_sealed_fields', {})
        if not fields or model._abstract:
            continue
        domain = Domain.OR(Domain(field, '!=', False) for field in fields)
        for record in model.with_context(active_test=False).search_fetch(domain, tuple(fields), order='id'):
            updates = {}
            row_failed = False
            for field, purpose in fields.items():
                token = record[field]
                if not token:
                    continue
                key_id = secret_box.stored_key_id(token)
                if key_id is None:
                    malformed += 1
                    census['failed'] += 1
                    row_failed = True
                    continue
                census['by_key_id'][key_id] += 1
                try:
                    plain = secret_box.decrypt(record.env, purpose, token)
                except UserError:
                    census['failed'] += 1
                    row_failed = True
                    continue
                census['opened'] += 1
                if not check and key_id != current:
                    updates[field] = secret_box.encrypt(record.env, purpose, plain)
            if updates and not row_failed:
                if not record.write(updates):
                    message = 'A sealed row refused the update.'
                    raise RuntimeError(message)
                record.flush_recordset(tuple(updates))
    return malformed


def reseal(env, census, *, check):
    if env is None or not env.su or 'liwan.sealed.mixin' not in env:
        return 'Run in a LiwanOS tenant Odoo shell with a superuser environment.'
    # Protect this transaction before any UPDATE, including successful statements that could log ciphertext.
    if not protect_statement_logs(env.cr):
        return PG_LOG_PREREQUISITE
    try:
        current, _ = secret_box._keyring(env)
    except UserError:
        return 'The Odoo secret keyring is not configured.'
    malformed = scan(env, current, census, check=check)
    if census['failed']:
        return f'Some stored values could not be opened ({malformed} malformed key envelopes).'
    if check and any(key_id != current for key_id in census['by_key_id']):
        return 'Some stored values do not name the current key id.'
    if not check:
        # The shell rolls back uncommitted work on exit, including any earlier row writes on failure.
        env.cr.commit()
    return None


def main(env):
    mode = os.environ.get('LIWAN_RESEAL_CHECK', '0')
    census = {'by_key_id': Counter(), 'opened': 0, 'failed': 0}
    try:
        if mode not in ('0', '1'):
            problem = 'LIWAN_RESEAL_CHECK must be 0 or 1.'
        else:
            problem = reseal(env, census, check=mode == '1')
    except Exception:  # noqa: BLE001 - ORM/driver exceptions can include values in their text.
        problem = 'The re-seal operation could not finish. Do not retire any key.'
    if problem:
        sys.stderr.write(f'RESEAL_FAILED {problem}\n')
    sys.stdout.write(json.dumps(census, sort_keys=True) + '\n')
    return int(problem is not None)


if __name__ == '__main__':
    # In this one-shot shell process, suppress ORM diagnostics that can include SQL values.
    logging.disable(logging.CRITICAL)
    sys.exit(main(globals().get('env')))
