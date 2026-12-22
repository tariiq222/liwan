# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The usage row and the rate buckets of integration keys, and the one place that writes them.

The counters are raw SQL on these two tables of ours, on purpose: a counter that many requests move at once needs an
atomic in-place ``INSERT ... ON CONFLICT DO UPDATE ... RETURNING``, which the ORM cannot say. The ORM's read, add one,
write would lose counts between two requests, and under Odoo's REPEATABLE READ the second writer of a row fails with a
serialization error that the request retry replays (the documented failure, and the same cure, as
``liwan.login.throttle`` in ``liwan_api``). The statements run on a cursor of their own at READ COMMITTED, committed at
once, so the request holds no counter row lock through its handler.
"""
import contextlib
import ipaddress

from psycopg2.extensions import TRANSACTION_STATUS_IDLE

from odoo import api, fields, models

from .constants import (
    KEY_BUCKET_RETENTION,
    KEY_CLIENT_COUNT_CAP,
    KEY_CLIENT_ROWS_MAX,
    KEY_USAGE_INTERVAL,
)

# The per-client row that counts every client past ``KEY_CLIENT_ROWS_MAX`` distinct rows in a minute. Not an address.
CLIENT_OVERFLOW = 'overflow'
IPV6_BUCKET_PREFIX = 64


def client_bucket(value):
    """The per-client bucket of the address ``value``, or None for anything that is not an address.

    An IPv4 address is its own bucket; an IPv6 address is bucketed by its /64 (one subscriber holds a whole /64, so
    its addresses must not each take a row); an IPv4-mapped IPv6 address is the IPv4 address it carries.
    """
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return None
    if '%' in value:
        # A scoped address names an interface of the proxy, never a client.
        return None
    if address.version == 6 and address.ipv4_mapped:
        address = address.ipv4_mapped
    if address.version == 4:
        return str(address)
    return str(ipaddress.ip_network((address, IPV6_BUCKET_PREFIX), strict=False).network_address)


def minute_of(now):
    return now.replace(second=0, microsecond=0)


@contextlib.contextmanager
def counter_transaction(env, key):
    """A cursor of its own at READ COMMITTED, committed on exit, with the counters of ``key`` locked for its writers.

    The advisory lock takes the writers of one key in turn (so the per-client row cap below is exact) and makes no
    other key wait. Only a transaction that has not begun can choose its level: a test hands out a savepoint inside
    its own transaction here, which has no concurrent writer.
    """
    with env.registry.cursor() as cr:
        if cr.connection.info.transaction_status == TRANSACTION_STATUS_IDLE:
            cr.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
        cr.execute("SELECT pg_advisory_xact_lock(hashtext('liwan.integration.key'), %s)", [key.id])
        yield cr


def _bump_bucket(cr, key, minute, client_ip, cap=None):
    """Add one to the bucket and return its new count; at ``cap`` nothing is written and the cap is returned."""
    cr.execute(
        """
        INSERT INTO liwan_integration_key_bucket AS b (key_id, company_id, minute, client_ip, request_count)
        VALUES (%s, %s, %s, %s, 1)
        ON CONFLICT (key_id, minute, COALESCE(client_ip, '')) DO UPDATE
        SET request_count = b.request_count + 1
        WHERE %s::integer IS NULL OR b.request_count < %s::integer
        RETURNING request_count
        """,
        [key.id, key.company_id.id, minute, client_ip, cap, cap],
    )
    row = cr.fetchone()
    return row[0] if row else cap


def charge_key(cr, key, now):
    """Count one request against the key's own limit; the count including this request."""
    return _bump_bucket(cr, key, minute_of(now), None)


def count_client(cr, key, now, bucket):
    """Count one request of ``bucket`` (a ``client_bucket``) for this minute; the count including this request, or
    None when the client was counted in the shared overflow row (that count is no client's own).

    A client's count stops at ``KEY_CLIENT_COUNT_CAP``. Once the key has ``KEY_CLIENT_ROWS_MAX`` client rows in the
    minute, a client with no row yet is counted in the shared overflow row instead, so no flood of addresses can grow
    the table. The caller holds the key's advisory lock (``counter_transaction``), which makes the row count exact.
    """
    minute = minute_of(now)
    cr.execute(
        """
        SELECT COALESCE(bool_or(client_ip = %s), false), count(*) FILTER (WHERE client_ip <> %s)
        FROM liwan_integration_key_bucket WHERE key_id = %s AND minute = %s AND client_ip IS NOT NULL
        """,
        [bucket, CLIENT_OVERFLOW, key.id, minute],
    )
    has_row, rows = cr.fetchone()
    target = bucket if has_row or rows < KEY_CLIENT_ROWS_MAX else CLIENT_OVERFLOW
    count = _bump_bucket(cr, key, minute, target, cap=KEY_CLIENT_COUNT_CAP)
    return None if target == CLIENT_OVERFLOW else count


def mark_used(cr, key, now):
    """Record the use of the key, at most once a minute; a write that loses a race changes nothing and never raises."""
    cr.execute(
        """
        INSERT INTO liwan_integration_key_usage AS u (key_id, company_id, last_used_at)
        VALUES (%s, %s, %s)
        ON CONFLICT (key_id) DO UPDATE SET last_used_at = EXCLUDED.last_used_at
        WHERE u.last_used_at <= EXCLUDED.last_used_at - %s
        """,
        [key.id, key.company_id.id, now, KEY_USAGE_INTERVAL],
    )


class LiwanIntegrationKeyUsage(models.Model):
    """The usage row of one key: when it was last used, written at most once a minute (``mark_used``)."""
    _name = 'liwan.integration.key.usage'
    _description = 'LiwanOS integration key usage'
    _liwan_scope = 'company'

    key_id = fields.Many2one('liwan.integration.key', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='key_id.company_id', store=True, index=True)
    last_used_at = fields.Datetime(required=True)

    _key_unique = models.Constraint('UNIQUE(key_id)', 'A key has one usage row.')


class LiwanIntegrationKeyBucket(models.Model):
    """The request counter of one key for one minute, and for a publishable key also of one client address.

    A request increments its bucket in place (``charge_key``, ``count_client``); no row is ever added per request. The
    key's own bucket is what its rate limit reads. Refusals are not counted here: the audit log line of each one,
    with the key id, is their trail. The cron deletes buckets older than 24 hours.
    """
    _name = 'liwan.integration.key.bucket'
    _description = 'LiwanOS integration key rate bucket'
    _liwan_scope = 'company'
    _order = 'minute desc, id desc'

    key_id = fields.Many2one('liwan.integration.key', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='key_id.company_id', store=True, index=True)
    minute = fields.Datetime(required=True, index=True)
    # Empty on the key's own bucket; the client bucket (``client_bucket``) or ``overflow`` on a publishable key's.
    client_ip = fields.Char()
    request_count = fields.Integer(required=True, default=0)

    _key_minute_client_unique = models.UniqueIndex(
        "(key_id, minute, COALESCE(client_ip, ''))", 'A key has one bucket per minute and client.',
    )

    @api.model
    def _liwan_purge_old(self):
        """Delete the buckets older than 24 hours (the cron, as the cron's own user)."""
        self.search([('minute', '<', fields.Datetime.now() - KEY_BUCKET_RETENTION)]).unlink()
