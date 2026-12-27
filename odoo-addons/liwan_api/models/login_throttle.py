# Part of Odoo. See LICENSE file for full copyright and licensing details.
import contextlib
import hashlib
import logging
from datetime import datetime, timedelta

from psycopg2.extensions import TRANSACTION_STATUS_IDLE

from odoo import api, fields, models
from odoo.tools import escape_psql

from .res_users import DEVICE_COOKIE

_logger = logging.getLogger(__name__)

# The first failures are free; each further one is refused until last_failure + delay, doubling up to the cap.
FREE_FAILURES = 5
BASE_DELAY = 30
MAX_DELAY = 900
MAX_DOUBLINGS = 10  # keeps the exponent small; 30 * 2**5 already passes the cap
# On top of that delay, one account admits this many failed attempts per clock window from all origins together.
ACCOUNT_MAX_FAILURES = 50
ACCOUNT_WINDOW = timedelta(hours=1)
# A row idle for a day holds a counter long forgotten, so a failure restarts it and the daily vacuum drops it.
IDLE_ROW_AGE = timedelta(days=1)
NOTICE_PURPOSE = 'login_throttled'
AUDIT_ACTION = 'login_throttled'


def _now():
    return fields.Datetime.now()


def delay_after(failures):
    """How long an account stays closed to one origin after FAILURES consecutive wrong attempts from it."""
    if failures < FREE_FAILURES:
        return timedelta(0)
    doublings = min(failures - FREE_FAILURES, MAX_DOUBLINGS)
    return timedelta(seconds=min(BASE_DELAY * 2 ** doublings, MAX_DELAY))


class LiwanApiLoginThrottle(models.Model):
    """The counters of wrong sign-in attempts of one account: one per origin, and two for all origins together.

    The origin is the account's own remembered device when the request presents one, else the address Odoo sees, so
    that a delay closes the account only to whoever earned it. Known limit: behind the shared guard neither reaches Odoo
    today (``proxy_mode`` is off, so the address is the guard's, and sign-in forwards no ``liwan_device`` cookie), so
    every browser shares one origin per account and anyone's wrong guesses can still delay the holder. For it to hold,
    the edge, the guard and the web login must forward the client address and that cookie to
    ``/web/session/authenticate``, and ``_liwan_origin`` must read the forwarded address. The delay is checked before the
    password and counted after it, so attempts sent in parallel can outrun it.

    Guesses spread over many origins, or sent in parallel, stop at the account cap: a window admits
    ``ACCOUNT_MAX_FAILURES`` attempts to a password check, each taken atomically before the check, and a success gives
    them all back. A second row counts those that did fail, and its reaching the cap is what the owner is told. So
    whoever knows a login can close it until the window ends; a password set from an emailed link opens it at once. A
    remembered device of the account is neither refused nor counted by the cap (owner decision 2026-12-08), which has
    effect only once that cookie reaches Odoo on sign-in. An attempt that cannot be taken because the counter itself
    faulted is refused like a taken-out cap, even with the right password (owner decision 2026-12-09); a fault when
    counting its failure or giving the attempts back afterwards does not change the answer, since the attempt was
    already taken.

    The key is the SHA-256 of the normalized login and the origin a SHA-256 too, so neither is stored, and an unknown
    login gets rows like a known one so the answer never tells them apart. A counter is written on its own cursor and
    committed at once, because the refused sign-in rolls back the request that carries it.
    """
    _name = 'liwan.login.throttle'
    _description = 'Sign-in failure counter'
    # A counter of one login's failures before any session exists, not company data.
    _liwan_scope = 'global'
    _liwan_account_exempt = 'Hashed counters of failed sign-ins, written before any session; they name no account.'

    key = fields.Char(required=True)
    origin = fields.Char(required=True)
    failures = fields.Integer(required=True, default=0)
    last_failure_at = fields.Datetime(required=True)
    notified_at = fields.Datetime()

    _key_origin_unique = models.Constraint('UNIQUE(key, origin)', 'a login has one failure counter per origin')

    @api.model
    def _liwan_elevated(self, cr=None):
        """An elevated environment, on CR when given: the sign-in has no session, so no user could read these rows."""
        return self.env(cr=cr or self.env.cr, su=True)

    @api.model
    def _liwan_login_of(self, user):
        """The login a core call names: a login as it is, a user id through its user."""
        if isinstance(user, int):
            record = self._liwan_elevated()['res.users'].browse(user).exists()
            return record.login if record else f'uid:{user}'
        return user or ''

    @api.model
    def _liwan_key(self, login):
        return hashlib.sha256(login.strip().casefold().encode()).hexdigest()

    @api.model
    def _liwan_origin(self, key, httprequest):
        """``(origin, trusted)``: what the failures of the account KEY are counted against in HTTPREQUEST, and whether
        that is a remembered device of this account, which the account cap does not bind."""
        devices = self.env['liwan.access.service']._liwan_devices()
        device = devices._liwan_usable(httprequest.cookies.get(DEVICE_COOKIE))
        if device and self._liwan_key(device.user_id.login) == key:
            return self._liwan_key(f'device:{device.token_hash}'), True
        return self._liwan_key(f"address:{httprequest.environ['REMOTE_ADDR']}"), False

    @api.model
    def _liwan_account_origins(self):
        """The two reserved origins that count one account from everywhere in the current window: the attempts admitted
        to a password check, and those that failed it.

        Each window has rows of its own, so both counts start again when the window ends.
        """
        window = (_now() - datetime.min) // ACCOUNT_WINDOW
        return self._liwan_key(f'account-attempts:{window}'), self._liwan_key(f'account-failures:{window}')

    @api.model
    def _liwan_state(self, key, origin):
        """``(failures, last_failure_at)`` of KEY from ORIGIN, or None when it has no failures."""
        self.env.cr.execute(
            'SELECT failures, last_failure_at FROM liwan_login_throttle WHERE key = %s AND origin = %s',
            [key, origin],
        )
        return self.env.cr.fetchone()

    @api.model
    def _liwan_delayed(self, state):
        failures, last_failure_at = state or (0, None)
        return bool(failures) and _now() < last_failure_at + delay_after(failures)

    @contextlib.contextmanager
    def _liwan_writer(self, key):
        """A cursor of its own, committed on exit, for writing the counters of the account KEY.

        It reads committed rows, so two writers of one row both count where Odoo's REPEATABLE READ would fail the
        second. The advisory lock then takes the writers of one account in turn and makes nobody else wait.
        """
        with self.env.registry.cursor() as cr:
            # Only a transaction that has not begun can choose its level. A test hands out a savepoint inside its own
            # transaction here, which has no concurrent writer.
            if cr.connection.info.transaction_status == TRANSACTION_STATUS_IDLE:
                cr.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
            cr.execute("SELECT pg_advisory_xact_lock(hashtext('liwan.login.throttle'), hashtext(%s))", [key])
            yield cr

    @api.model
    def _liwan_reserve(self, key):
        """Take one of the account KEY's attempts of this window before its password is looked at; False when all are
        taken. It also returns False when the attempt cannot be taken because the counter faulted (no connection, lock
        timeout): the sign-in fails closed, so that pressure on the database never gives an uncounted guess."""
        attempts, _failures = self._liwan_account_origins()
        try:
            with self._liwan_writer(key) as cr:
                cr.execute(
                    """
                    INSERT INTO liwan_login_throttle AS t (key, origin, failures, last_failure_at)
                    VALUES (%s, %s, 1, %s)
                    ON CONFLICT (key, origin) DO UPDATE
                    SET failures = t.failures + 1, last_failure_at = EXCLUDED.last_failure_at
                    WHERE t.failures < %s
                    RETURNING failures
                    """,
                    [key, attempts, _now(), ACCOUNT_MAX_FAILURES],
                )
                return bool(cr.fetchone())
        except Exception as error:  # noqa: BLE001 - any counter fault refuses the attempt, never lets it through uncounted
            _logger.warning('sign-in attempt not reserved, refused: %s', type(error).__name__)
            return False

    @api.model
    def _liwan_record_failure(self, key, origin, login, trusted):
        """Count one failure of KEY from ORIGIN, and for the account unless the device is TRUSTED; mail and audit when
        a cap is reached.

        One statement counts, so parallel failures of one account are all counted and a counter idle for a day starts
        again at one with its notice re-armed.
        """
        now = _now()
        stale = now - IDLE_ROW_AGE
        _attempts, account = self._liwan_account_origins()
        origins = [origin] if trusted else [origin, account]
        with self._liwan_writer(key) as cr:
            cr.execute(
                """
                INSERT INTO liwan_login_throttle AS t (key, origin, failures, last_failure_at)
                SELECT %s, counted, 1, %s FROM unnest(%s) AS counted
                ON CONFLICT (key, origin) DO UPDATE
                SET failures = CASE WHEN t.last_failure_at <= %s THEN 1 ELSE t.failures + 1 END,
                    notified_at = CASE WHEN t.last_failure_at <= %s THEN NULL ELSE t.notified_at END,
                    last_failure_at = EXCLUDED.last_failure_at
                RETURNING origin, failures
                """,
                [key, now, origins, stale, stale],
            )
            failures = dict(cr.fetchall())
            if failures.get(account, 0) >= ACCOUNT_MAX_FAILURES:
                capped = account
                audit = {'failures': failures[account], 'window_seconds': int(ACCOUNT_WINDOW.total_seconds())}
            elif delay_after(failures[origin]) >= timedelta(seconds=MAX_DELAY):
                capped = origin
                audit = {'failures': failures[origin], 'delay_seconds': MAX_DELAY}
            else:
                return
            try:
                # The claim and the notice commit together: a failed notice leaves the claim open for a later failure.
                with cr.savepoint():
                    self._liwan_claim_and_notify(cr, key, capped, login, audit, now)
            except Exception as error:  # noqa: BLE001 - the notice must not change the answer of the refused sign-in
                _logger.warning('sign-in throttle notice not sent: %s', type(error).__name__)

    @api.model
    def _liwan_claim_and_notify(self, cr, key, origin, login, audit, now):
        # Only the failure that finds the notice unsent sends it, and one account gets one a day however many
        # counters reach a cap.
        cr.execute(
            """
            UPDATE liwan_login_throttle SET notified_at = %s
            WHERE key = %s AND origin = %s AND notified_at IS NULL
              AND NOT EXISTS (SELECT 1 FROM liwan_login_throttle WHERE key = %s AND notified_at > %s)
            RETURNING id
            """,
            [now, key, origin, key, now - IDLE_ROW_AGE],
        )
        if cr.fetchone():
            self._liwan_notify(cr, login, audit)

    @api.model
    def _liwan_notify(self, cr, login, audit):
        """Audit the reached cap with AUDIT and mail the account's owner; nobody is told unless exactly one internal
        account matches.

        The counter key ignores case and padding, so the account is found the same way; a login that matches no
        account or several never gets a notice, rather than a wrong person. A vendor support account is audited and not
        mailed: it has no password to protect.
        """
        env = self._liwan_elevated(cr)
        users = env['res.users']
        user = users.search([('login', '=ilike', escape_psql(login.strip())), ('share', '=', False)], limit=2)
        if len(user) != 1:
            return
        env['liwan.access.audit']._liwan_log(AUDIT_ACTION, user, after=audit, actor=users)
        if not env['liwan.access.service']._liwan_is_vendor_support(user):
            env['liwan.account.mail']._liwan_send_notice(user._liwan_account_address(), user.name, NOTICE_PURPOSE)

    @api.model
    def _liwan_clear(self, key, origins=None):
        """Forget the failures of KEY on its own committed cursor: those counted under ORIGINS after a sign-in, all of
        them after a password was set from a link."""
        with self._liwan_writer(key) as cr:
            if origins:
                cr.execute('DELETE FROM liwan_login_throttle WHERE key = %s AND origin IN %s', [key, tuple(origins)])
            else:
                cr.execute('DELETE FROM liwan_login_throttle WHERE key = %s', [key])

    @api.autovacuum
    def _gc_idle_throttles(self):
        self.search([('last_failure_at', '<', _now() - IDLE_ROW_AGE)]).unlink()


class LiwanApiLoginThrottleAccessService(models.AbstractModel):
    _inherit = 'liwan.access.service'

    @api.model
    def _liwan_use_link(self, link, vals, audit_action):
        """A password chosen from an emailed link opens at once: the failures counted against the old one are dropped."""
        user = super()._liwan_use_link(link, vals, audit_action)
        throttle = self.env['liwan.login.throttle']
        throttle._liwan_clear(throttle._liwan_key(user.login))
        return user
