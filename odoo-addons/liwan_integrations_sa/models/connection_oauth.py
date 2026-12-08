# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The oauth part of a connection: operator app keys, the stored grant and its refresh under an advisory lock."""
import os
from contextlib import closing

from odoo import fields, models
from odoo.tools import SQL

from .constants import OAUTH_REFRESH_LOCK, TOKEN_MARGIN
from .errors import ReconnectRequired
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_integrations_sa import providers
from odoo.addons.liwan_integrations_sa.providers import errors

# The two secrets of a stored grant; a connection missing one has to be connected again.
GRANT_SECRETS = frozenset({'access_token', 'refresh_token'})


class LiwanIntegrationConnectionOAuth(models.Model):
    _inherit = 'liwan.integration.connection'

    def _liwan_oauth_config(self):
        """The operator's app keys of this provider (environment); 422 `integration_not_configured` without them."""
        return self._liwan_oauth_config_of(self.provider)

    def _liwan_oauth_config_of(self, provider):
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
        through the callback has chosen to resume it.
        """
        self.ensure_one()
        self._liwan_store_secrets({'access_token': grant.access_token, 'refresh_token': grant.refresh_token})
        self.write(self._liwan_oauth_values(grant))
        self._liwan_record_state('connected', False, label)

    def _liwan_oauth_fresh(self):
        """The access token, valid for a while: it is refreshed once when it is near its deadline.

        A token still valid in the caller's snapshot is returned as it is. Otherwise the refresh is serialized by
        an advisory lock held on a cursor of its own, so no row lock is held while the provider answers, and its
        outcome is committed whatever the caller's transaction does next. The caller's snapshot cannot see that
        commit, so the caller uses the token this returns, and a caller that writes the connection row afterwards
        in the same transaction gets a serialization failure (a request is retried and then finds the token valid).
        """
        self.ensure_one()
        token = self._liwan_oauth_valid_token()
        if token:
            return token
        # The cursors below read committed rows only, and what they commit replaces what the caller has read.
        self.flush_recordset()
        self.secret_ids.flush_recordset()
        try:
            with closing(self.env.registry.cursor()) as lock_cursor:
                lock_cursor.execute(SQL('SELECT pg_advisory_xact_lock(%s, %s)', OAUTH_REFRESH_LOCK, self.id))
                try:
                    return self._liwan_oauth_refresh()
                finally:
                    # This transaction holds the lock and nothing else, so it ends by a commit whatever the
                    # refresh raised: on the test harness's shared cursor a rollback would also undo what the
                    # cursors opened under it committed.
                    lock_cursor.commit()
        finally:
            self.secret_ids.invalidate_recordset()
            self.invalidate_recordset()

    def _liwan_oauth_valid_token(self):
        """The stored access token when both tokens are stored and its deadline is not near, else None."""
        if not GRANT_SECRETS.issubset(self.secret_ids.mapped('name')):
            return None
        if not self.token_expires_at or self.token_expires_at - TOKEN_MARGIN <= fields.Datetime.now():
            return None
        return self._liwan_secret('access_token')

    def _liwan_oauth_refresh(self):
        """Refresh under the advisory lock and return the access token.

        The committed row is read again first: a caller that waited for the lock finds the token the holder
        stored and never presents the refresh token the provider has already replaced. The provider is called
        with no transaction of this method open.
        """
        with self.env.registry.cursor() as cursor:
            committed = self.with_env(self.env(cr=cursor))
            token = committed._liwan_oauth_valid_token()
            if token:
                return token
            seen_deadline = committed.token_expires_at
            refresh_token = committed._liwan_secret('refresh_token')
            expired = bool(committed.refresh_expires_at and committed.refresh_expires_at <= fields.Datetime.now())
            dead = expired or not GRANT_SECRETS.issubset(committed.secret_ids.mapped('name'))
        if dead:
            self._liwan_reconnect_required()
        config = self._liwan_oauth_config()
        try:
            grant = providers.MODULES[self.provider].refresh_tokens(config, refresh_token)
        except errors.ProviderError as error:
            # A transient failure (rate limit, 5xx, network) is retried by the caller: only a refused
            # authorization means the administrator has to connect the account again.
            if error.retryable:
                raise
            self._liwan_reconnect_required()
        return self._liwan_oauth_store_refreshed(grant, seen_deadline)

    def _liwan_oauth_store_refreshed(self, grant, seen_deadline):
        """Commit a refreshed grant in a transaction of its own and return the access token to use.

        The state is left alone: a disabled connection stays disabled. A row another transaction holds raises
        ``LockError`` instead of waiting.
        """
        with self.env.registry.cursor() as cursor:
            # The caller is an application user with read access only, so the stored grant (the two token
            # secrets and the two deadlines) is written elevated.
            stored = self.with_env(self.env(cr=cursor)).sudo()
            stored.lock_for_update()
            if stored.token_expires_at != seen_deadline:
                # The administrator connected the account again while the provider answered: that grant stands.
                return stored._liwan_secret('access_token')
            stored._liwan_store_secrets({'access_token': grant.access_token, 'refresh_token': grant.refresh_token})
            stored.write({'token_expires_at': grant.expires_at, 'refresh_expires_at': grant.refresh_expires_at})
        return grant.access_token

    def _liwan_reconnect_required(self):
        """Mark the connection so the administrator sees it must be connected again; the caller gets a clear error.

        The marker is committed in a transaction of its own, so it stays when the caller's request fails and rolls
        back. A disabled connection stays disabled, and a marker that is already there is not written again.
        """
        message = self.env._('Connect the %(provider)s account again: its authorization is no longer valid.', provider=self.provider)
        with self.env.registry.cursor() as cursor:
            # Elevated for the same reason as the refresh: the caller only reads the connection.
            marked = self.with_env(self.env(cr=cursor)).sudo()
            if marked.state != 'disabled' and (marked.state, marked.status_message) != ('error', message):
                marked.lock_for_update()
                marked._liwan_record_state('error', message)
        raise ReconnectRequired(message)
