# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Piped into `odoo-bin shell` on the canary tenant while the candidate release runs privately, before any other tenant is
upgraded: one authenticated API answer and one cron job run by the running cron worker. Prints markers and the names of
what failed, never a value, and fails closed: any exception or a missed deadline is a failed probe."""
import sys
import time

from odoo import fields

# A purge that only deletes expired sign-in codes: cheap, idempotent and installed with the platform.
CRON_XMLID = 'liwan_core.ir_cron_liwan_login_code_purge'
HEARTBEAT_SECONDS = 90  # the cron worker wakes at least once a minute; the trigger only brings that forward
POLL_SECONDS = 2


def read_me(env):
    """The answer of ``GET /api/v1/me`` (the same serializer) for the first active internal user, as that user."""
    from odoo.addons.liwan_api.serializers.user import dump_me

    user = env['res.users'].search([('share', '=', False), ('active', '=', True)], order='id', limit=1)
    if not user:
        return 'no active internal user'
    answer = dump_me(env(user=user.id)['res.users'].browse(user.id))
    if not isinstance(answer, dict) or answer.get('id') != user.id or not answer.get('login'):
        return 'the answer is not the signed-in user'
    return ''


def wait_for_cron(env, clock=time.monotonic, sleep=time.sleep):
    """Queue the cron job now and wait until the cron worker has run it: ``lastcall`` moves only when a worker finished it."""
    cron = env.ref(CRON_XMLID, raise_if_not_found=False)
    if not cron or not cron.active:
        return 'the cron job is missing or inactive'
    cron_id = cron.id
    started = fields.Datetime.now().replace(microsecond=0)
    cron._trigger()
    env.cr.commit()  # the worker reads committed rows, and the commit is what wakes it
    deadline = clock() + HEARTBEAT_SECONDS
    while True:
        env.cr.execute('SELECT lastcall FROM ir_cron WHERE id = %s', [cron_id])
        lastcall = env.cr.fetchone()[0]
        env.cr.rollback()  # end the snapshot: the next read must see what the worker commits
        if lastcall and lastcall >= started:
            return ''
        if clock() >= deadline:
            return f'no cron run within {HEARTBEAT_SECONDS} seconds'
        sleep(POLL_SECONDS)


def main(env, clock=time.monotonic, sleep=time.sleep):
    checks = (('API', lambda: read_me(env)), ('CRON', lambda: wait_for_cron(env, clock, sleep)))
    for name, check in checks:
        try:
            problem = check()
        except Exception as error:  # fail closed: only the class name is printed, never its message
            problem = f'raised {type(error).__name__}'
        if problem:
            sys.stdout.write(f'CANARY_PROBE_FAIL {name} {problem}\n')
            return 1
        sys.stdout.write(f'CANARY_PROBE_{name} ok\n')
    sys.stdout.write('CANARY_PROBE_OK\n')
    return 0


if __name__ == '__main__':
    sys.exit(main(globals()['env']))  # The Odoo shell injects this tenant's environment.
