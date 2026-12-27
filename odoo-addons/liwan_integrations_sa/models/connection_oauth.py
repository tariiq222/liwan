# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The oauth part of a connection: operator app keys, the stored grant and its refresh under an advisory lock."""
import os
from contextlib import closing

from psycopg2.errors import LockNotAvailable

from odoo import fields, models, sql_db
from odoo.exceptions import ConcurrencyError
from odoo.tools import SQL, Query

from .constants import OAUTH_REFRESH_LOCK, ROW_LOCK_TIMEOUT, TOKEN_MARGIN
from .errors import ReconnectRequired
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_integrations_sa import providers
from odoo.addons.liwan_integrations_sa.providers import errors

# The two secrets of a stored grant; a connection missing one has to be connected again.
GRANT_SECRETS = frozenset({'access_token', 'refresh_token'})


def _isolated(cursor):
    """Whether ``cursor`` is a real cursor of its own; the test harness hands out a savepoint of the test's transaction."""
    return isinstance(cursor, sql_db.Cursor)


class LiwanIntegrationConnectionOAuth(models.Model):
    _inherit = 'liwan.integration.connection'

    def _liwan_oauth_config(self):
        """The operator's app keys of this provider (environment); 422 `integration_not_configured` without them."""
        return self._liwan_oauth_config_of(self.provider)

    def _liwan_oauth_config_of(self, provider):
        # Every oauth exchange (authorization, token, refresh) starts from these keys.
        self.env['liwan.entitlement.service']._liwan_require_external_comms()
        config = providers.MODULES[provider].app_config(os.environ)
        if config is None:
            code = 'integration_not_configured'
            message = self.env._('The %(provider)s app is not configured.', provider=provider)
            raise LiwanAccessRule(code, message, details={'reason': code, 'provider': provider})
        return config

    def _liwan_oauth_values(self, grant):
        """The scalar columns of one grant: its scopes and both deadlines."""
        return {
            'scopes': ' '.join(sorted(grant.scopes)),
            'token_expires_at': grant.expires_at,
            'refresh_expires_at': grant.refresh_expires_at,
        }

    def _liwan_oauth_store(self, grant, label=None):
        """Store one authorization (tokens encrypted) and mark the account connected.

        This re-enables a disabled connection on purpose: the administrator who connects the account again
        through the callback has chosen to resume it. It takes the refresh lock first, so a refresh in flight
        (which holds it while the provider answers) cannot mark the new grant dead afterwards.
        """
        self.ensure_one()
        self._liwan_oauth_lock(self.env.cr)
        self._liwan_store_secrets({'access_token': grant.access_token, 'refresh_token': grant.refresh_token})
        self.write(self._liwan_oauth_values(grant))
        self._liwan_record_state('connected', False, label)

    def _liwan_oauth_lock(self, cursor):
        """Hold the advisory lock that serializes the refreshes and reconnects of this connection until ``cursor`` ends.

        The wait is bounded by ``ROW_LOCK_TIMEOUT`` (``LockNotAvailable``, which the request retry answers), and the same
        timeout stays on the transaction for the row locks it takes afterwards.
        """
        cursor.execute(SQL('SET LOCAL lock_timeout = %s', int(ROW_LOCK_TIMEOUT.total_seconds() * 1000)))
        cursor.execute(SQL('SELECT pg_advisory_xact_lock(%s, %s)', OAUTH_REFRESH_LOCK, self.id))

    def _liwan_oauth_fresh(self, recheck_marked=False):
        """The access token, valid for a while: it is refreshed once when it is near its deadline.

        A token still valid in the caller's snapshot is returned as it is. Otherwise the refresh runs on a cursor of
        its own that holds the advisory lock of this connection and nothing else while the provider answers, and
        its outcome is committed whatever the caller's transaction does next. That cursor is READ COMMITTED (Odoo
        cursors are REPEATABLE READ): it reads what a holder of the lock committed and writes on top of it.
        The caller's snapshot cannot see that commit, so the caller uses the token this returns, and a caller
        that writes the connection row afterwards in the same transaction gets a serialization failure, which the
        request retry answers (the retry finds the token valid). A row that another transaction holds locked
        (the caller's own flushed writes, savepoint writes included) is refused before the provider is called:
        the refresh could not store the grant it was issued.

        A connection marked as needing a new authorization is not sent to the provider again by an automatic caller
        (a cron, a webhook, a send). The administrator's test passes ``recheck_marked`` to ask the provider again.
        """
        self.ensure_one()
        token = self._liwan_oauth_valid_token()
        if token:
            return token
        try:
            with closing(self.env.registry.cursor()) as cursor:
                if _isolated(cursor):
                    cursor.execute(SQL('SET TRANSACTION ISOLATION LEVEL READ COMMITTED'))
                else:
                    # The harness's shared cursor reads what the caller has flushed.
                    self.flush_recordset()
                    self.secret_ids.flush_recordset()
                self._liwan_oauth_lock(cursor)
                try:
                    return self._liwan_oauth_refresh(cursor, recheck_marked)
                finally:
                    # This transaction holds the lock and what the refresh wrote, so it ends by a commit whatever
                    # the refresh raised: on the test harness's shared cursor a rollback would also undo what the
                    # cursors opened under it committed.
                    cursor.commit()
        finally:
            self.secret_ids.invalidate_recordset()
            self.invalidate_recordset()

    def _liwan_require_unlocked(self):
        """Refuse a row that another transaction holds locked, with a retryable error, before the provider is called.

        The refresh stores the grant under a row lock on its own cursor (``self.env.cr``). A row the caller itself wrote
        (a write inside a savepoint included) or another writer holds stays locked until that transaction ends, so the
        store would wait for it, time out and lose the grant the provider issued. The probe takes the lock without
        waiting inside a savepoint that is always rolled back, which releases the lock again. Nothing has been sent
        to the provider yet, so the request retry runs again with the row as it was committed.
        """
        try:
            with closing(self.env.cr.savepoint(flush=False)):
                self._liwan_lock_row(nowait=True)
        except LockNotAvailable:
            raise ConcurrencyError(f'The {self.provider} connection is locked by a transaction before its token refresh.') from None

    def _liwan_lock_row(self, nowait=False):
        """Lock this row ``FOR NO KEY UPDATE``; false when the row no longer exists.

        Odoo 19's ``lock_for_update`` skips a locked row and raises (``SKIP LOCKED``), which would drop a grant the
        provider has already issued; it has no waiting variant, so the same query is built with the ORM's ``Query``
        and the lock clause is appended here. ``NO KEY UPDATE`` conflicts with another writer but not with the
        ``FOR KEY SHARE`` lock of a row that references the connection. It waits for another writer until
        ``ROW_LOCK_TIMEOUT`` (set by ``_liwan_oauth_lock``) and then raises ``LockNotAvailable``; with ``nowait`` it
        raises at once instead of waiting.
        """
        query = Query(self.env, self._table, self._table_sql)
        query.add_where(SQL('%s = %s', SQL.identifier(self._table, 'id'), self.id))
        return bool(self.env.execute_query(SQL('%s FOR NO KEY UPDATE%s', query.select(), SQL(' NOWAIT') if nowait else SQL(''))))

    def _liwan_oauth_valid_token(self):
        """The stored access token when both tokens are stored and its deadline is not near, else None."""
        if not GRANT_SECRETS.issubset(self.secret_ids.mapped('name')):
            return None
        if not self.token_expires_at or self.token_expires_at - TOKEN_MARGIN <= fields.Datetime.now():
            return None
        return self._liwan_secret('access_token')

    def _liwan_reconnect_message(self):
        return self.env._('Connect the %(provider)s account again: its authorization is no longer valid.', provider=self.provider)

    def _liwan_oauth_refresh(self, cursor, recheck_marked):
        """Refresh under the advisory lock, on the cursor that holds it, and return the access token.

        The committed row is read again first: a caller that waited for the lock finds the token the holder
        stored and never presents the refresh token the provider has already replaced. A connection already
        marked as needing a new authorization (state ``error`` with no valid token) is not sent to the provider
        again, unless ``recheck_marked`` is set. A caller that has itself written the row is refused only when
        the provider would have to be called.
        """
        committed = self.with_env(self.env(cr=cursor))
        token = committed._liwan_oauth_valid_token()
        if token:
            return token
        seen_deadline = committed.token_expires_at
        if committed.state == 'error' and not recheck_marked:
            raise ReconnectRequired(committed._liwan_reconnect_message())
        refresh_token = committed._liwan_secret('refresh_token')
        expired = bool(committed.refresh_expires_at and committed.refresh_expires_at <= fields.Datetime.now())
        if expired or not GRANT_SECRETS.issubset(committed.secret_ids.mapped('name')):
            committed._liwan_reconnect_required(seen_deadline)
        config = self._liwan_oauth_config()
        if _isolated(cursor):
            committed._liwan_require_unlocked()
        try:
            grant = providers.MODULES[self.provider].refresh_tokens(config, refresh_token)
        except errors.ProviderError as error:
            # A transient failure (rate limit, 5xx, network) is retried by the caller: only a refused
            # authorization means the administrator has to connect the account again.
            if error.retryable:
                raise
            committed._liwan_reconnect_required(seen_deadline)
        return committed._liwan_oauth_store_refreshed(grant, seen_deadline)

    def _liwan_oauth_store_refreshed(self, grant, seen_deadline):
        """Store a refreshed grant on this cursor (the caller commits it) and return the access token to use.

        The state is left alone: a disabled connection stays disabled. The row is locked with a wait, so a
        concurrent writer delays the store instead of making it lose the grant.
        """
        # The caller is an application user with read access only, so the stored grant (the two token
        # secrets and the two deadlines) is written elevated.
        stored = self.sudo()
        if not stored._liwan_lock_row():
            return grant.access_token
        stored.env.invalidate_all()
        if stored.token_expires_at != seen_deadline:
            # The administrator connected the account again while the provider answered: that grant stands.
            return stored._liwan_secret('access_token')
        stored._liwan_store_secrets({'access_token': grant.access_token, 'refresh_token': grant.refresh_token})
        stored.write({'token_expires_at': grant.expires_at, 'refresh_expires_at': grant.refresh_expires_at})
        return grant.access_token

    def _liwan_reconnect_required(self, seen_deadline):
        """Mark the connection so the administrator sees it must be connected again; the caller gets a clear error.

        The marker is written on the refresh's cursor, so it stays when the caller's request fails and rolls back.
        A disabled connection stays disabled, one already in ``error`` is not written again, and a connection
        whose grant changed since ``seen_deadline`` (it was connected again) is left as it is. The marker never
        waits: a row another writer holds (the caller itself, when it has written the row) is left unmarked and the
        caller still gets the error.
        """
        # Elevated for the same reason as the refresh: the caller only reads the connection.
        marked = self.sudo()
        if marked._liwan_markable():
            try:
                with marked.env.cr.savepoint(flush=False):
                    locked = marked._liwan_lock_row(nowait=True)
            except LockNotAvailable:
                locked = False
            if locked:
                marked.env.invalidate_all()
                if marked.token_expires_at == seen_deadline and marked._liwan_markable():
                    marked._liwan_record_state('error', self._liwan_reconnect_message())
        raise ReconnectRequired(self._liwan_reconnect_message())

    def _liwan_markable(self):
        """Whether this connection is neither disabled nor already marked as needing a new authorization."""
        return self.state not in ('disabled', 'error')
