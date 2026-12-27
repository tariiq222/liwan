# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The tenant's stored attachment bytes: a ledger of signed changes, and reservations for the uploads in flight.

``liwan.storage.entry`` holds one signed change per claim. The transaction that changes an attachment inserts it, so the
change is counted exactly when the attachment change commits and disappears with it on a rollback, a rollback to a savepoint
included. The total is the sum of the rows and nothing else stores it.

A limit needs more than committed rows, because two uploads in flight cannot see each other's entries. An upload therefore
first commits a ``liwan.storage.reservation`` row on a short cursor of its own, keyed by the transaction id of the upload.
Nobody releases it: a reservation counts only while that transaction is unfinished, so a commit, a rollback, a retry and a
killed connection all end it. Dead rows are deleted by the next reservation.

The statements are raw SQL on these two tables of ours, on purpose: a check needs the entries, the reservations and the
unfinished transactions of one snapshot, which the ORM cannot say. The short cursor is READ COMMITTED and takes an advisory
lock, so the check and the reservation of one claim are one step for every other claim. No row lock of any other table is
ever taken while that lock is held.
"""
import contextlib
import logging
import time

from odoo import models

from .bigint import BigInteger

_logger = logging.getLogger(__name__)

# The id of the current top-level transaction, in the int8 the two tables store.
CURRENT_XID = 'pg_current_xact_id()::text::bigint'
# A visible reservation is always older than the snapshot's horizon, because its owner took its id before the reservation
# was committed. An id beyond the horizon belongs to another cluster (a restored dump) and owns nothing here.
OWNER_UNFINISHED = """(
    NOT pg_visible_in_snapshot(owner_xid::text::xid8, pg_current_snapshot())
    AND owner_xid::text::xid8 < pg_snapshot_xmax(pg_current_snapshot())
)"""
# The owner of a folded row: no transaction has this id, so a restored dump cannot mistake the row for its own.
NO_OWNER = 0


class LiwanStorageEntry(models.Model):
    _name = 'liwan.storage.entry'
    _description = 'LiwanOS stored bytes change'
    _liwan_scope = 'tenant'
    _log_access = False

    owner_xid = BigInteger(required=True, readonly=True)
    bytes = BigInteger(required=True, readonly=True)


class LiwanStorageReservation(models.Model):
    _name = 'liwan.storage.reservation'
    _description = 'LiwanOS stored bytes reserved by an unfinished upload'
    _liwan_scope = 'tenant'
    _log_access = False

    owner_xid = BigInteger(required=True, readonly=True)
    bytes = BigInteger(required=True, readonly=True)

    _owner_unique = models.Constraint('UNIQUE(owner_xid)', 'A transaction holds one storage reservation.')
    _bytes_positive = models.Constraint('CHECK(bytes >= 0)', 'A storage reservation cannot be negative.')


@contextlib.contextmanager
def ledger_writer(env):
    """A cursor of its own at READ COMMITTED holding the ledger lock, committed on exit; or the caller's own cursor.

    The caller's cursor is given while the registry loads (nothing else serves the database) and when a test makes the
    registry hand out its own connection: neither has a concurrent writer, and a lock or a row left there would block a real
    cursor until that transaction ends. The caller compares the result with ``env.cr`` and then only checks and inserts.
    """
    if env.registry.ready:
        with env.registry.cursor() as cr:
            if cr.connection is not env.cr.connection:
                cr.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
                started = time.monotonic()
                cr.execute("SELECT pg_advisory_xact_lock(hashtext('liwan.storage.entry'))")
                acquired = time.monotonic()
                yield cr
                _logger.debug(
                    'storage ledger lock: wait_ms=%.1f hold_ms=%.1f',
                    (acquired - started) * 1000, (time.monotonic() - acquired) * 1000,
                )
                return
    yield env.cr


def total(cr):
    """The bytes of every entry this cursor sees, its own uncommitted ones included."""
    cr.execute('SELECT COALESCE(SUM(bytes), 0)::bigint FROM liwan_storage_entry')
    return cr.fetchone()[0]


def record(cr, delta):
    """Insert one signed change, owned by the transaction of ``cr``."""
    cr.execute(f'INSERT INTO liwan_storage_entry (owner_xid, bytes) VALUES ({CURRENT_XID}, %s)', [delta])


def own_net(cr):
    """``(id, bytes)`` of the transaction of ``cr``: its id and the sum of the changes it recorded so far."""
    cr.execute(f"""
        SELECT {CURRENT_XID}, COALESCE(SUM(bytes), 0)::bigint
          FROM liwan_storage_entry
         WHERE owner_xid = {CURRENT_XID}
    """)
    return cr.fetchone()


def used_by_others(cr, owner_xid):
    """The committed changes and the live reservations of every transaction but ``owner_xid``.

    One statement, so one snapshot: another upload is either unfinished there (its reservation counts, its entries are not
    visible) or finished (the reverse), never both and never neither.
    """
    cr.execute(f"""
        SELECT ((SELECT COALESCE(SUM(bytes), 0) FROM liwan_storage_entry WHERE owner_xid <> %(owner)s)
              + (SELECT COALESCE(SUM(bytes), 0) FROM liwan_storage_reservation
                  WHERE owner_xid <> %(owner)s AND {OWNER_UNFINISHED}))::bigint
    """, {'owner': owner_xid})
    return cr.fetchone()[0]


def reserve(cr, owner_xid, size):
    """Hold ``size`` bytes for the unfinished transaction ``owner_xid`` and delete the reservations of finished ones.

    A reservation never shrinks: a rollback to a savepoint can bring back bytes the transaction had freed.
    """
    cr.execute(f'DELETE FROM liwan_storage_reservation WHERE NOT {OWNER_UNFINISHED}')
    cr.execute("""
        INSERT INTO liwan_storage_reservation AS held (owner_xid, bytes) VALUES (%s, GREATEST(%s, 0))
        ON CONFLICT (owner_xid) DO UPDATE SET bytes = GREATEST(held.bytes, EXCLUDED.bytes)
    """, [owner_xid, size])


def sums(cr):
    """``(ledger, attachments)``: the bytes the entries say and the bytes of every binary attachment, in one snapshot.

    A change and its entry commit together, so the two differ only by drift, whatever other transactions are doing.
    """
    cr.execute("""
        SELECT (SELECT COALESCE(SUM(bytes), 0) FROM liwan_storage_entry)::bigint,
               (SELECT COALESCE(SUM(file_size), 0) FROM ir_attachment WHERE type = 'binary')::bigint
    """)
    return cr.fetchone()


def recount(cr):
    """Record the drift of the ledger from the attachment table; returns the ``(old, new)`` totals."""
    old, new = sums(cr)
    if old != new:
        _logger.info('storage total recounted: %s bytes corrected to %s', old, new)
        record(cr, new - old)
    return old, new


def fold(cr):
    """Replace the committed entries with one row. Only on a cursor from ``ledger_writer``: the deleted rows stay locked."""
    cr.execute("""
        WITH liwan_storage_folded AS (DELETE FROM liwan_storage_entry RETURNING bytes)
        INSERT INTO liwan_storage_entry (owner_xid, bytes) SELECT %s, COALESCE(SUM(bytes), 0) FROM liwan_storage_folded
    """, [NO_OWNER])
