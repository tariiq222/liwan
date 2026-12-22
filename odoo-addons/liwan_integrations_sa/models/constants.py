# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

OWNER = 'liwan_integrations_sa'
FEATURE = 'integrations.enabled'
READ = 'integrations.read'
MANAGE = 'integrations.manage'
# The purpose passed to liwan_core's secret_box: the HKDF info of every secret this service stores.
SECRET_PURPOSE = 'liwan_integrations'
# An access token this close to its deadline is replaced before it is used.
TOKEN_MARGIN = timedelta(minutes=5)
# The first key of the advisory lock that serializes the token refreshes of one connection (the second key is
# the connection id); an arbitrary number no other two-key advisory lock of the product uses.
OAUTH_REFRESH_LOCK = 1279873874
# How long a transaction waits for the refresh advisory lock or for a row another writer holds before it gives up:
# longer than the provider's own timeout (10 s), because the holder of the advisory lock is waiting for the provider.
ROW_LOCK_TIMEOUT = timedelta(seconds=30)
# The signed state of an OAuth attempt lives this long.
STATE_TTL = timedelta(minutes=10)
AUTH_KEYS = 'keys'
AUTH_OAUTH = 'oauth'
AUTH_EXTERNAL = 'external'
AUTH_TYPES = (AUTH_KEYS, AUTH_OAUTH, AUTH_EXTERNAL)
# Integration keys (spec 2026-12-21-integration-keys-and-events-contract.md, sections 8 and 9).
# The auth method of /api/v1/integration/* routes (``models/ir_http.py``) and the identity it runs as.
INTEGRATION_AUTH = 'integration_key'
INTEGRATION_USER = 'liwan_integrations_sa.user_integration_key'
KEY_KINDS = [('secret', 'Secret'), ('publishable', 'Publishable')]
KEY_PREFIXES = {'secret': 'liwan_sk_', 'publishable': 'liwan_pk_'}
# 32 random bytes in base64url are 43 characters; lists show the first 12 of them.
KEY_RANDOM_BYTES = 32
KEY_PREFIX_LENGTH = 12
KEY_RATE_LIMIT_DEFAULT = 60
KEY_RATE_LIMIT_MAX = 600
KEY_ORIGINS_MAX = 20
# A client's per-minute count stops here: one above the largest per-client limit an intake may set (60), enough for a
# route to read "over its limit", so a flood from one address cannot keep writing to its row.
KEY_CLIENT_COUNT_CAP = 61
# At most this many distinct client rows per key per minute; further clients share one overflow row.
KEY_CLIENT_ROWS_MAX = 50
# The key's usage row is written at most once per this interval; rate buckets are one per key (and client) per minute.
KEY_USAGE_INTERVAL = timedelta(minutes=1)
# Rate buckets older than this are deleted by the cron.
KEY_BUCKET_RETENTION = timedelta(hours=24)
