# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Piped into `odoo-bin shell`: verify settled modules, the cron schema gate and coverage of stored key ids."""
import os
import sys

from psycopg2 import Error as PostgresError

from odoo.exceptions import UserError
from odoo.fields import Domain

from odoo.addons.liwan_core.models import secret_box
from odoo.addons.liwan_shared_dbselect import schema_problem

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


def sealed_key_problems(env, *, require_sealed):
    if not env.su or 'liwan.sealed.mixin' not in env:
        return 0, ['sealed key census requires a LiwanOS superuser environment']
    try:
        _, masters = secret_box._keyring(env)
    except UserError:
        return 0, ['Odoo secret keyring is not configured']

    inspected = 0
    missing = set()
    malformed = 0
    problems = []
    for name in sorted(env):
        model = env[name]
        fields = tuple(getattr(model, '_liwan_sealed_fields', ()))
        if not fields or model._abstract:
            continue
        model = model.with_context(active_test=False)
        field_domains = {field: Domain(field, '!=', False) for field in fields}
        stored = {field: model.search_count(domain) for field, domain in field_domains.items()}
        seen = dict.fromkeys(fields, 0)
        for record in model.search_fetch(Domain.OR(field_domains.values()), fields):
            for field in fields:
                token = record[field]
                if not token:
                    continue
                seen[field] += 1
                key_id = secret_box.stored_key_id(token)
                if key_id is None:
                    malformed += 1
                elif key_id not in masters:
                    missing.add(key_id)

        for field, count in seen.items():
            inspected += count
            if count != stored[field]:
                problems.append(f'sealed census mismatch for {name}.{field}: stored={stored[field]} inspected={count}')

    if not inspected and require_sealed:
        problems.append('no stored sealed values were inspected (LIWAN_SMOKE_REQUIRE_SEALED=1)')
    if malformed:
        problems.append(f'{malformed} stored sealed values lack a valid key envelope')
    if missing:
        problems.append(f'stored values name key ids absent from the ring: {", ".join(sorted(missing))}')
    return inspected, problems


def main(env):
    require_sealed = os.environ.get('LIWAN_SMOKE_REQUIRE_SEALED', '0')
    if require_sealed not in ('0', '1'):
        sys.stdout.write('UPGRADE_SMOKE_FAIL LIWAN_SMOKE_REQUIRE_SEALED must be 0 or 1\n')
        return 1
    if not protect_statement_logs(env.cr):
        sys.stdout.write(f'UPGRADE_SMOKE_FAIL {PG_LOG_PREREQUISITE}\n')
        return 1
    Module = env['ir.module.module']
    installed = Module.search([('name', '=like', 'liwan_%'), ('state', '=', 'installed')])
    unsettled = Module.search([('state', 'in', ('to upgrade', 'to install', 'to remove'))])
    problems = [f'{m.name} state={m.state}' for m in unsettled]
    if not installed:
        problems.append('no liwan module is installed')
    if not installed.filtered(lambda module: module.name == 'liwan_platform'):
        problems.append('liwan_platform is not installed')
    if reason := schema_problem(env.cr):
        # The shared runtime's cron list would skip this database: its cron would silently stop.
        problems.append(f'cron schema gate refuses this database: {reason}')
    inspected, key_problems = sealed_key_problems(env, require_sealed=require_sealed == '1')
    problems.extend(key_problems)
    sys.stdout.write(f'UPGRADE_SMOKE_SEALED inspected={inspected}\n')
    for problem in problems:
        sys.stdout.write(f'UPGRADE_SMOKE_FAIL {problem}\n')
    sys.stdout.write('UPGRADE_SMOKE_FAILED\n' if problems else f'UPGRADE_SMOKE_OK installed={len(installed)}\n')
    return int(bool(problems))


if __name__ == '__main__':
    sys.exit(main(globals()['env']))  # The Odoo shell injects this tenant's environment.
