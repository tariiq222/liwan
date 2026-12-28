# Private support broker

Vendor layer only. The Nitro plugin starts no service by default. It exposes the exact vendor route `POST /api/platform-center/support/issue`; the existing platform-center catch-all remains separate. The route accepts JSON `{workspace_id, reason}` with an explicit same-origin Origin and one `session_id` cookie. The server response is `{token, host}` with `Cache-Control: no-store`. Neither browser headers identifying an actor nor identities in the body are accepted. Reason is trimmed, 1–500 characters and contains no C0/C1 controls.

Server process environment (never public Nuxt runtime config):

| Name | Required value |
| --- | --- |
| `LIWAN_SUPPORT_BROKER_ENABLED` | `1`; anything else disables the broker |
| `LIWAN_SUPPORT_BROKER_COMMERCIAL_MODE` | `saas`; anything else disables the broker |
| `LIWAN_SUPPORT_BROKER_SOCKET_PATH` | Absolute canonical socket path, at most 100 characters |
| `LIWAN_SUPPORT_BROKER_BROWSER_ORIGIN` | Trusted vendor browser origin |
| `LIWAN_SUPPORT_BROKER_VENDOR_SOURCE_URL` | Fixed trusted vendor source origin |
| `LIWAN_SUPPORT_BROKER_SOURCE_MODE` | `guarded` by default; `dedicated` explicitly selects a raw-session source |
| `NUXT_PLATFORM_CENTER_PROXY_URL` | Optional existing CP egress proxy; HTTPS CP calls use CONNECT, loopback HTTP remains direct |
| `NUXT_PLATFORM_CENTER_CONTROL_URL` | Fixed control-plane origin |
| `NUXT_PLATFORM_SERVICE_ISSUER` | Vendor service issuer |
| `NUXT_PLATFORM_SERVICE_KEY` | Vendor service signing key, at least 32 bytes |

Origins require HTTPS, with HTTP allowed only for loopback. No URL user info, path beyond `/`, query or fragment is accepted. Browser headers cannot override these destinations. The only source path is `GET /api/v1/platform-center/support-principal`. In the default `guarded` mode the reference must be a sealed `payload.signature` cookie (up to 1024 characters); the broker sends only `__Host-session_id=<sealed>` to the trusted vendor guard origin as an external request. The guard admits the external cookie, forwards the sealed reference through Nuxt, and unwraps it into `session_id=<raw>` only on the authenticated internal Odoo hop. No trusted-hop token or browser headers come from the broker. Raw references are refused in this mode. `dedicated` explicitly selects a dedicated raw-session source: only URL-safe raw references (up to 256 characters) are accepted and sent as `session_id=<raw>`, while sealed references are refused. There is no alternate source, automatic format downgrade or fallback between these modes. The source validates authentication and staff authority on every call. Service-signed CP calls carry the stable subject and numeric display ID returned by that source, with no cookies or browser headers.

The operator preprovisions the socket's parent directory as mode `0700`, owned by the broker's effective UID. Its canonical path must contain no symlink. Broker and Odoo client must run as the same UID and share that directory privately. Socket mode is `0600`. Existing paths, including sockets, are refused and never unlinked at startup. Nitro's close hook stops the listener and clears references. A stale socket requires operator investigation; startup does not remove it. No provisioning or deployment is performed by this implementation.

The private socket accepts only `POST /check` JSON `{entry_id, workspace_id, database}`. It returns `{entry_id, workspace_id, issuer, subject, grant_id, employee_id, employee_name, reason}` only after fresh positive staff and CP checks. Every failure returns generic `403 {code: "support_denied"}` with `no-store`. Wrong workspace/database input cannot terminate another workspace's reference. An upstream refusal, stale/replaced identity or grant, malformed response, or timeout terminates the pinned reference. Returning to the old grant cannot revive it. A concurrent older success checks the still-current reference before publishing. No authorization RPC is performed under a lock.

Each reference retains only the original server-side cookie and pinned metadata, not the ticket. Capacity is 1000 issued/pending references. References expire at most 30 minutes after issuance begins and have idle eviction timers. No persistence, authority cache, request coalescing, token logging or session logging exists. A broker restart denies prior visits. HTTP replies are bounded to 8192 bytes, socket/issue JSON bodies to 2048 bytes. Upstreams run in parallel on a check with a 1500 ms aggregate deadline; socket reads use an 1800 ms timeout. CP POSTs reuse the host application's bounded `egressPost` transport through the normal `~~/server/utils/egressPost` Nuxt alias, honoring `NUXT_PLATFORM_CENTER_PROXY_URL`. HTTPS CP calls carry their signature inside the proxy's CONNECT/TLS tunnel. A proxy denial, invalid proxy, redirect, timeout or oversized reply is refused without a direct fallback. Loopback HTTP uses the owning transport's direct local path. No retry or alternate destination is used. The listener admits at most 64 concurrent connections. The deployment must use one broker process per socket; restarting or routing issuance to a different process intentionally loses those in-memory references.

Focused verification: `npm -w vendor/web-layer test -- tests/supportBroker.test.ts tests/supportBrokerTransport.test.ts tests/supportBrokerIssue.test.ts tests/supportBrokerProxy.test.ts tests/supportBrokerGuard.test.ts`. These tests start only ephemeral loopback HTTP stubs and private temporary UNIX sockets. They do not contact deployed services or databases.
