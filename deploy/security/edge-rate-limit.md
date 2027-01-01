# Edge rate limit

The customer edge is `deploy/stack/Caddyfile` in front of the guard, served by the image built from
`deploy/proxy/Dockerfile`. Official `caddy:2` does not include `rate_limit`;
the image overlays one `xcaddy` build with
[`github.com/mholt/caddy-ratelimit`](https://github.com/mholt/caddy-ratelimit)
onto the official Caddy runtime.

## Zones

The edge keys all zones on `{client_ip}` (the socket peer unless a trusted outer edge is configured, see "Shared edge
behind an outer edge") and uses a one-minute sliding window, except `liwan_api_session`, whose window is 15 seconds. It
does not trust browser `Forwarded` or
`X-Forwarded-For`, nor trust every private network as an upstream proxy. A request matches at most one zone, except the
calls of `liwan_public_site` and `liwan_demo`, which also count in `liwan_web`.

One client is one IPv4 address or one IPv6 `/64`: every zone sets `ipv6_prefix 64`, so all addresses of a `/64` share one
budget and one key in edge memory. See "The pinned module" for the version this needs.

Known limits of the `/64` key:

- A client that holds a block wider than a `/64` has one budget per `/64` in it: 256 for a `/56`, 65,536 for a `/48`. The
  grouping stops rotation inside a `/64`, not across them, the same way an IPv4 limit does not stop a client that holds
  many addresses.
- Clients that share one `/64` share one budget, for example customers of a host that assigns single addresses from a
  shared `/64`.
- An IPv4-mapped IPv6 address (`::ffff:a.b.c.d`) is counted per address, separately from the plain IPv4 form of the same
  address. A client cannot choose the form: the outer edge writes the address.
- Addresses of the NAT64 prefix `64:ff9b::/96` fall in one `/64` and share one budget. This matters only if a NAT64
  translator sits in front of the edge; none does.

| Zone | Paths | Events / minute | Why |
| --- | --- | --- | --- |
| `liwan_auth` | `/api/auth/*`, `/api/v1/auth/*`, `/web/session/*` except `get_session_info`, and `/web/login` | 20 total | credential attempts across Nuxt and Odoo |
| `liwan_provider_hook` | `/api/v1/inbox/hooks/*` (Meta and TikTok deliveries) | 1200 | a provider's burst after an outage must not be refused with 429 |
| `liwan_account` | `/api/v1/public/account/*` (forgot password, token check, reset, accept link) | 20 | anonymous reset-mail flooding across many accounts |
| `liwan_integration` | `/api/v1/integration/*` (the integration API, singular; `/api/v1/integrations/` is the session settings API) | 600 | integration keys from servers and from browsers on other origins; a coarse outer bound, see below |
| `liwan_api` | other `/api/v1/*` without the session cookie; `/api/v1/public/*`, `/api/v1/branding` and `/api/v1/admin/tenant-export/*` with or without it, except `/api/v1/public/account/*`, `/api/v1/public/appointments/*` and `/api/v1/public/queue/pairing` | 300 | anonymous API calls and the paths that never pass the web server's session check |
| `liwan_api_session` | other `/api/v1/*` with the session cookie | 750 per 15 seconds (3,000 a minute) | an office of signed-in staff behind one address, see "The two `/api/v1` budgets" |
| `liwan_public_appointments_ip` | `/api/v1/public/appointments/*` | 60 | an invited requester's token routes (no session) |
| `liwan_queue_pairing` | `/api/v1/public/queue/pairing`, with or without a final slash (not `/pairing/status`) | 4 | an unpaired queue screen asking for a code; see below |
| `liwan_odoo_image` | `/web/image/*`, `/web/binary/company_logo` | 1200 | avatar grids must not starve the other Odoo paths |
| `liwan_odoo` | other Odoo paths, including `/web/session/get_session_info` and `/web/health` | 600 | Odoo web client, assets, reports |
| `liwan_public_site` | `/api/commercial/public/*` (the site's contact form, the widget settings) | 30 | anonymous forms on the common host |
| `liwan_demo` | `/api/commercial/demo/*` | 30 | the site's demo form and its waiting page, and the entry and quote request inside a demo; see below |
| `liwan_websocket` | `/websocket` | 120 | bus upgrades and reconnects; the guard admits only a signed-in session's `GET` upgrade |
| `liwan_web` | Nuxt responses, not the built assets (`/_nuxt/*`, `/_i18n/*`, `/fonts/*`, `/favicon.ico`, `/robots.txt`), which match no zone | 600 | customer UI |
| `liwan_tiktok` | `/tiktok/*` on the TikTok relay host | 1200 | TikTok's own servers, for every tenant together |

A delivery the TikTok relay forwards reaches Odoo through a tenant host like any other hook, so it draws from the
`liwan_provider_hook` zone too. There is one edge for every environment: a dedicated customer is an environment with one
pool and one tenant behind this same guarded edge.

The 600 of `liwan_integration` sits above the largest per-key limit (`rate_limit_per_minute`, up to 600 a minute), so a
server integration behind one address is never refused here before Odoo has applied its own per-key budget. The per-client
limit that matters (5 a minute for a publishable key, one preflight and one POST per submission) is enforced in Odoo. A
separate zone also stops a flood of anonymous browser traffic from sharing, and starving, the `/api/v1` budgets that the
staff behind the same NAT draw from. The edge neither strips nor adds `Authorization`, `Origin` or any
CORS header on this path. The guard passes only a single well-formed bearer (a malformed or repeated `Authorization`
header is dropped) and never a cookie, and Odoo's `Access-Control-*`, `Vary` and `Retry-After` reply headers pass through
it. The edge also answers 403 to a `Connection` header that nominates an `X-Liwan-*` name, because the proxy would drop the
address the edge sets, and the guard refuses a namespace request that reaches it from a browser without that address.

The 30 of `liwan_demo` assumes the site polls `status` at most once every 5 seconds (12 a minute per visitor), so two
visitors behind one address stay under it. The budgets that decide a demo (the form, the code, the mail, the number of live
demos) are the control plane's. The edge writes `X-Liwan-Client-Ip` on every one of these paths and the guard decides which host
serves which: the public calls on the common host, `enter` and `quote` on a demo host.

The 4 of `liwan_queue_pairing` protects pairing, not Odoo. The caller has no secret yet and Odoo gets no client address on this path,
so only the edge can tell one caller from another. A tenant gives out 30 codes a minute and keeps 50 waiting for 10 minutes each,
the newest pushing out the oldest: at 4 a minute one address can neither use up the 30 nor push a waiting screen out before its
code expires (40 requests in 10 minutes). Eight addresses together can use up the 30. The screens of one branch usually share an
address, so the zone also bounds how fast a branch can pair new ones: a fifth in the same minute waits.

These are abuse boundaries, not billing quotas.

### The two `/api/v1` budgets

An office shares one address, and 300 calls a minute serve about 7 agents at work. Calls that carry the session cookie
therefore draw from a budget of their own.

This is budget routing, not access control. The edge has no key to verify the sealed cookie, so it only sees that the
request carries a cookie of that name, and the client chooses its zone by sending one or not. One address can
therefore reach `/api/v1` at up to 300 + 3,000 = 3,300 calls a minute over the two zones. Whether a session is real is
decided behind the edge, by the guard and Odoo.

A request carries the session cookie when any `Cookie` line holds a cookie named exactly `__Host-session_id` (the name the
guard reads, case-sensitive) with at least one character of value. Both zones test this with the same Caddyfile snippet,
`session_cookie`, and `liwan_api` negates it, so a request is never in both and never escapes both.

| Request to an ordinary `/api/v1` path | Zone |
| --- | --- |
| no `Cookie` header | `liwan_api` |
| `__Host-session_id=<value>`, alone or among other cookies | `liwan_api_session` |
| two `Cookie` lines, the session cookie on either one | `liwan_api_session` |
| an empty value (`__Host-session_id=`) | `liwan_api` |
| the unprefixed `session_id=<value>`, which the guard drops | `liwan_api` |
| a name that only ends with, starts with or contains it (`x__Host-session_id=<value>`) | `liwan_api` |
| the cookie on `/api/v1/public/*` or `/api/v1/branding` | `liwan_api`, or the public path's own zone |
| the cookie on `/api/v1/admin/tenant-export/<id>/download` | `liwan_api` |

The public and branding paths stay in the 300 whatever they carry, because the web server forwards them without a cookie and
asks no session for them: the cookie would otherwise buy the larger budget on paths that never check it.

The export file (`/api/v1/admin/tenant-export/<id>/download`) stays in the 300 for a related reason. It is the one `/api/v1` path the
guard sends straight to Odoo, so neither the session check nor the budgets of the web server described below apply to it. The rule for
`liwan_api_session` is that nothing in it reaches Odoo without that check. The other paths that skip it (`/api/v1/auth/*`,
`/api/v1/public/*`, `/api/v1/branding`, `/api/v1/inbox/hooks/*` and `/api/v1/integration/*`) have zones of their own or stay in the 300.
A new route that skips the check must be excluded from this zone too.

A forged, expired or other tenant's cookie on a signed-in path gets the larger edge budget and nothing else. The guard
verifies the cookie's signature, tenant and expiry before it forwards, answers 403 and writes one audit line, so the
request reaches neither Nuxt nor Odoo. What a forger can spend is the guard's signature check and audit line, 3,000 times a
minute for each address, and the edge's memory for the zone, about 23 KB for each address that fills it.

Behind the shared stack's guard, a caller who never signed in gets no session cookie from Odoo's replies: not from the
sign-in logo, the auth routes or sign-out. Odoo opens a session for anonymous callers too, and the guard drops it unless
the request carried a cookie that passes its check, or is the web server's own `POST /web/session/authenticate`. The
only requests without a cookie that are answered with one are `POST /api/auth/login` with the right password and, by
design, demo entry (`POST /api/commercial/demo/enter`), which its one-time link and the demo admission bound. A sealed
cookie keeps passing the guard until it expires (eight hours without use and, renewed by use, seven days after the sign-in;
24 hours on a demo), even after its Odoo session ended. The
web server still has to ask Odoo whether that session is signed in, and what bounds those questions is the check budget
of the client address in the web server, described below. Odoo may set the cookie again on such a request (the bus
handshake always does), and the guard seals that one too, for a new eight hours
within the same seven days.

The numbers come from measurement M1 (2026-12-25/26, a real browser on eleven staff pages, one account with many roles, no
incoming live traffic):

| Number | Source |
| --- | --- |
| about 7 agents on 300 a minute | M1: 42 `/api/v1` calls for each agent in an active minute (6 of polling, plus 4 page changes of 9 calls); 300 / 42 |
| 3,000 a minute | 50 agents working at once at 60 calls a minute each; M1 gives 60 at 6 page changes a minute. At the 42 of 4 page changes it holds about 70 agents |
| 750 at once | M1 bursts of 50 agents: every tab regains focus, 50 x 13.2 = 660; every open conversation reconnects, 50 x 11 = 550. One sign-in is 43 calls |
| 15 seconds | a refused browser waits seconds, not a minute, and the module stores one timestamp for each event, so 3,000 over a minute would take about four times the memory |
| 300 a minute | unchanged; a first sign-in makes 6 branding calls (M1) and the signed-in calls no longer draw from it |

The bound supports an office of 50 agents working at once. It does not cover 50 full loads of the home page inside the same 15
seconds (M1: 30 calls each, 1,500). Above the bound the busiest 15-second windows answer 429 to everyone behind that
address: a page's reads are asked once more by the app, a save is not repeated and shows its error, and calls are admitted
again as the window slides. A larger office needs a larger `events` in `liwan_api_session` (`events` = agents x 15), which also
raises the ceiling and the memory above. First sign-ins are bounded separately by the 20 of `liwan_auth`.

The web server adds a budget for each session behind the edge: a token bucket of 300 calls at once, refilled at 5 a
second, for every verified session. It is charged in the web server, after the session has been verified, and only for a
request that arrived on a real socket: a call the web server makes to itself while rendering a page is not charged, and a
forged cookie never passes verification, so it creates no bucket. It exists because the edge counts an address, not a
session, so without it one session could take the whole 3,000 of its office. A refused client gets 429 with the code
`rate_limited` and `Retry-After: 1`; the app shows its "too many requests" text, asks a read once more and does not repeat
a save.

Before that, the web server charges each session check (a question to Odoo whether a session is signed in) to the client address the
edge set: 60 checks at once, refilled at 3 a second. The paths that pass this check are `/api/v1` (except the paths listed below),
`/api/commercial/v1/*`, the quote request inside a demo (`/api/commercial/demo/quote`), `/api/feedback`, `/api/ai/*` and
`/api/me/profile`. Over all of them together, one address cannot start more checks than that, whatever cookies, tenants or paths it
presents, and the calls a page makes while the web server renders it count too. They share the budget, the queue of checks and the
45-second memory (`apiSessionAdmission.ts`), and each still sends its own calls to Odoo after the check, so a right that was removed is refused at
once. An IPv6 address counts by its `/64`. A session verified in the last 45 seconds is not checked again and pays
nothing, so about 135 active sessions fit behind one address (3 a second for 45 seconds). A refused client gets the same answer as
above, 429 `rate_limited` with `Retry-After: 1`, and the call never reaches Odoo.

Outside that bound are these paths of the web server, which reach Odoo without the check. The edge zones bound them for each address:

- The sign-in steps, under `/api/auth/*` and at `/api/v1/auth/{channels,code,verify,device}`: their caller has not finished signing
  in, so a check would refuse everyone. They draw from the 20 a minute of `liwan_auth`.
- Sign-out (`POST /api/auth/logout`) and the removal of remembered browsers (`DELETE /api/auth/device`). Odoo answers both for a
  signed-in user only, but the web server does not check the session first, so one address can add these questions to the checks
  above, up to the same 20 a minute.
- Demo entry (`POST /api/commercial/demo/enter`), which signs the visitor in with two calls to Odoo and forwards no cookie of the
  browser. Only a valid one-time link gets that far, and the 30 a minute of `liwan_demo` bounds the attempts.
- The payment gateway callbacks (`/payment/<code>/webhook` and `/payment/<code>/return`), forwarded without a cookie to Odoo's
  `/api/v1/public/payments/hooks/*`. The edge sees the `/payment/*` path, so they draw from the 600 a minute of `liwan_web`.
- The other paths forwarded without a cookie, which ask Odoo about no session: `/api/v1/public/*` and `/api/v1/branding` (the 300 of
  `liwan_api`, the 20 of `liwan_account`, the 60 of `liwan_public_appointments_ip` or the 4 of `liwan_queue_pairing`), `/api/v1/inbox/hooks/*` (the 1200 of
  `liwan_provider_hook`) and `/api/v1/integration/*` (the 600 of `liwan_integration`).

Known limits of the check budget:

- Many addresses together can still fill the queue on a server that runs one check at a time. Ten addresses at 5 requests a second
  each, with a check of 200 ms, refused 19 of 31 cold sessions of another address in the wire test, and none with four checks at a time.
- A check is not charged when no trusted hop sent the address: a new guard behind an edge that does not send it yet, or page
  rendering in a dedicated deployment without a release boundary. Tenants still take turns in the queue.

`NUXT_SESSION_BUDGET_PER_MINUTE` can only raise the budget of a session (default and minimum 300, maximum 60000). It exists for test
stacks that run without an edge. A deployed stack cannot receive it: `deploy/stack/compose.yml` does not pass it to any
container, and `deploy/stack/render.py` refuses an env file that names it.

Known limit: that budget belongs to a session, not to a person, so a user who signs in several times holds several
budgets. The edge's 3,000 for the address still bounds them together.

### Vendor console host

The vendor console has its own host (`ADMIN_DOMAIN`), its own edge block (`deploy/vendor-admin/Caddyfile.snippet`)
and its own budgets, keyed on `{client_ip}` because that host is served by the shared edge behind an outer edge:

| Zone | Paths | Events / minute | Why |
| --- | --- | --- | --- |
| `liwan_admin` | everything the console serves | 600 | documents, API answers and the console's build assets; the customer UI's own `liwan_web` zone allows the same 600 for the same traffic |
| `liwan_admin_auth` | `/api/auth/*`, `/api/vendor/v1/admin/auth/*` | 20 | credential attempts, as on the customer edge |

A request is counted in every zone whose matcher accepts it, so a sign-in draws from both budgets; the 20 is the
tighter one and is what refuses a credential flood. A measured cold sign-in took 121 requests: 89 for the sign-in
page (84 build files, most of them prefetch hints for other pages) and 32 for the first page after it, 22 of them
files fetched seconds earlier that the browser could not keep. The 121st was refused at 120. Storing the assets
removes those re-downloads; the sign-in page itself still needs 89, and 600 leaves a margin for a second tab.

The console's build assets are the only responses its edge lets a browser store (`private, max-age=31536000,
immutable` for `/_nuxt/*` except `/_nuxt/builds/*`): their names carry the content hash and change with every
release, and the document that names them stays `no-store`. Everything else the console serves is `no-store`.

### Platform host

The Liwan instance calls the control plane through a host of its own (`CONTROL_PLATFORM_DOMAIN`,
`deploy/control-plane/Caddyfile.platform.snippet`), open only to the addresses in `LIWAN_PLATFORM_ALLOW`:

| Zone | Paths | Events / minute | Why |
| --- | --- | --- | --- |
| `liwan_platform` | every request from a listed address | 1200 | signed events and platform API calls, all from one address |

An unlisted address is answered 404 before this zone, so it can neither spend the budget nor learn that the host exists. The one
listed address carries two flows, so the budget holds both. The platform center makes a few calls for each page a staff member
opens. The events are the larger flow: the sender posts them one after another (at most 20 for each endpoint in a run, and the
next run starts at once), so an outage of the control plane ends in a backlog sent as fast as the answers come. 1200 a minute is
one call every 50 ms, more than that sender should reach with a new connection for each event, and the same budget as the other hook
zones for the same reason. A refused event is not lost: 429 counts as a failed attempt and is retried after a minute, within 24
hours. The bound still stops a runaway caller; the signature, not this limit, protects the API from a forged one.

## The pinned module

`deploy/proxy/Dockerfile` pins `caddy-ratelimit` to `v0.1.1-0.20260612195517-5625512f24f6`, which is commit
`5625512f24f6f59d6f64fb3aafe5eecff0b286db` of `master` (2026-06-12). It is an untagged commit because upstream has no tag after
v0.1.0, and v0.1.0 has no `ipv6_prefix`: it accepted the option, like any other it did not know, and ignored it, so each IPv6
address had a budget of its own. The owner approved this version on 2026-12-26. Move to a tag when upstream publishes one that
contains the commit.

- An unknown option in a zone or in the `rate_limit` block now fails `caddy adapt`, so a misspelled option stops the validation
  below and the proxy does not start with it.
- Every `rate_limit` block sets `disable_metrics`. This version records Prometheus metrics by default, among them series labelled
  with the zone and the client address that are never removed, so edge memory would grow with every address ever seen (200
  addresses made 2,600 series). A new block needs the option too; the tests refuse one without it.

Publishing an IPv6 address (`AAAA` record) for the tenant domains is a separate owner decision. It becomes available only after
this version is merged and released, because with v0.1.0 every IPv6 address had a budget of its own. The decision should
weigh the "Known limits of the `/64` key" listed under "Zones". The pin itself changes no DNS.

## Authentication client identity

Odoo behind the guard keeps `proxy_mode=False` and sees the guard's address: the edge and the guard answer 403 to a client
that sends an internal routing header (`X-Liwan-Client-Ip`, `x-odoo-*`). Client `X-Forwarded-*` and
`Forwarded` are removed silently on the hop to the guard, as a trusted outer edge's own are (owner decision 2026-12-08:
corporate TLS-inspection proxies add them, so refusing would lock those users out). The edge writes the client address in
`X-Liwan-Client-Ip` on every request to the guard, for tenant and restore hosts alike, after it has refused a client's own copy. The
guard passes it to the web server on every tenant request, and on the common host only on the routes that take an address. The web
server keys the session check budget above on it, in memory, and never logs it. Odoo receives it on two calls of the trusted hop
only. One is the password step of a sign-in, exactly `POST /web/session/authenticate`, together with the session pair and the
remembered device's `liwan_device` pair. The other is the integration API (`/api/v1/integration/*`): the guard forwards it to
Nuxt and from there to Odoo, together with the bearer key (one single-valued `Authorization` header of a plain bearer shape) and
never a cookie; any other `/api/v1/*` path still loses `Authorization` and gives Odoo no address. A request whose raw target
names the namespace but is not exactly `/api/v1/integration/<more>` (other case, encoded or doubled slash or dot, `.` or `..`
segment, backslash, `#`, control character) is refused with 403 and forwards nothing. Two limits in Odoo tell clients apart by
`X-Liwan-Client-Ip`: the integration API's per-client limit and the sign-in delay below. Guessing of one account is limited in
the tenant database (`liwan.login.throttle`, `odoo-addons/liwan_api/models/login_throttle.py`): a growing delay per account and
origin (the remembered device, else the address in that header, an IPv6 one by its `/64`), which a burst of parallel attempts
can outrun, and a cap of 50 failed attempts per account per clock hour across all origins, taken before the password is checked,
which closes the account until the hour ends. A remembered device of the account is exempt from that cap, not from the delay.
Wrong guesses from one address therefore delay neither the holder at another address nor the holder's remembered device. A
sign-in that arrives without the header counts against the guard's own address, one origin for all such clients. The per-address
request budget lives only at this edge. Only Caddy may publish ports; do not trust a browser-supplied private header. Clients
behind the same NAT legitimately share one IP budget. An additional proxy in front of the edge requires the trust configuration
below; otherwise its socket address becomes the common budget key.

## Shared edge behind an outer edge

`deploy/stack/Caddyfile` keys every zone on `{client_ip}`. Caddy computes it from the global `servers` block:

| Setting | Value | Effect |
| --- | --- | --- |
| `trusted_proxies static` | `LIWAN_TRUSTED_PROXIES` | The peers whose `X-Forwarded-For` is believed. Default `192.0.2.1/32` (TEST-NET-1, reserved, never a real peer): trusts nothing, so `{client_ip}` is the socket peer and no header changes it. |
| `trusted_proxies_strict` | on | The header is read right to left and trusted hops are skipped, so the first address that is not a trusted proxy is the client. Without it Caddy takes the leftmost value, which the client chooses. |
| `client_ip_headers` | `X-Forwarded-For` | The only header consulted. `Forwarded` and `X-Real-IP` are ignored. |

Staging and production sit behind the Openship edge on their own hosts, which terminates TLS and forwards over HTTP to `127.0.0.1:18080`. That edge
appends the address it saw to the header (`$proxy_add_x_forwarded_for`), so a client that sends its own value arrives as
`<claimed>, <real>`. A connection to a port published on loopback reaches the container from the gateway of the
network it is on, not from `127.0.0.1`; the `edge` network has a pinned subnet (`172.29.50.0/24`, gateway
`172.29.50.1`) so `LIWAN_TRUSTED_PROXIES=172.29.50.1/32` names exactly the host's edge. Any other peer is not trusted, and
its header is ignored.

The condition behind this: any process on the host that can open `127.0.0.1:18080` (or the container's address) arrives
as that gateway and could send a forged `X-Forwarded-For`. On those hosts only root and the administrative user can; the
runner users (uids 1001 and 1002) are blocked by the nft table `inet liwan_runner_guard`, which drops loopback and
`172.16.0.0/12` for them, and no container other than the Openship edge uses the host network. Check both on
bring-up (runbook row A8.4b) and again whenever a runner, a host-network container or a host service is added. A connection from a container on another network is not on this path.

What follows from it:

- Direct traffic (production today, a local acceptance stack) sets nothing and behaves as before.
- The restore site matches `client_ip`, not `remote_ip`. Behind the edge the socket peer is the gateway, which a
  `remote_ip` allowlist would treat as one private client; `client_ip` matches the real one. An empty
  `LIWAN_RESTORE_ALLOW` still answers 404 for every restore host. Restore is disabled on staging: it leaves the
  allowlist empty, so the restore site answers 404 to everyone. Its address and the TikTok relay's carry
  `LIWAN_SITE_SCHEME=http://` there, so they sit on :80 with the tenant sites and the 404 is really served; without the
  prefix they would sit on :443, which the edge never reaches.
- Caddy serves a request that carries `X-Forwarded-For`, `X-Forwarded-Host`, `X-Forwarded-Proto` or `Forwarded` from a peer
  outside `LIWAN_TRUSTED_PROXIES` (owner decision 2026-12-08): the headers are ignored for `{client_ip}` and deleted on the hop
  to the guard, as the trusted edge's own are. The 403 stays for `X-Liwan-*` internal headers, and the edge names the client to the guard only through `X-Liwan-Client-Ip`, on every request.
- If Cloudflare proxying is ever turned on in front of the edge, the edge rewrites the peer from `CF-Connecting-IP` for
  Cloudflare addresses only; the chain stays safe.
- Odoo behind the guard still sees the guard's address as the peer (`proxy_mode=False`), as before.

`deploy/test_edge_rate_limit.py` runs the real Caddy in a container for these cases: the default trusts nothing; a
client-sent `X-Forwarded-For` (one or several values, with and without trusted hops) never changes `{client_ip}`
behind a trusted edge; the guard receives the connection's address on every kind of request, a websocket upgrade included, and a
client-sent one is refused before any budget is spent; the two `/api/v1` budgets are refused at their own limits, are spent
separately and classify every cookie form above as stated; the export file spends the 300 with the cookie; every zone of the
stack Caddyfile and of the commercial snippets shares a budget inside an IPv6 `/64`, keeps two `/64`s and two IPv4 neighbours
apart; an unknown option fails the adaptation; no metric names a client address; and the restore route stays closed (404) for a client outside the allowlist, for a claimed
allowlisted address, for `private_ranges` through the gateway and for an empty list.

## Failure behavior

A rejected request gets HTTP 429 and `Retry-After` from the rate-limit module.
The limit runs before `reverse_proxy`, so rejected traffic does not reach Odoo
or Nuxt.

While the pool's maintenance marker exists, the maintenance `503` gate answers before any
rate-limit zone is evaluated ([release/README.md](../release/README.md), "The fence during a release").

## Verification

Before using the template, build and validate the pinned module image:

```sh
docker build -f deploy/proxy/Dockerfile -t liwan-caddy:check .
docker run --rm liwan-caddy:check list-modules | grep http.handlers.rate_limit
docker run --rm -v "$PWD/deploy/stack/Caddyfile:/etc/caddy/Caddyfile:ro" \
  -e DOMAIN=example.test liwan-caddy:check validate --config /etc/caddy/Caddyfile
```

A green local build proves the template and module. It does not prove a
customer deployment has adopted the image.

Regression commands from the repository root:

```sh
python3 -B deploy/security/auth_edge_acceptance.py --output <new private directory>   # live: needs the local images
python3 -B -m unittest discover -s deploy -p 'test_edge_rate_limit.py'
npm -w apps/web run test -- server/utils/__tests__/authProxyIdentity.test.ts
```

`auth_edge_acceptance.py` runs the guarded shared stack (the stack Caddyfile, the guard, the shared web build and Odoo
with one tenant) with independent socket peers: spoofed and Connection-nominated forwarding headers never reach Odoo,
the 20-per-minute credential budget is aggregate across Nuxt and Odoo paths and path aliases, and the email-code and
remembered-device sign-in works through the edge. A flood with a forged session cookie gets the guard's 403 up to the budget and
the edge's 429 above it, and makes no call to Odoo. An anonymous request for the sign-in logo or a sign-in call gets no
session cookie, a signed-in call still answers when a look-alike of the session cookie's name travels beside the pair,
and sign-out answers only a cleared cookie. It publishes no host ports. The web tests exercise actual login/TOTP
handlers and observe the receiving HTTP wire.
