# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

OWNER = 'liwan_integrations_sa'
FEATURE = 'integrations.enabled'
# The sub-feature of the connected websites and of their publishable keys.
SITES_FEATURE = 'integrations.sites'
READ = 'integrations.read'
MANAGE = 'integrations.manage'
# The capability that reads the logs (messages, calls, event deliveries); no built-in role carries it.
LOG_READ = 'integrations.log.read'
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
TURNSTILE_PROVIDER = 'turnstile'
# The registered use of the Turnstile connection: the human check of a public form (models/registry.py).
HUMAN_CHECK_USE = 'turnstile.human_check'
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
# A website and its switched-on components: the bound record of a publishable key and the only source of its scopes.
SITE_MODEL = 'liwan.integration.site'
SITE_COMPONENT_MODEL = 'liwan.integration.site.component'
# The budgets a key's per-minute counters are kept in, apart from each other: reads never spend the writes' budget.
BUDGET_REQUESTS = 'requests'
BUDGET_READS = 'reads'
KEY_BUDGETS = [(BUDGET_REQUESTS, 'Requests'), (BUDGET_READS, 'Reads')]
# A visitor's writes a minute, as a site sets them. The key's own limit of writes is ``rate_limit_per_minute``.
SITE_VISITOR_LIMIT_DEFAULT = 5
SITE_VISITOR_LIMIT_MAX = 60
# At most this many distinct visitor rows per key and minute for writes; further visitors share one overflow row.
SITE_WRITE_VISITOR_ROWS_MAX = 50
# The read budget is the same for every site: a visitor's reads, the key's reads and the visitor rows a minute.
SITE_READ_VISITOR_LIMIT = 120
SITE_READ_KEY_LIMIT = 600
SITE_READ_VISITOR_ROWS_MAX = 200
# The key's usage row is written at most once per this interval; rate buckets are one per key (and client), budget and minute.
KEY_USAGE_INTERVAL = timedelta(minutes=1)
# Rate buckets older than this are deleted by the cron.
KEY_BUCKET_RETENTION = timedelta(hours=24)
# Outbound signed events (spec 2026-12-21-integration-keys-and-events-contract.md, sections 3 to 5).
# `IntegrationEventTypeNameSchema`: two to four dotted lowercase words.
EVENT_TYPE = r'^[a-z][a-z_]*(\.[a-z][a-z_]*){1,3}$'
EVENT_BODY_MAX_BYTES = 256 * 1024
ENDPOINT_STATES = [('active', 'Active'), ('disabled_failing', 'Disabled after repeated failures'), ('disabled', 'Disabled')]
DISPATCH_STATES = [('pending', 'Pending'), ('delivered', 'Delivered'), ('exhausted', 'Exhausted'), ('cancelled', 'Cancelled')]
# The endpoint secret: `whsec_` plus 32 random bytes in base64url (43 characters); it is shown once.
ENDPOINT_SECRET_PREFIX = 'whsec_'
ENDPOINT_SECRET_BYTES = 32
# The previous secret keeps signing a second `v1` this long after a rotation.
SECRET_OVERLAP = timedelta(hours=24)
# The delays after the 1st to the 6th failed automatic attempt, each measured from the attempt before it and lengthened
# by a random 0 to 10 percent; the last attempt runs `RETRY_WINDOW` after the first one, without jitter.
RETRY_DELAYS = (
    timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=30),
    timedelta(hours=2), timedelta(hours=6), timedelta(hours=12),
)
RETRY_JITTER_MAX = 0.10
RETRY_WINDOW = timedelta(hours=24)
# The cron may run a little late: an attempt later than the window plus this is never made (the dispatch is exhausted).
RETRY_WINDOW_GRACE = timedelta(hours=1)
# Events, their dispatches and log rows are kept this long, which is also how long a manual redeliver is allowed.
DELIVERY_RETENTION = timedelta(days=30)
# A claim older than this with no result settles as a failed attempt.
CLAIM_STALE_AFTER = timedelta(minutes=5)
DELIVERY_BATCH = 200
# One cron run makes at most this many attempts per endpoint, so a black-holed endpoint (each attempt waits out the
# full send timeout) cannot use the whole run; the rest stays due and the cron is triggered again.
DELIVERY_ENDPOINT_RUN_CAP = 20
# Recording an attempt is retried on a fresh snapshot this many times when a concurrent commit conflicts with it.
RECORD_TRIES = 3
# What the sender does on the wire.
# One wall-clock budget for a whole attempt (name lookup, connect, TLS, request, answer), not a per-read timeout.
SEND_TIMEOUT_SECONDS = 10
# The share of that budget a name lookup may use; ``getaddrinfo`` has no timeout of its own.
DNS_TIMEOUT_SECONDS = 5
RESPONSE_READ_MAX_BYTES = 64 * 1024
RESPONSE_CHUNK_BYTES = 4096
SIGNATURE_HEADER = 'Liwan-Signature'
WEBHOOK_USER_AGENT = 'LiwanOS-Webhook/1'
